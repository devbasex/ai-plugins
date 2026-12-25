"""`ndf supervisor` のテストが共有する後始末。"""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest
from ndf.domains.queue import plan


@pytest.fixture(autouse=True)
def _forget_dbos_handlers() -> Iterator[None]:
    """DBOS のログのハンドラは最初の起動のときの標準エラーを持ち続ける。`capsys` が閉じた出力先を次のテストへ渡さない。"""
    yield
    logging.getLogger("dbos").handlers.clear()


@pytest.fixture(autouse=True)
def _judge_without_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    """判断の最短の間隔（#6185）と、要望をまとめる間（#7197）を 0 にし、周を続けて流すテストが間隔を待たない。間隔を確かめるテストは上書きする。"""
    real = plan.limits.seconds
    monkeypatch.setattr(plan.limits, "seconds", lambda name: 0 if name in (plan.JUDGE_INTERVAL, plan.WISH_GATHER) else real(name))
