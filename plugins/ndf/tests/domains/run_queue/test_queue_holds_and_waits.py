"""人の要望の待ちと、着手の条件か blocked by の両方で待つ Issue を、両方が解けるまで流さない（#6814）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import holds, observe, plan, shape, starts, trigger
from ndf.domains.run import record

from .test_queue_holds import HOLD, WISH, Holding, _send
from .test_queue_plan import MAIN, _quick_rest, answer  # noqa: F401 周の休みを短くする

TARGET = ("o/x", 3)
CONDITION, BLOCKED_BY = "着手の条件", "blocked by"
KINDS = pytest.mark.parametrize("kind", [CONDITION, BLOCKED_BY])


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _hold_on(world: Holding) -> None:
    world.targets[TARGET] = {holds.CLOSED: False, holds.STARTED: False}


def _hold_off(world: Holding) -> None:
    world.targets[TARGET] = {holds.CLOSED: False, holds.STARTED: True}


def _free(world: Holding, kind: str) -> None:
    """#5 の、人の要望でない方の待ち `kind` を解く。"""
    if kind == CONDITION:
        world.closed_refs.add((None, 9))
    else:
        world.waiting_for.clear()


def _both(tmp_path: Path, kind: str) -> Holding:
    """#5 を人の要望と `kind` の両方で待たせた周まで流す。後の判断は何も決めない。"""
    world = Holding([answer(queue=[5]), answer(hold=HOLD), *(answer() for _ in range(8))], concurrency=0)
    _hold_on(world)
    if kind == CONDITION:
        world.waiting[5] = {"updated_at": "t1", "body": "本文\n\n## 着手の条件\n\n- after: #9\n"}
    else:
        world.waiting_for[5] = [{"repo": "o/r", "number": 9}]
    plan.turn(tmp_path, world, [MAIN])
    _send(tmp_path, WISH)
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (entry["queue"], holds.holding(entry)) == ([], {5})
    world.concurrency = 2
    return world


def _turn(tmp_path: Path, world: Holding) -> dict[str, Any]:
    """待ちが解けたことを読む間は判断を回さず（判断がキューから外して不具合を隠さないため）、数回読み直した後に変更の量で判断を回して周を終える。"""
    rounds, before = iter(range(100)), world.lines
    world.lines += 1200
    world.measure = lambda main, last: trigger.Measured("c1", before if next(rounds) < 3 else world.lines, 0)  # type: ignore[method-assign]
    entry: dict[str, Any] = plan.turn(tmp_path, world)["repos"][MAIN]
    return entry


@KINDS
def test_ほかの待ちだけが解けても_人の要望で待たせている_Issue_はキューに入らず流れない(tmp_path: Path, kind: str) -> None:
    world = _both(tmp_path, kind)
    _free(world, kind)
    entry = _turn(tmp_path, world)
    assert (shape.waiting_issues(entry), entry["blocked"]) == (set(), [])
    assert (entry["queue"], entry["running"], holds.holding(entry)) == ([], [], {5})
    assert ("launch", 5) not in world.calls
    _hold_off(world)  # 残りの待ちも解けた
    assert plan.turn(tmp_path, world)["repos"][MAIN]["running"] == [5]


@KINDS
def test_人の要望の待ちだけが先に解けても流れず_もう一方も解けたら流れる(tmp_path: Path, kind: str) -> None:
    world = _both(tmp_path, kind)
    _hold_off(world)
    entry = _turn(tmp_path, world)
    assert (entry["running"], holds.holding(entry)) == ([], set())
    _free(world, kind)
    assert plan.turn(tmp_path, world)["repos"][MAIN]["running"] == [5]


@pytest.mark.parametrize("started", [False, True], ids=["人の要望の待ちは残る", "両方とも解けた"])
def test_blocked_by_が閉じた流し直しを待つ_Issue_は_人の要望の待ちも解けたときだけキューの先頭へ戻る(started: bool) -> None:
    world = Holding([])
    world.targets[TARGET] = {holds.CLOSED: False, holds.STARTED: started}
    entry = {**shape.new_entry(), "queue": [6], shape.UNBLOCK: [5], shape.HOLDS: [holds.hold_row(HOLD[0], None)]}
    shape.requeue_unblocked(entry)
    observe.read_holds(world, MAIN, entry)  # type: ignore[arg-type]
    assert entry["queue"] == ([5, 6] if started else [6])


@pytest.mark.parametrize("started", [False, True], ids=["人の要望の待ちは残る", "両方とも解けた"])
def test_着手の条件が揃った_Issue_は_人の要望の待ちも解けたときだけキューの先頭へ戻る(started: bool) -> None:
    world = Holding([])
    world.targets[TARGET] = {holds.CLOSED: False, holds.STARTED: started}
    world.waiting[5] = {"updated_at": "t1", "body": "## 着手の条件\n\n- after: #9\n"}
    world.closed_refs.add((None, 9))
    entry = {**shape.new_entry(), "queue": [6], shape.HOLDS: [holds.hold_row(HOLD[0], None)]}
    observe.read_waits(world, MAIN, entry)  # type: ignore[arg-type]
    observe.read_holds(world, MAIN, entry)  # type: ignore[arg-type]
    assert entry["queue"] == ([5, 6] if started else [6])


def test_キューに残っていても_人の要望で待たせている_Issue_は起動しない() -> None:
    entry = {**shape.new_entry(), "authors": "all", "queue": [5, 6], shape.HOLDS: [holds.hold_row(HOLD[0], None)]}
    state = {**shape.initial(), "repos": {MAIN: entry}}
    assert starts.plan_starts(state, Holding([]), False) == [(MAIN, 6, starts.START)]  # type: ignore[arg-type]
