"""`ndf supervisor` の判断は、流せる候補も捌くものも無いのにキューが空いただけなら AI を呼ばず、呼ぶときも、材料の無い判断の指示を渡さない（#7473）。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.domains.queue import judge_diff, plan
from ndf.domains.queue import world as world_mod
from ndf.domains.queue.shape import initial, new_entry
from ndf.domains.run import spend

from .test_queue_plan import MAIN, Fake

FREED = "出来事: キューが空いた"
STOP = {"until": None, "evidence": "まだ出さない"}
ROUTE = {"form": "tag", "strategy": "trunk", "versioned": True, "release_pr": True}
RULES = {"release": ROUTE, "phase": "initial", "approval": {"production": False, "target": None}}
HUMAN = {"kind": "human", "text": "human: 実機で見る", "checked": False, "met": False}
DECIDE = {**HUMAN, "kind": "decide", "text": "decide: A か B"}


def _issue(number: int, **over: Any) -> dict[str, Any]:
    row = {"number": number, "title": "題", "labels": [], "milestone": None, "body": None, "sub_issues": {"total": 0, "completed": 0}}
    return {**row, **over}


def _wait(number: int, *awaiting: dict[str, Any]) -> dict[str, Any]:
    return {"issue": number, "progress": None, "awaiting": list(awaiting)}


def _materials(plan_rows: dict[str, Any], **over: Any) -> dict[str, Any]:
    """開いている Issue 2 件が人の作業を待ち、人が「まだ出さない」と回答した計画の材料。"""
    rows = {**new_entry(), "release_stop": STOP, "waits": [_wait(1, HUMAN), _wait(2, HUMAN)], **plan_rows}
    return {
        "repo": "o/r", "rules": RULES, "reasons": [FREED], "wishes": [], "stocktake": False, "plan": rows,
        "issues": [_issue(1), _issue(2)], "runs": [], "ndf_faults": [], "verifying": [], "foreign": [], "check_waits": [],
        "verify_environments": {"staging": {"about": "検証"}}, "themes": [], "theme_unknown": [], "theme_clash_unknown": [],
        "merged_pulls": [], "unreleased": {"since": "v1", "pulls": []}, "downstream": {"since": "v1", "waiting": []}, **over,
    }  # fmt: skip


class Judged(Fake):
    """決めた材料を渡し、判断の AI を呼ばれたら失敗を返す偽物。"""

    def __init__(self, materials: dict[str, Any]) -> None:
        super().__init__([])
        self.given = materials

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        return self.given


def _judge(monkeypatch: pytest.MonkeyPatch, folder: Path, materials: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], int]:
    """前の判断にいつもの材料を載せた計画で `materials` を判断し、判断の前と後の計画の行と、AI を呼んだ回数を返す。"""
    world = Judged(materials)
    monkeypatch.setitem(plan._ctx, "world", world)
    monkeypatch.setitem(plan._ctx, "folder", folder)
    # 材料へテーマの項目を足す関数は、計画の行から作り直すので、決めた材料のままにする
    monkeypatch.setattr(plan.themes, "theme_material", lambda *_: {})
    monkeypatch.setattr(plan.theme_files, "clash_material", lambda *_: {})
    shown = judge_diff.changed(_materials({}), None).shown
    last = {"commit": "c1", "at": datetime.now(timezone.utc).isoformat(), "shown": shown}
    entry = {**new_entry(), "last": last, "authors": "all", "unjudged": ["キューが空いた"]}
    state = {**initial(), "repos": {MAIN: entry}}
    seen = {"reasons": materials["reasons"], "metrics": {"commit": "c2", "lines": 0, "merged": 0}}
    judged = plan.queue_judge.__wrapped__(MAIN, state, seen)  # type: ignore[attr-defined]
    after = plan.queue_apply.__wrapped__(MAIN, state, seen, judged)  # type: ignore[attr-defined]
    return entry, after, sum(c[0] == "judge" for c in world.calls)


def test_流せる候補も捌くものも無くキューが空いただけなら_AI_を呼ばず_基準点を残して出来事だけを済ませる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, state, asked = _judge(monkeypatch, tmp_path, _materials({}))
    after = state["repos"][MAIN]
    assert (asked, state["usd"]) == (0, 0.0)
    assert (after["queue"], after["unjudged"]) == ([], [])
    assert {k: after["last"][k] for k in before["last"]} == before["last"]  # 変わった分は次に AI を呼ぶ判断が受け取る
    (row,) = state["judgments"]
    assert (row["reasons"], row["nothing_to_judge"], "error" in row) == ([FREED], True, False)


@pytest.mark.parametrize(
    ("plan_rows", "over"),
    [
        ({}, {"reasons": [FREED, "マージした PR 5 本（起点 5 本）"]}),
        ({}, {"reasons": ["出来事: #3 が止まった"]}),
        ({}, {"wishes": ["#1 はやらない"]}),
        ({}, {"stocktake": True}),
        ({"waits": [_wait(1, HUMAN)]}, {}),  # #2 は流せるが、前の判断が候補として見たかが残っていない
        ({}, {"issues": [_issue(1, body="書き換えた"), _issue(2)]}),
        ({"waits": [_wait(1, HUMAN, HUMAN), _wait(2, HUMAN)]}, {}),
        ({"waits": [_wait(1, DECIDE), _wait(2, HUMAN)]}, {}),
        ({}, {"verifying": [{"issue": 2, "reason": "残り", "progress": "見た"}]}),
        ({"stuck": [{"issue": 9, "reason": "落ちた"}]}, {}),
        ({"stocktake_pending": [{"issue": 1, "action": "そのほか", "reason": "x"}]}, {}),
        ({}, {"theme_unknown": [1]}),
        ({}, {"theme_clash_unknown": [1]}),
        ({"release_stop": None}, {}),  # バージョンを出すかを決める
        ({"release_stop": {**STOP, "until": 5}}, {}),  # 条件の Issue が閉じたかを判断が読み直す
    ],
)
def test_AI_が決めることが_1_つでもあれば_キューが空いた判断でも_AI_を呼ぶ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, plan_rows: dict[str, Any], over: dict[str, Any]
) -> None:
    assert _judge(monkeypatch, tmp_path, _materials(plan_rows, **over))[2] == 1


def _prompt(monkeypatch: pytest.MonkeyPatch, main: Path, materials: dict[str, Any]) -> str:
    """判断の AI に渡した指示の、材料の前まで。"""
    seen: list[str] = []

    def decide_talk(prompt: str, *_: Any) -> Any:
        seen.append(prompt)
        return SimpleNamespace(answer={}, spent=spend.Spend(), talk=None)

    world = world_mod.World(1)
    monkeypatch.setattr(world_mod, "Outside", lambda *_: SimpleNamespace(decide_talk=decide_talk))
    monkeypatch.setattr(world, "_git", lambda main: SimpleNamespace(remote_repo=lambda: "o/r"))
    world.judge(str(main), materials)
    return seen[0].partition("\n# 材料\n")[0]


# 指示の項目の始め → その項目を渡す材料
ITEMS: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "5. 止まった Issue": ({"stuck": [{"issue": 9, "reason": "落ちた"}]}, {}),
    "6. バージョンを出す": ({"release_stop": None}, {}),
    "7. 人の要望": ({}, {"wishes": ["#1 はやらない"]}),
    "9. 承認待ち": ({"approvals": [{"issue": 1}]}, {}),
    "12. NDF の不具合": ({}, {"foreign": [{"issue": 1, "from": "o/x", "at": "t"}]}),
    "13. 決めること": ({"waits": [_wait(1, DECIDE)]}, {}),
    "14. 人の作業": ({}, {}),
    "15. 棚卸しの判断待ち": ({"stocktake_pending": [{"issue": 1, "action": "そのほか", "reason": "x"}]}, {}),
    "16. テーマ": ({}, {"theme_unknown": [1]}),
    "17. ぶつかり": ({}, {"theme_clash_unknown": [1]}),
}
QUIET = {"verify_environments": {}, "unchanged": {}}


@pytest.mark.parametrize("item", ITEMS)
def test_判断の指示の項目は_見る材料があるときだけ渡す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, item: str) -> None:
    plan_rows, over = ITEMS[item]
    given = {"unchanged": {}, **over} if item.startswith("14.") else {**QUIET, **over}
    quiet = _prompt(monkeypatch, tmp_path, _materials({}, **QUIET))
    assert f"\n{item}" not in quiet and "番号の抜けた項目" in quiet
    assert f"\n{item}" in _prompt(monkeypatch, tmp_path, _materials(plan_rows, **given))


def test_いつも要る判断の項目は_材料が少なくても渡す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    quiet = _prompt(monkeypatch, tmp_path, _materials({}, **QUIET))
    assert all(f"\n{n}. " in quiet for n in (0, 1, 2, 3, 4, 8, 10, 11)) and "<!--" not in quiet
