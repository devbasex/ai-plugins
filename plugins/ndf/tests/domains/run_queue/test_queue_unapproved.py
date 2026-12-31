"""Issue の承認が無いために止まった `ndf run` を、計画が失敗に数えず、承認の後に続きから流す（`unapproved`。#7680）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import events, holds, judge_materials, observe, settle, shape, starts, trigger, world as world_mod
from ndf.domains.queue.scope import ALL, AUTHORS
from ndf.domains.run import flow, halt, report, stops

from .test_queue_plan import LIMITS, MAIN, Fake, answer

REASON = "Issue の題と本文を使わずに止まった: 本人の承認を待っている"
STOPPED = (shape.NOT_ADMITTED, "implement", REASON)
ROW = {"issue": 1, "step": "implement", "reason": REASON}


@pytest.fixture
def world() -> Fake:
    made = Fake([], concurrency=4)
    made.issue_approved = lambda _main, _number: False  # type: ignore[attr-defined]
    return made


def _entry(**over: Any) -> dict[str, Any]:
    return {**shape.new_entry(), AUTHORS: ALL, **over}


def _state(entry: dict[str, Any]) -> dict[str, Any]:
    return {**shape.initial(), "repos": {MAIN: entry}}


def _approve(world: Fake) -> None:
    world.issue_approved = lambda _main, number: number == 1  # type: ignore[attr-defined]


def test_承認が無い止まりは_失敗に数えず_判断へ渡さず_流し直さずに待つ(world: Fake) -> None:
    entry = _entry(running=[1, 2])
    world.states = {1: STOPPED, 2: STOPPED}
    for _ in range(5):
        assert observe.observe_repo(world, MAIN, entry, None) == []
    assert (entry["running"], entry["again"], entry["queue"], entry["stuck"]) == ([], [], [], [])
    assert (entry[shape.FAILURES], entry[shape.REPEATED], entry[shape.LOST_RUNS]) == ({}, [], [])
    assert entry[shape.UNAPPROVED] == [ROW, {**ROW, "issue": 2}]
    assert starts.plan_starts(_state(entry), world, False) == []
    state = _state(entry)
    events.note_ended(state, MAIN, [1, 2])
    assert state["events"] == []  # 「終わった」とも「止まった」とも知らせない
    assert judge_materials.held_issues(entry, [1, 2, 3])["unapproved"] == [1, 2]


def test_承認が済むと_新しく流すのでなく_止まった続きを起動する(world: Fake) -> None:
    entry = _entry(unapproved=[ROW, {**ROW, "issue": 2}])
    world.states = {1: STOPPED, 2: STOPPED}
    _approve(world)
    for _ in range(3):  # スロットを待つ間は、起動の前の止まりの記録を読み直しても続きのまま
        assert observe.observe_repo(world, MAIN, entry, None) == []
        assert (entry["running"], entry["again"], [r["issue"] for r in entry[shape.UNAPPROVED]]) == ([1], [1], [2])
    assert starts.plan_starts(_state(entry), world, False) == [(MAIN, 1, shape.AGAIN)]


@pytest.mark.parametrize("key", [shape.PERSON_HOLDS, shape.WAITS, shape.HOLDS, "locked", shape.OWNED])
def test_ほかの理由で待たせている間は_承認が済んでも起動しない(world: Fake, monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    entry = _entry(unapproved=[ROW])
    name = {shape.PERSON_HOLDS: "person_held", shape.WAITS: "waiting_issues"}.get(key)
    if key in ("locked", shape.OWNED):
        entry[key] = [{"issue": 1, "machine": "b"}]
    elif name is None:
        monkeypatch.setattr(holds, "holding", lambda _entry: {1})
    else:
        monkeypatch.setattr(observe.unapproved, name, lambda _entry: {1})
    _approve(world)
    observe.unapproved.resume_approved(world, MAIN, entry)
    assert (entry["running"], entry[shape.UNAPPROVED]) == ([], [ROW])


def test_承認の回答を読めなければ_待たせたままほかの_Issue_を続ける(world: Fake) -> None:
    def read(_main: str, number: int) -> bool:
        if number == 1:
            raise OSError("読めない")
        return True

    world.issue_approved = read  # type: ignore[attr-defined]
    entry = _entry(unapproved=[ROW, {**ROW, "issue": 2}])
    observe.unapproved.resume_approved(world, MAIN, entry)
    assert (entry["again"], entry[shape.UNAPPROVED]) == ([2], [ROW])


def test_計画が別の止まりとして持つ_Issue_が承認の止まりになれば_判断の材料から外す(world: Fake) -> None:
    stuck = {"issue": 1, "state": flow.STOPPED, "step": "check", "reason": "テストが落ちた"}
    entry = _entry(stuck=[stuck])
    world.states = {1: STOPPED}
    assert observe.observe_repo(world, MAIN, entry, None) == []
    assert (entry["stuck"], entry[shape.UNAPPROVED], entry[shape.FAILURES]) == ([], [ROW], {})


def test_承認を待つ_Issue_が閉じたら外す() -> None:
    entry = _entry(unapproved=[ROW], facts=[{"issue": 1, "closed": True}])
    observe.drop_closed(entry)
    assert entry[shape.UNAPPROVED] == []


@pytest.mark.parametrize(("wishes", "queue", "left"), [([], [], [ROW]), ([{"text": "#1 を流す"}], [1], [])])
def test_判断は承認を待つ_Issue_を流せず_人が挙げたときだけ流す(world: Fake, wishes: list[Any], queue: list[int], left: list[Any]) -> None:
    entry = _entry(unapproved=[ROW])
    settle.settle_answer(world, MAIN, entry, {"answer": answer(queue=[1])}, wishes)
    assert (entry["queue"], entry[shape.UNAPPROVED]) == (queue, left)


@pytest.mark.parametrize(
    ("state", "is_counted"),
    [(flow.STOPPED, True), (shape.STALLED, True), (halt.USER_STOP, False), (shape.CHECK_MISSING, False), (shape.CUT_OFF, False)],
)
def test_ほかの種類の止まりは_今までどおり判断へ渡し_失敗に数えるかも変わらない(
    world: Fake, monkeypatch: pytest.MonkeyPatch, state: str, is_counted: bool
) -> None:
    entry = _entry(running=[1])
    # 続きを起動する回数の上限（`same_failures`）が 0 回なら、上限のある種類もすぐに止まりになる
    monkeypatch.setattr(world, "limits", lambda _main: {**LIMITS, "same_failures": 0})
    monkeypatch.setattr(observe, "count_failure", lambda _world, _main, _entry, number, *_: counted.append(number) or [])
    counted: list[int] = []
    happened = observe._settle_runs(world, MAIN, entry, {1: (state, "check", "理由")})
    assert happened[0] == f"#1 が止まった（{state}: 理由）"
    assert [(s["issue"], s["state"]) for s in entry["stuck"]] == [(1, state)]
    assert counted == ([1] if is_counted else [])


def test_キューが空になっても_承認の止まりだけなら判断を始めない(world: Fake) -> None:
    entry = _entry(running=[1])
    assert trigger.QUEUE_FREED not in observe._settle_runs(world, MAIN, entry, {1: STOPPED})
    entry = _entry(running=[1])
    assert trigger.QUEUE_FREED in observe._settle_runs(world, MAIN, entry, {1: (flow.DONE, None, None)})


@pytest.mark.parametrize("result", [flow.STOPPED, report.LOST])
def test_止まりの記録の種類から状態を見分ける(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, result: str) -> None:
    rows = [{"name": f"#{n}", "result": result, "step": "implement", "reason": REASON, "updated_at": None} for n in (1, 2)]
    made = world_mod.World(concurrency=1)
    monkeypatch.setattr(made, "_run_folder", lambda _main: tmp_path)
    monkeypatch.setattr(made, "_rows", lambda _main, _numbers: rows)
    monkeypatch.setattr(made, "_watch", lambda _main: {"alive": lambda _n: False})
    stops.write(tmp_path, [1], stops.approval_note("implement"), REASON)
    got = made.run_states(MAIN, [1, 2])
    assert got[1] == STOPPED and got[2][0] == result
