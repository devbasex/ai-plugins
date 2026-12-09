"""チケットの読み書きのテストの fixture `world`。実際のサーバーへは接続せず、git も起動しない（受け入れ条件 25）。"""

from __future__ import annotations

from pathlib import Path

import fake_redmine
import pytest
from tickets_world import KEY, World, project

from ndf.adapters import redmine, run_log
from ndf.domains.tickets import read


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.setattr(redmine, "_held", KEY)
    monkeypatch.setattr(run_log, "_extra_secrets", [])
    read.reset_cache()
    main = tmp_path / "main"
    (main / ".git").mkdir(parents=True)
    project(main)
    w = World(tmp_path, main, fake_redmine.FakeRedmine(), None)  # type: ignore[arg-type]
    w.ctx = w.context()
    return w
