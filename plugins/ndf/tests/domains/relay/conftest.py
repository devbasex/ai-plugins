"""中継のテストに共通する補助。"""

from __future__ import annotations

import fcntl
import os
from pathlib import Path
from typing import Callable

import pytest
from ndf.domains.relay import account_dir, made_files, wrapper
from relay_children import Patrol
from relay_hub_fakes import hub_context


def _hold_lock(path: Path) -> int:
    """親の保存先を作って錠のファイルを開き、排他を持つ。閉じるのは呼んだ側。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


@pytest.fixture
def hold_lock() -> Callable[[Path], int]:
    """錠を持つ関数（ラッパーやリレーハブの代わりに錠を持つ）。"""
    return _hold_lock


@pytest.fixture(autouse=True)
def close_owned(monkeypatch):
    """テストで `key_target` が作った `Owned`（開いた記述子）を、テストの終わりに必ず閉じる（アサーションが失敗しても）。"""
    made: list[made_files.Owned] = []
    real = made_files.Owned.__init__

    def keep(self, dir_fd, files, dir_id):
        real(self, dir_fd, files, dir_id)
        made.append(self)

    monkeypatch.setattr(made_files.Owned, "__init__", keep)
    yield
    for owned in made:
        owned.close()


@pytest.fixture(autouse=True)
def no_managed_settings(tmp_path, monkeypatch):
    """管理の設定の保存先を一時ディレクトリへ替える（手元と CI の /etc の管理の設定で起動の前の確かめを落とさない）。"""
    etc = tmp_path / "etc" / "claude-code"
    monkeypatch.setattr(account_dir, "MANAGED_FILES", (etc / "managed-settings.json",))
    monkeypatch.setattr(account_dir, "MANAGED_DIR", etc / "managed-settings.d")


@pytest.fixture
def patrol(tmp_path, monkeypatch):
    """見回りを 1 回ずつ打つラッパーを作る関数（`Patrol` の引数を渡す）。"""
    made: list[Patrol] = []
    monkeypatch.setattr(wrapper.observe, "context_tokens", lambda path, size: made[-1].tokens if made else 0)

    def make(**changes) -> Patrol:
        made.append(Patrol(tmp_path, **changes))
        return made[-1]

    yield make
    for p in made:
        for child in p.spawn.made + p.spawn.children:
            child.close()


@pytest.fixture
def ctx(tmp_path, hold_lock):
    """偽の tmux と時計で動くリレーハブの文脈（test_relay_hub.py・test_relay_hub_versions.py が使う）。"""
    c = hub_context(tmp_path, hold_lock)
    yield c
    c.tmux.close()
