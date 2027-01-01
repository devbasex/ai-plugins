"""AI の工程へ戻る `ndf run` へは、判断の終わりを待たずに空きスロットを渡し、空きの有無を知らせる（#7000）。"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import plan, shape, trigger
from ndf.domains.run import queue_slot, record

from .test_queue_plan import MAIN, Fake, _quick_rest, answer  # noqa: F401 fixture


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


class SlowJudge(Fake):
    """判断の AI は、Issue `wanted` にスロットが渡されるまで返らない（渡されない退行では 30 秒で返る）。返る時点で渡されていたかを `given_in_judge` に残す。"""

    def __init__(self, *args: Any, **kw: Any):
        super().__init__(*args, **kw)
        self.wanted, self.given_in_judge = 0, None

    def judge(self, main: str, materials: Any, prior: Any = None) -> Any:
        deadline = time.monotonic() + 30
        while self.wanted and self.slots.get(self.wanted) != queue_slot.HELD and time.monotonic() < deadline:
            time.sleep(0.01)
        self.given_in_judge = self.slots.get(self.wanted) == queue_slot.HELD
        return super().judge(main, materials, prior)


def _judging_turn(tmp_path: Path, world: SlowJudge, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """変更の量で判断が回る周を 1 つ流す。"""
    monkeypatch.setattr(world, "measure", lambda main, last: trigger.Measured("c2", 1200, 0))
    world.calls.clear()
    return plan.turn(tmp_path, world)


def test_空きスロットがあれば_判断の終わりを待たずに求めている_ndf_run_へ渡す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = SlowJudge([answer(queue=[1, 2]), answer(queue=[2])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])  # 1 を流す
    world.slots[1], world.wanted = queue_slot.WANTED, 1  # 1 がマージの前に落ちて AI の工程へ戻る
    state = _judging_turn(tmp_path, world, monkeypatch)
    assert world.given_in_judge is True
    assert [c for c in world.calls if c[0] in ("give_slot", "launch")] == [("give_slot", 1)]  # 待機中の 2 は始めない（上限 1）
    assert state["repos"][MAIN]["running"] == [1]


def test_判断の間も_渡す順は新しい_Issue_より先で_同時に流す上限を超えない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = SlowJudge([answer(queue=[1, 2, 3]), answer(queue=[3])], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])  # 1・2 を流す
    world.concurrency = 1
    world.slots.update({1: queue_slot.WANTED, 2: queue_slot.WANTED})
    world.wanted = 1
    state = _judging_turn(tmp_path, world, monkeypatch)
    assert world.given_in_judge is True
    assert [c for c in world.calls if c[0] in ("give_slot", "launch")] == [("give_slot", 1)]  # 2 にも 3 にも渡さない
    assert shape.slots_used({**state, "repos": {MAIN: {**state["repos"][MAIN], shape.CI_WAITING: [2]}}}) == 1


def test_スロットを求める_ndf_run_に_空きが無いか_渡されるのを待つかを知らせる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = SlowJudge([answer(queue=[1, 2]), answer(), answer()], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])  # 1・2 を流す
    world.slots[1] = queue_slot.WANTED
    world.concurrency = 1  # 2 がスロットを使い切っている
    _judging_turn(tmp_path, world, monkeypatch)
    assert world.rooms == {1: False}
    assert ("give_slot", 1) not in world.calls
    world.states[2] = ("done", None, None)  # 2 が終わって空いた
    world.wanted = 1
    _judging_turn(tmp_path, world, monkeypatch)
    assert world.rooms == {1: True}
    assert world.given_in_judge is True
