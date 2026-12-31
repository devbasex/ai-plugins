"""休んでいる計画を残して次の計画を回しても、前の計画の値が次の計画の外の口へ混ざらない（#7835）。"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from ndf.domains.queue import plan
from ndf.domains.run import record

from ._resting import resting
from .test_queue_plan import MAIN, Fake, answer

EARLIER = "/repo/earlier"


class _Next(Fake):
    """次のテストの `world`。前の計画のスレッドが生きていれば、それが口を使うか終わるまで 2 周目を進めない。"""

    def __init__(self, earlier: list[threading.Thread]):
        super().__init__([answer(queue=[1, 2])], concurrency=1)
        self.earlier, self.mains, self.mixed = earlier, set[str](), threading.Event()

    def sweep_scratch(self, main: str) -> None:
        self.mains.add(main)
        if main != MAIN:
            self.mixed.set()
        elif self.states:
            while self.earlier[0].is_alive() and not self.mixed.wait(0.05):
                pass


def test_休んでいた計画を終わらせてから次の計画を回すと_前の計画のリポジトリは次の計画の_world_に届かない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = plan.limits.value
    monkeypatch.setattr(plan.limits, "value", lambda name, key: 2 if name == plan.LIMIT else real(name, key))
    earlier = Fake([answer(queue=[1])], concurrency=1)
    plan.turn(tmp_path / "earlier", earlier, [EARLIER])
    recv, rests = plan.durable.recv, threading.Event()
    monkeypatch.setattr(plan.durable, "recv", lambda *args: (rests.set(), recv(*args))[1])
    with resting(tmp_path / "earlier", earlier, EARLIER) as thread:
        assert rests.wait(30)  # 2 周目が、流している #1 の終わりを待って休む
    record.stop_dbos()

    world = _Next([thread])
    plan.turn(tmp_path / "next", world, [MAIN])
    world.states[1] = ("done", None, None)
    plan.turn(tmp_path / "next", world)  # 周の ID は前の計画の休んでいた周と同じ
    assert world.mains == {MAIN}
    assert ("launch", 2) in world.calls
