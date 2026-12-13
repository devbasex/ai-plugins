"""worktree の依存物の共有（`ndf.core.uv_share`。#5008）を確かめる。`run` を差し替えて打つコマンドと環境変数を見る。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import git_sandbox
import pytest

from ndf.core import places, uv_share


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    monkeypatch.setattr(uv_share.shutil, "which", lambda name: "/usr/bin/uv")
    places.forget()
    yield
    places.forget()


@pytest.fixture
def tree(tmp_path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git_sandbox.sh(path, "init", "-q", "-b", "main")
    git_sandbox.sh(path, "commit", "-q", "--allow-empty", "-m", "init")
    (path / "uv.lock").write_text("", encoding="utf-8")
    return path.resolve()


class Runner:
    """`uv cache dir` には `cache_dir` を返し、`uv sync` は `sync` の終了コードで終わる。"""

    def __init__(self, cache_dir: str, sync: int = 0, timeout: bool = False) -> None:
        self.cache_dir, self.sync, self.timeout = cache_dir, sync, timeout
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if cmd[:3] == ["uv", "cache", "dir"]:
            return subprocess.CompletedProcess(cmd, 0, self.cache_dir + "\n", "")
        if self.timeout:
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        Path(kw["cwd"], ".venv").mkdir(exist_ok=True)
        return subprocess.CompletedProcess(cmd, self.sync, "", "line1\nboom\n")

    @property
    def sync_call(self):
        return next(c for c in self.calls if c[0][:2] == ["uv", "sync"])


def test_share_runs_frozen_sync_with_the_same_filesystem_cache(tree, tmp_path, monkeypatch):
    """既定のキャッシュが同じファイルシステムなら、`UV_CACHE_DIR` を渡さずに worktree の根で `uv sync --frozen` を打つ。"""
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", "/elsewhere")
    monkeypatch.delenv("UV_CACHE_DIR", raising=False)  # CI のランナー（setup-uv）が設定している
    run = Runner(str(tmp_path / "cache"))
    got = uv_share.sync_venv(tree, run)
    cmd, kw = run.sync_call
    assert got.result == uv_share.PREPARED and got.warning() is None
    assert cmd == ["uv", "sync", "--frozen"] and kw["cwd"] == str(tree)
    assert "UV_PROJECT_ENVIRONMENT" not in kw["env"] and "UV_CACHE_DIR" not in kw["env"]
    assert got.item() == {"kind": "uv_share", "name": str(tree), "result": "prepared", "detail": got.detail}


def test_share_adds_configured_args(tree, tmp_path):
    (tree / ".ndf").mkdir()
    (tree / ".ndf" / "worktree.json").write_text(json.dumps({"version": 1, "deps": {"uv_sync_args": ["--all-extras"]}}), encoding="utf-8")
    run = Runner(str(tmp_path / "cache"))
    uv_share.sync_venv(tree, run)
    assert run.sync_call[0] == ["uv", "sync", "--frozen", "--all-extras"]


def test_share_with_wrong_args_fails_without_sync(tree, tmp_path):
    (tree / ".ndf").mkdir()
    (tree / ".ndf" / "worktree.json").write_text(json.dumps({"version": 1, "deps": {"uv_sync_args": "--all-extras"}}), encoding="utf-8")
    run = Runner(str(tmp_path / "cache"))
    got = uv_share.sync_venv(tree, run)
    assert got.result == uv_share.FAILED and run.calls == []


def test_share_passes_ndf_cache_when_default_is_on_another_filesystem(tree, monkeypatch):
    real = uv_share._dev
    monkeypatch.setattr(uv_share, "_dev", lambda p: 999 if str(p).startswith("/other") else real(p))
    run = Runner("/other/cache")
    got = uv_share.sync_venv(tree, run)
    assert got.result == uv_share.PREPARED
    assert run.sync_call[1]["env"]["UV_CACHE_DIR"] == str(places.resolve("uv-cache", tree))


def test_share_skips_when_no_cache_shares_the_filesystem(tree, monkeypatch):
    real = uv_share._dev
    monkeypatch.setattr(uv_share, "_dev", lambda p: 1 if Path(p) == tree else real(p) + 1)
    run = Runner("/other/cache")
    got = uv_share.sync_venv(tree, run)
    assert got.result == uv_share.SKIPPED and "別のファイルシステム" in (got.warning() or "")
    assert all(c[0][:2] != ["uv", "sync"] for c in run.calls)


def test_share_without_lock_or_uv(tree, tmp_path, monkeypatch):
    (tree / "uv.lock").unlink()
    got = uv_share.sync_venv(tree, Runner(str(tmp_path)))
    assert got.result == uv_share.SKIPPED and got.warning() is None
    (tree / "uv.lock").write_text("", encoding="utf-8")
    monkeypatch.setattr(uv_share.shutil, "which", lambda name: None)
    got = uv_share.sync_venv(tree, Runner(str(tmp_path)))
    assert got.result == uv_share.SKIPPED and got.warning()


@pytest.mark.parametrize("runner", [dict(sync=2), dict(timeout=True)])
def test_share_failure_removes_partial_venv(tree, tmp_path, runner):
    got = uv_share.sync_venv(tree, Runner(str(tmp_path / "cache"), **runner))
    assert got.result == uv_share.FAILED and got.warning()
    assert not (tree / ".venv").exists()
