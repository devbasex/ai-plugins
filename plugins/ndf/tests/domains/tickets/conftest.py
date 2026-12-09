"""チケットの読み書きのテストの fixture `world`。実際のサーバーへは接続せず、git も起動しない（受け入れ条件 25）。"""

from __future__ import annotations

from pathlib import Path

import pytest
from tickets_world import World, joined


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return joined(tmp_path, monkeypatch)
