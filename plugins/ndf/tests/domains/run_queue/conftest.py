"""`ndf queue` のテストが共有する後始末。"""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def _forget_dbos_handlers() -> Iterator[None]:
    """DBOS のログのハンドラは最初の起動のときの標準エラーを持ち続ける。`capsys` が閉じた出力先を次のテストへ渡さない。"""
    yield
    logging.getLogger("dbos").handlers.clear()
