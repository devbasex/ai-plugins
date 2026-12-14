"""blocked by で流せない Issue を、相手が閉じたら次の判断を待たずに流し直す（#6068）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import plan, settle
from ndf.domains.queue.shape import UNBLOCK, new_entry, requeue_unblocked
from ndf.domains.run import halt, record

from .test_queue_plan import MAIN, Fake, _quick_rest, answer  # noqa: F401 周の休みを短くする


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def test_止まった_Issue_は_blocked_by_が閉じたら_判断を回さずに流し直す(tmp_path: Path) -> None:
    found = [{"issue": 1, "by": 9, "evidence": "1 は 9 の直しが前提"}]
    world = Fake([answer(queue=[1, 2, 3]), answer(queue=[3], blocked_by=found)], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("stopped", "check", "検査が落ちた")
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (entry["running"], entry[UNBLOCK]) == ([2, 3], [1])
    world.waiting_for = {1: [{"repo": "o/r", "number": 9}]}
    world.states[2] = ("done", None, None)
    world.calls.clear()
    rounds = iter(range(100))
    real = world.run_states

    def states(main: str, numbers: Any) -> Any:
        if next(rounds) == 2:
            world.waiting_for = {}  # 9 が閉じた
        return real(main, numbers)

    world.run_states = states  # type: ignore[method-assign]
    world.answers = [answer()]  # 待ち行列が空いた出来事の判断（1 は材料で blocked のまま）
    plan.turn(tmp_path, world)
    world.calls.clear()
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert world.calls == [("launch", 1)]  # judge を呼ばない
    assert (entry["running"], entry[UNBLOCK], entry["stuck"]) == ([3, 1], [], [])


def _settled(entry: dict[str, Any], wish: str = "", **over: Any) -> list[int]:
    entry = {**new_entry(), "authors": "all", "blocked": [1], **entry}
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(**over)}, [{"text": wish}] if wish else [])  # type: ignore[arg-type]
    return list(entry[UNBLOCK])


def test_流し直しを待つのは_流すと決めたか止まった_blocked_な_Issue_だけにする() -> None:
    stuck = {"issue": 1, "state": "stopped", "reason": "検査が落ちた"}
    assert _settled({"stuck": [stuck]}) == [1]
    assert _settled({}, queue=[1, 2]) == [1]
    assert _settled({UNBLOCK: [1]}) == [1]
    assert _settled({}) == []
    assert _settled({"stuck": [{**stuck, "state": halt.USER_STOP}]}) == []  # 人が止めた
    assert _settled({UNBLOCK: [1]}, wish="#1 はやらない") == []
    assert _settled({UNBLOCK: [1]}, wish="#1 を先に", queue=[1]) == [1]
    assert _settled({UNBLOCK: [1]}, close=[{"issue": 1, "why": "done", "evidence": "PR 70"}]) == []
    assert _settled({UNBLOCK: [1]}, ask=[{"issue": 1, "question": "?", "why": "information"}]) == []


def test_流している_Issue_は待ち行列へ重ねて戻さない() -> None:
    entry = {**new_entry(), UNBLOCK: [1, 2, 3], "blocked": [3], "running": [2], "queue": [4]}
    requeue_unblocked(entry)
    assert (entry["queue"], entry[UNBLOCK]) == ([1, 4], [3])


def test_判断が_blocked_by_を外すと回答すると_依存を外して流す(tmp_path: Path) -> None:
    removal = {"issue": 1, "by": 9, "evidence": "9 の確かめに 1 が必要"}
    world = Fake([answer(queue=[1], remove_blocked_by=[removal])])
    world.waiting_for = {1: [{"repo": "o/r", "number": 9}]}
    plan.turn(tmp_path, world, [MAIN])
    entry = plan.turn(tmp_path, world)["repos"][MAIN]  # 次の周が依存を読み直し、判断を待たずに流す
    assert [c for c in world.calls if c[0] != "judge"] == [("unblock", 1, 9, "9 の確かめに 1 が必要"), ("launch", 1)]
    assert (entry["running"], entry["blocked"]) == ([1], [])


def test_流してよい範囲の外の_Issue_の_blocked_by_は外さない() -> None:
    world = Fake([])
    entry = {**new_entry(), "authors": "write", "in_scope": [2], "blocked": [1]}
    told = answer(remove_blocked_by=[{"issue": 1, "by": 9, "evidence": "理由"}])
    errors = settle.settle_answer(world, MAIN, entry, {"answer": told}, [])  # type: ignore[arg-type]
    assert world.calls == []
    assert len(errors) == 1 and errors[0].startswith("#1 は流してよい範囲の外")
