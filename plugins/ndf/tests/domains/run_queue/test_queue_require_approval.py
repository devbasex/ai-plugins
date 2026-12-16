"""`ndf supervisor` の判断が、人の要望で承認の前にマージしないと決めた Issue（回答の `require_approval`）に指定のラベルを付ける（#6300）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import authors, plan
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def test_要望が承認の前にマージしないと求めた_Issue_に指定のラベルを付けてから流す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1], require_approval=[1])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    assert world.calls[1:] == [("require_approval", 1), ("launch", 1)]  # ndf run が PR を出す前にラベルが付いている（#6300）


def test_範囲の外の_Issue_には承認の前にマージしない指定を付けない(tmp_path: Path) -> None:
    class Scoped(Fake):
        def in_scope(self, main: str, scope: Any) -> authors.Inside:
            return authors.Inside("write", [2], 0)

    world = Scoped([answer(require_approval=[1])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    assert ("require_approval", 1) not in world.calls
