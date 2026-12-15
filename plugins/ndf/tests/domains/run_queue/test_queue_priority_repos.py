"""`ndf queue` は、複数のリポジトリを流すとき、このマシンでのリポジトリの優先の順にスロットを埋める（#5947）。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import plan, priority
from ndf.domains.run import record

from .test_queue_plan import FAC, NDF, Marked, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture(autouse=True)
def _quick_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    real = plan.limits.value
    monkeypatch.setattr(plan.limits, "value", lambda name, key: 0.05 if name == plan.LIMIT else real(name, key))


class ByRepo(Marked):
    """起動したリポジトリも残す偽の外の口。"""

    def launch(self, main: str, number: int) -> None:
        self.calls.append(("launch", main, number))

    def launched(self) -> list[tuple[str, int]]:
        return [(c[1], c[2]) for c in self.calls if c[0] == "launch"]


def test_優先の高いリポジトリに流せる_Issue_がある間は先に流し_無くなると低いリポジトリでスロットを埋める(tmp_path: Path) -> None:
    world = ByRepo({FAC: [answer(queue=[1, 2, 3]), answer()], NDF: [answer(queue=[20, 21])]}, concurrency=1)
    world.blockers[FAC] = [2]  # 優先が高くても、開いた blocked by が残る Issue は飛ばす
    priority.set_priority(tmp_path, FAC, 1)
    priority.set_priority(tmp_path, NDF, 2)
    plan.turn(tmp_path, world, [NDF, FAC])  # 加えた順は優先の低い方が先
    assert world.launched() == [(FAC, 1)]
    world.states[1] = ("done", None, None)
    plan.turn(tmp_path, world)
    assert world.launched() == [(FAC, 1), (FAC, 3)]
    world.states[3] = ("done", None, None)
    state = plan.turn(tmp_path, world)
    assert world.launched() == [(FAC, 1), (FAC, 3), (NDF, 20)]  # スロットを空けたままにしない
    assert state["repos"][NDF]["queue"] == [21]


def test_優先を変えると流している_Issue_を止めずに次から並びが変わる(tmp_path: Path) -> None:
    world = ByRepo({FAC: [answer(queue=[1, 2])], NDF: [answer(queue=[20, 21])]}, concurrency=2)
    priority.set_priority(tmp_path, FAC, 1)  # 優先を決めていない NDF は後ろ
    plan.turn(tmp_path, world, [NDF, FAC])
    assert world.launched() == [(FAC, 1), (FAC, 2)]
    world.calls.clear()
    priority.set_priority(tmp_path, FAC, 3)
    priority.set_priority(tmp_path, NDF, 2)
    world.by_main[FAC] = [answer(queue=[4])]
    world.lines = 1200  # 変更の量が起点を超えて、両方の判断が回る
    world.by_main[NDF] = [answer(queue=[21, 20])]
    world.states[1] = ("done", None, None)
    state = plan.turn(tmp_path, world)
    assert world.launched() == [(NDF, 21)]
    assert not any(c[0] in ("stop", "hold") for c in world.calls)
    assert (state["repos"][FAC]["running"], state["repos"][FAC]["queue"]) == ([2], [4])


def test_起票元の並べ方は優先の中で保ち_後ろに置く_Issue_はほかの_Issue_が尽きてから流す(tmp_path: Path) -> None:
    world = ByRepo({FAC: [answer(queue=[1])], NDF: [answer(queue=[20, 950, 960])]}, concurrency=4)
    now = datetime.now(timezone.utc).isoformat()
    world.foreign[NDF] = [{"issue": 950, "from": "o/else", "at": now}, {"issue": 960, "from": "o/fac", "at": now}]
    priority.set_priority(tmp_path, NDF, 1)
    priority.set_priority(tmp_path, FAC, 2)
    plan.turn(tmp_path, world, [FAC, NDF])
    assert world.launched() == [(NDF, 960), (NDF, 20), (FAC, 1), (NDF, 950)]
