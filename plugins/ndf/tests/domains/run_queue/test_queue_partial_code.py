"""`ndf supervisor` の partial の後（#6557）: 残りにコードの作業がある partial は確かめ待ちに置かず、マージの直後の判断が流す。
残りが確かめだけの partial を確かめ待ちに置くのは `test_queue_plan` が確かめる。外の口は `test_queue_plan` の偽物を使う。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import plan
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture(autouse=True)
def _quick_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    real = plan.limits.value
    monkeypatch.setattr(plan.limits, "value", lambda name, key: 0.05 if name == plan.LIMIT else real(name, key))


def test_残りにコードの作業がある_partial_は確かめ待ちに置かず_直後の判断が流す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1]), answer(queue=[1])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("partial", "merge", "選ぶ口が未実装")
    world.code_left = lambda main, numbers: {1} & set(numbers)
    world.calls.clear()
    state = plan.turn(tmp_path, world)  # 1 が partial で終わり、キューが空いたので判断する
    entry = state["repos"][MAIN]
    assert entry["verifying"] == []
    assert [c[0] for c in world.calls] == ["judge", "launch"]  # 直後の判断が残りの続きを流す
    assert state["judgments"][-1]["errors"] == []
