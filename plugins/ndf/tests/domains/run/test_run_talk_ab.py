"""A/B テスト（設定 `run.talk`・`queue.judge_talk` の `ab`。#6567）: 群の割り当て・途中でやめる条件・`ndf run --report` の群ごとの列・知らせ。"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.domains.queue import notices
from ndf.domains.queue import world as world_mod
from ndf.domains.queue.shape import AB_STOPS, new_entry
from ndf.domains.run import ab_decide, flow, report, steps, talk_form_decide
from ndf.domains.run.ai import Called, Talked
from ndf.domains.run.outside import Answer
from ndf.domains.run.spend import Spend

from .test_run import Fake

FRESH, RESUME, SECRETARY = talk_form_decide.ARMS


def _setting(repo: Path, form: str) -> None:
    path = repo / ".ndf/settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "run": {"talk": form}}), encoding="utf-8")


class Armed(Fake):
    """実装の工程に渡された A/B テストの群を覚える。"""

    def __init__(self, main: Path):
        super().__init__(main)
        self.arms: list[Optional[str]] = []

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        assert isinstance(step, dict)
        self.arms.append(step["talk_arm"])
        talk = Talked(step["talk"], step["talk_arm"] or FRESH, None, arm=step["talk_arm"])
        return super().ask(prompt, worktree, step, env)._replace(talk=talk)


def _start(repo: Path, number: int, mode: str, outside: Fake) -> flow.Job:
    folder = repo / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(number, folder, repo, outside)
    job.data["mode"] = mode
    flow.drive(job, flow.load("prototype"), steps.ACTIONS)
    return job


# --- ndf run の割り当て ----------------------------------


def test_ab_ではモードごとに着手した順で_3_つの群を回して割り当て_流し直しても替えない(repo: Path) -> None:
    _setting(repo, "ab")
    outside = Armed(repo)
    arms = {n: _start(repo, n, mode, outside).data["arm"] for n, mode in ((7, "light"), (8, "light"), (9, "strict"), (10, "light"))}
    assert arms == {7: FRESH, 8: RESUME, 9: FRESH, 10: SECRETARY}  # strict は light と別に数える
    assert outside.arms == [FRESH, RESUME, FRESH, SECRETARY]  # 割り当てた群を AI の呼び出しに渡す
    again = flow.Job.open(8, repo / ".ndf/run", repo, outside)
    assert again.talk_step({})["talk_arm"] == RESUME  # 流し直しても記録の群を使う
    data = again.data
    assert [c["arm"] for c in data["talk_calls"]] == [RESUME]


def test_ab_でなければ群を割り当てない(repo: Path) -> None:
    _setting(repo, "resume")
    job = _start(repo, 7, "light", Armed(repo))
    assert job.data.get("arm") is None


def test_run_arm_はやめた群に当たる割り当てを_fresh_にする() -> None:
    records = [{"arm": FRESH, "arm_mode": "light"}]
    assert ab_decide.run_arm(records, "light") == RESUME
    assert ab_decide.run_arm(records, "light", {RESUME}) == FRESH


@pytest.mark.parametrize(
    ("arm", "form"),
    [(RESUME, talk_form_decide.Form(RESUME, None, RESUME)), (None, talk_form_decide.Form(FRESH, None, FRESH))],
)
def test_設定が_ab_なら群の形で呼び_群を記録に残す(arm: Optional[str], form: talk_form_decide.Form) -> None:
    assert talk_form_decide.decide(talk_form_decide.AB, "run:o/r:7", arm=arm) == form


def test_ab_でセクレタリーの群を使えなければ_fresh_で呼び_群のまま数える() -> None:
    got = talk_form_decide.decide(talk_form_decide.AB, "run:o/r:7", None, SECRETARY)
    assert got == talk_form_decide.Form(FRESH, talk_form_decide.UNAVAILABLE, SECRETARY)


# --- ndf supervisor の判断の割り当て ----------------------------------


def test_判断は_UTC_の日ごとに群を回す() -> None:
    day = date(2026, 12, 20)
    got = [ab_decide.judge_arm(day + timedelta(days=n)) for n in range(4)]
    assert sorted(got[:3]) == sorted(talk_form_decide.ARMS)  # 3 日で 3 つの群を回す
    assert got[3] == got[0]
    resumed = day + timedelta(days=got.index(RESUME))
    assert ab_decide.judge_arm(resumed, {RESUME}) == FRESH  # やめた群の日は fresh


def test_判断の_AI_にはその日の群を渡し_やめた群なら_fresh_を渡す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []

    class Seen:
        def __init__(self, *args: Any) -> None:
            pass

        def decide_talk(self, prompt: str, cwd: Path, step: dict[str, Any], schema: str) -> Called:
            seen.append(step)
            return Called({}, Spend(0.1), None, Talked(step["talk"], FRESH, None))

    world = world_mod.World(1)
    monkeypatch.setattr(world_mod, "Outside", Seen)
    monkeypatch.setattr(world, "_git", lambda main: SimpleNamespace(remote_repo=lambda: "o/r"))
    monkeypatch.setattr(ab_decide, "judge_arm", lambda day, stopped: SECRETARY if SECRETARY not in stopped else FRESH)
    monkeypatch.setattr(report, "rows", lambda *_args: [])
    world.judge(str(tmp_path), {"repo": "o/r"})
    rows = [{"arm": a, "usd": 1.0, "wrong": 0, "capped": False, "calls": 1, "fallbacks": int(a == SECRETARY)} for a in (FRESH, SECRETARY)]
    monkeypatch.setattr(report, "rows", lambda *_args: rows * 10)  # セクレタリーの群は戻した割合が上限を超える
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    assert world.ab_stops(str(tmp_path))[0]["arm"] == SECRETARY  # 周の確かめで読んだやめた群を
    world.judge(str(tmp_path), {"repo": "o/r"})  # 判断が使う
    assert [s["talk_arm"] for s in seen] == [SECRETARY, FRESH]


# --- 途中でやめる条件 ----------------------------------


def _row(arm: str, usd: float = 1.0, capped: bool = False, calls: int = 2, fallbacks: int = 0) -> dict[str, Any]:
    return {"arm": arm, "usd": usd, "wrong": 0, "capped": capped, "calls": calls, "fallbacks": fallbacks}


@pytest.mark.parametrize(
    ("rows", "stopped"),
    [
        ([_row(RESUME, capped=n < 2) for n in range(10)], [RESUME]),  # 止まった割合が fresh より 20 ポイント高い
        ([_row(RESUME, usd=1.6) for _ in range(10)], [RESUME]),  # 費用の中央値が fresh の 1.6 倍
        ([_row(SECRETARY, fallbacks=1) for _ in range(10)], [SECRETARY]),  # 戻した割合が 50%
        ([_row(RESUME, usd=1.5, fallbacks=n < 4) for n in range(10)], []),  # 費用はちょうど 1.5 倍・戻した割合は 20% で、超えない
        ([_row(RESUME, usd=9.0) for _ in range(9)], []),  # 判定に必要な 10 件に満たない
    ],
)
def test_途中でやめる条件に当たった群をやめる(rows: list[dict[str, Any]], stopped: list[str]) -> None:
    base = [_row(FRESH) for _ in range(10)]
    assert [s["arm"] for s in ab_decide.stops([*base, *rows])] == stopped


def test_やめた群は_supervisor_の知らせに出す() -> None:
    entry = {**new_entry(), AB_STOPS: [{"arm": RESUME, "reason": "費用の中央値が高い"}]}
    state = {"repos": {"/m": entry}, "notified": [], "events": []}
    sent: list[tuple[str, str]] = []
    world = SimpleNamespace(notify=lambda main, kind, text: sent.append((kind, text)))
    notices.notify_people(world, state, None)  # type: ignore[arg-type]  # 知らせる口だけを持つ偽物
    assert len(sent) == 1 and sent[0][0] == "failure"
    assert RESUME in sent[0][1] and "費用の中央値が高い" in sent[0][1]
    notices.notify_people(world, state, None)  # type: ignore[arg-type]
    assert len(sent) == 1  # 同じ知らせを繰り返さない


# --- ndf run --report の群ごとの列 ----------------------------------


def _record(number: int, arm: Optional[str], usd: float, capped: bool = False) -> dict[str, Any]:
    data = {
        **flow.first_record(number),
        "usd": usd,
        "status": "done",
        "repairs": 1,
        "times": [{"step": "build", "start": "2026-12-20T00:00:00+00:00", "end": "2026-12-20T00:10:00+00:00", "ok": True}],
        "review_findings": [{"severity": "major"}, {"severity": "minor"}],
        "talk_calls": [{"fallback": None}, {"fallback": "unavailable"}],
    }
    return {**data, "arm": arm, "repair_capped": capped}


def test_report_は群ごとに見当違いの数_費用_時間_戻した割合を出す() -> None:
    items = [
        report.row(_record(1, FRESH, 1.0), "build"),
        report.row(_record(2, RESUME, 3.0, True), "build"),
        report.row(_record(3, None, 9.0), "build"),
    ]
    assert (items[1]["arm"], items[1]["wrong"], items[1]["fallbacks"], items[1]["calls"]) == (RESUME, 2, 1, 2)
    got = {a["arm"]: a for a in report.per_arm(items)}
    assert set(got) == {FRESH, RESUME}  # 群の無い Issue は数えない
    assert got[RESUME] == {
        "arm": RESUME, "issues": 1, "wrong": 2, "capped_rate": 1.0, "usd_median": 3.0, "lead_seconds_median": 600, "fallback_rate": 0.5,
    }  # fmt: skip
    assert {"群", "見当違い", "戻した呼び出し"} <= {name for name, _ in report.COLUMNS}
