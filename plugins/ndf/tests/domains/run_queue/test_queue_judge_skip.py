"""`ndf supervisor` の判断は、スクリプトで決まることを AI に問わない: 前の判断と同じ材料・1 件以下の候補・前に見た `human:` の行・
出さないと決まっているリリース・先頭の組（#7501）。"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import judge_needs, plan, trigger
from ndf.domains.queue.shape import initial, new_entry

from ._judge_answer import answer
from .test_queue_judge_needs import DECIDE, FREED, HUMAN, MAIN, STOP, _issue, _materials, _wait
from .test_queue_plan import LIMITS, Fake

NEW = "出来事: 流してよい範囲に新しい Issue: #3"
LATE = "経過 25.0 時間（起点 24 時間）"
FREE = {"waits": [_wait(1, HUMAN)]}  # #2 だけが流せる
OPEN = {"release_stop": None}


class Told(Fake):
    """決めた材料を渡し、AI へ渡した材料を残す偽物。"""

    def __init__(self) -> None:
        super().__init__([])
        self.given: dict[str, Any] = {}
        self.told: list[dict[str, Any]] = []

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        return copy.deepcopy(self.given)

    def judge(self, main: str, materials: Any, prior: Any = None) -> Any:
        self.told.append(copy.deepcopy(dict(materials)))
        return super().judge(main, materials, prior)


class Plan:
    """1 つのリポジトリの計画に、判断を続けて掛ける。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, folder: Path, **entry: Any) -> None:
        self.world = Told()
        monkeypatch.setitem(plan._ctx, "world", self.world)
        monkeypatch.setitem(plan._ctx, "folder", folder)
        # 材料へテーマの項目を足す関数は、計画の行から作り直すので、決めた材料のままにする
        monkeypatch.setattr(plan.themes, "theme_material", lambda *_: {})
        monkeypatch.setattr(plan.theme_files, "clash_material", lambda *_: {})
        self.state = {**initial(), "repos": {MAIN: {**new_entry(), "authors": "all", **entry}}}

    @property
    def entry(self) -> dict[str, Any]:
        return self.state["repos"][MAIN]

    def judge(self, given: dict[str, Any], lines: int = 0, **said: Any) -> Optional[dict[str, Any]]:
        """材料 `given` で判断して計画へ写し、AI へ渡した材料を返す。AI を呼ばなければ None。"""
        before = len(self.world.told)
        given["plan"].update(queue=self.entry["queue"])
        self.world.given, self.world.answers = given, [answer(**said)]
        seen = {"reasons": given["reasons"], "metrics": {"commit": "c", "lines": lines, "merged": 0, "version": None}}
        judged = plan.queue_judge.__wrapped__(MAIN, self.state, seen)  # type: ignore[attr-defined]
        self.state = plan.queue_apply.__wrapped__(MAIN, self.state, seen, judged)  # type: ignore[attr-defined]
        assert "error" not in self.state["judgments"][-1], self.state["judgments"][-1]
        return self.world.told[-1] if len(self.world.told) > before else None


@pytest.fixture
def planned(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Plan:
    return Plan(monkeypatch, tmp_path)


# --- 1. 前の判断と同じ材料 -------------------------------------------------------------------

TWO = {"waits": [], **OPEN}  # #1・#2 が流せ、バージョンも出せる


@pytest.mark.parametrize("reason", [FREED, LATE, "変更の量 1200 行（起点 1000 行）"])
def test_判断する材料が前の判断と同じなら_キューが空いた周でなくても_AI_を呼ばない(planned: Plan, reason: str) -> None:
    assert planned.judge(_materials(TWO), queue=[2, 1]) is not None
    volatile = {"reasons": [reason], "metrics": {"commit": "c9"}, "check_waits": [{"issue": 1, "regather_at": "t"}]}
    assert planned.judge(_materials(TWO, **volatile), lines=1200) is None
    assert planned.entry["queue"] == [2, 1]


@pytest.mark.parametrize(
    ("rows", "over"),
    [
        ({}, {"issues": [_issue(1), _issue(2), _issue(4)]}),  # 複数の候補の順番
        ({}, {"issues": [_issue(1, body="直した本文"), _issue(2)]}),
        ({"waits": [_wait(5, DECIDE)]}, {}),
        ({"waits": [_wait(5, HUMAN)]}, {}),  # 新しい human: の行
        ({"stuck": [{"issue": 9, "reason": "落ちた"}]}, {}),
        ({}, {"reasons": ["出来事: #9 が止まった"]}),  # 前と同じ理由でもう一度止まった
        ({"stocktake_pending": [{"issue": 1, "action": "そのほか", "reason": "x"}]}, {}),
        ({}, {"stocktake": True}),
        ({}, {"wishes": ["#1 はやらない"]}),
        ({}, {"theme_unknown": [1]}),
        ({}, {"unreleased": {"since": "v1", "pulls": [{"number": 7, "title": "直した"}]}}),  # リリースの頃合い
        ({}, {"verifying": [{"issue": 5, "reason": "残り", "progress": "見た"}]}),  # 済んだかの判断
    ],
)
def test_判断する材料が_1_つでも変われば_AI_が判断する(planned: Plan, rows: dict[str, Any], over: dict[str, Any]) -> None:
    planned.judge(_materials(TWO), queue=[1, 2])
    assert planned.judge(_materials({**TWO, **rows}, **over)) is not None


def test_行えなかった操作がある判断の後は_同じ材料でも_AI_が判断する(planned: Plan) -> None:
    planned.judge(_materials(TWO), queue=[1, 2], approvals=[{"issue": 1, "approved": True, "reason": None}])
    assert planned.state["judgments"][-1]["errors"]
    assert planned.judge(_materials(TWO, reasons=[LATE])) is not None


def test_AI_を呼ばなかった判断の後は_そこから起点を数え直す() -> None:
    now = datetime(2026, 1, 3, tzinfo=timezone.utc)
    last = {"commit": "c1", "at": (now - timedelta(hours=48)).isoformat()}
    measured = trigger.Measured("c2", 1500, 12)
    assert len(trigger.judge_reasons(measured, last, now, LIMITS)) == 3
    done = {"at": (now - timedelta(hours=1)).isoformat(), "lines": 1200, "merged": 11}
    assert trigger.judge_reasons(measured, {**last, trigger.CHECKED: done}, now, LIMITS) == []


# --- 2. 1 件以下の候補 -----------------------------------------------------------------------


@pytest.mark.parametrize("reason", [NEW, FREED, LATE])
def test_流せる候補が_1_件だけなら_AI_を呼ばずにキューへ入れる(planned: Plan, reason: str) -> None:
    planned.judge(_materials(OPEN))  # #1・#2 は人の作業を待つ
    grown = [_issue(1), _issue(2), _issue(3, body="新しい")]
    assert planned.judge(_materials(OPEN, issues=grown, theme_unknown=[3], reasons=[reason])) is None
    assert planned.entry["queue"] == [3]
    assert planned.state["judgments"][-1]["nothing_to_judge"] is True


def test_流せる候補が無ければ_時間が経っても_AI_を呼ばずキューは空のままにする(planned: Plan) -> None:
    planned.judge(_materials({**OPEN, **FREE}))
    assert planned.judge(_materials({**OPEN, **FREE}, reasons=[LATE], issues=[_issue(1)])) is None
    assert planned.entry["queue"] == []


@pytest.mark.parametrize(
    "over",
    [
        {"issues": [_issue(1), _issue(2), _issue(3), _issue(4)]},  # 候補が 2 件
        {"merged_pulls": [{"number": 70, "title": "直した", "body": "Refs #3"}]},  # 済んだかの判断
        {"issues": [_issue(1), _issue(2), _issue(3, run={"result": "partial", "pr": 7})]},
        {"wishes": ["#3 はやらない"]},
        {"unreleased": {"since": "v1", "pulls": [{"number": 7, "title": "直した"}]}},
        {"reasons": [NEW, "マージした PR 10 本（起点 10 本）"]},
    ],
)
def test_候補が_1_件でも_順番のほかに決めることがあれば_AI_が判断する(planned: Plan, over: dict[str, Any]) -> None:
    planned.judge(_materials(OPEN))
    given = {"issues": [_issue(1), _issue(2), _issue(3)], "reasons": [NEW], **over}
    assert planned.judge(_materials(OPEN, **given)) is not None


def test_前の判断が候補として見てキューに入れなかった_Issue_は_1_件だけ残っても_AI_が判断する(planned: Plan) -> None:
    planned.judge(_materials(TWO), queue=[1])
    planned.entry["queue"] = []
    assert planned.judge(_materials(TWO, issues=[_issue(2)])) is not None
    assert planned.entry["queue"] == []


# --- 3. 前に見た human: の行 ------------------------------------------------------------------

OTHER = {**HUMAN, "text": "human: 別の画面を見る"}


def _texts(told: Optional[dict[str, Any]]) -> list[str]:
    assert told is not None
    return [c["text"] for w in told["plan"]["waits"] for c in w["awaiting"]]


def test_前に見た_human_の行は_同じ_Issue_の行が増えても棚卸しの周でも_材料から外す(planned: Plan) -> None:
    assert _texts(planned.judge(_materials({}))) == [HUMAN["text"]] * 2  # 初回は AI が判断する
    grown = _materials({"waits": [_wait(1, HUMAN, OTHER), _wait(2, HUMAN)]})
    told = planned.judge(grown)
    assert _texts(told) == [OTHER["text"]]
    assert told is not None and told["plan"]["waits"][0]["human_judged"] == 1
    whole = planned.judge({**grown, "stocktake": True})
    assert _texts(whole) == []
    assert whole is not None and not judge_needs.NEEDS["to_check"](whole)  # 見直しの指示も渡さない


def test_確かめる環境が変わるか_書き換えが済んでいない_human_の行は_もう一度_AI_が判断する(planned: Plan) -> None:
    planned.judge(_materials({}))
    moved = {"verify_environments": {"device": {"about": "実機"}}}
    said = [{"issue": 1, "condition": HUMAN["text"], "environment": "device"}]
    assert len(_texts(planned.judge(_materials({}, **moved), to_check=said))) == 2
    assert HUMAN["text"] in _texts(planned.judge(_materials({}, **moved)))


# --- 4. 出さないと決まっているリリース ---------------------------------------------------------

UNTIL = {**STOP, "until": 5}


def _release_told(planned: Plan, stop: Optional[dict[str, Any]], lines: int, **over: Any) -> bool:
    """「まだ出さない」の止め `stop` が残る計画の判断で、リリースの材料と指示が渡ったか。"""
    planned.entry["release_stop"] = stop
    told = planned.judge(_materials({"release_stop": stop}, **over), lines=lines)
    assert told is not None
    shown = {"unreleased" in told, "downstream" in told, judge_needs.NEEDS["release"](told)}
    assert len(shown) == 1  # 材料と指示は一緒に外れる
    return shown.pop()


def test_まだ出さないと決まり変更も少なければ_リリースの材料と指示を渡さない(planned: Plan) -> None:
    assert not _release_told(planned, UNTIL, LIMITS["changed_lines"] - 1)
    assert not _release_told(planned, STOP, 0, reasons=["出来事: #9 が止まった"])


def test_出してよいかを決める場面では_リリースの材料と指示を渡す(planned: Plan) -> None:
    assert _release_told(planned, None, 0)
    assert _release_told(planned, UNTIL, LIMITS["changed_lines"])
    assert _release_told(planned, UNTIL, 0, wishes=["今すぐ出す"])


def test_添えた条件の_Issue_が閉じたら_ほかの材料が同じでも_AI_がリリースを決める(planned: Plan) -> None:
    assert _release_told(planned, UNTIL, LIMITS["changed_lines"])
    planned.world.closed.add(5)
    assert _release_told(planned, UNTIL, 0, reasons=[LATE])
    assert planned.entry["release_stop"] is None


# --- 5. 先頭の組 -----------------------------------------------------------------------------


def _debt(number: int) -> dict[str, Any]:
    return {"issue": number, "title": "リファクタリング: x", "filed_at": "2026-01-01T00:00:00+00:00", "begun_at": None}


@pytest.fixture
def led(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Plan:
    """人が #6・#5 の順を決め、計画が起票したリファクタリングの #8 と、ほかの #1・#2 が流せる計画。"""
    placed = [{"issue": 6, "first": True}, {"issue": 5, "first": True}]
    return Plan(monkeypatch, tmp_path, queue=[6, 5], order=[6, 5], person_placed=placed, debts=[_debt(8)])


def _led(**over: Any) -> dict[str, Any]:
    return _materials({"waits": []}, issues=[_issue(n) for n in (1, 2, 5, 6, 8)], **over)


def test_人が順を決めた_Issue_とリファクタリングはスクリプトが先頭に並べ_AI_には残りの順番だけを問う(led: Plan) -> None:
    told = led.judge(_led(), queue=[2, 1])
    assert told is not None and told["plan"]["lead"] == [6, 5, 8]
    assert led.entry["queue"] == [6, 5, 8, 2, 1]


def test_先頭の組の_Issue_も_済んでいれば_AI_が閉じる(led: Plan) -> None:
    led.judge(_led(), queue=[2, 1], close=[{"issue": 5, "why": "done", "evidence": "PR #70"}])
    assert led.entry["queue"] == [6, 8, 2, 1]


def test_人の要望があれば_先頭の組も_AI_が並べる(led: Plan) -> None:
    told = led.judge(_led(wishes=["#1 を先に"]), queue=[1, 6, 5, 8, 2])
    assert told is not None and told["plan"]["lead"] == []
