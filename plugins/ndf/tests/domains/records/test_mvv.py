"""MVV の記録: worktree のキー（#2603）・設定の状態・記録の保存先。"""

from __future__ import annotations

import json
from pathlib import Path

import git_sandbox
import pytest

from ndf import identity
from ndf.domains.records import mvv
from ndf.domains.records import mvv_decide as md


def _decl(version: int) -> dict:
    return {"body": "mvv.md", "versions": [{"version": version, "sha256": "s"}]}


def test_status_compares_the_body_with_the_approved_record() -> None:
    assert md.status(None, None) == md.State.ABSENT
    assert md.status({"versions": []}, "s") == md.State.UNAPPROVED
    assert md.status(_decl(1), "s") == md.State.APPROVED
    assert md.status(_decl(1), "t") == md.State.MISMATCH
    assert md.status(_decl(1), None) == md.State.UNREADABLE


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    monkeypatch.setenv("NDF_MVV_STATE_DIR", str(tmp_path / "mvv-state"))
    origin, main = tmp_path / "origin.git", tmp_path / "main"
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", str(origin))
    git_sandbox.sh(tmp_path, "init", "-q", "-b", "main", str(main))
    (main / ".ndf").mkdir()
    for branch, version in (("main", 1), ("develop", 2)):
        if branch == "develop":
            git_sandbox.sh(main, "checkout", "-q", "-b", "develop")
        (main / ".ndf" / "mvv.json").write_text(json.dumps(_decl(version)), encoding="utf-8")
        git_sandbox.sh(main, "add", "-A")
        git_sandbox.sh(main, "commit", "-q", "-m", branch)
    git_sandbox.sh(main, "remote", "add", "origin", str(origin))
    git_sandbox.sh(main, "push", "-q", "origin", "main", "develop")
    git_sandbox.sh(main, "fetch", "-q", "origin")
    git_sandbox.sh(main, "worktree", "add", "-q", "-b", "w", str(main / ".worktrees" / "w"))
    return main


def test_repo_key_is_the_main_directory_from_a_worktree_and_refuses_outside_git(repo: Path, tmp_path: Path) -> None:
    assert mvv.repo_key(repo / ".worktrees" / "w") == mvv.repo_key(repo) == str(repo.resolve())
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(mvv.MvvError):
        mvv.repo_key(plain)


# 現状固定（I-011 の前）: 記録の保存先は NDF_MVV_STATE_DIR → 状態の保存先の順。状態の保存先を解けなければ IdentityError のまま
def test_record_path_prefers_the_env_dir_and_raises_without_it_and_the_state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NDF_MVV_STATE_DIR", str(tmp_path / "m"))
    monkeypatch.setattr(identity, "load", _unloadable)
    assert mvv.record_path("mvv-validation") == tmp_path / "m" / "mvv-validation.jsonl"
    assert mvv.record_path("mvv-signals") == tmp_path / "m" / "mvv-signals.jsonl"
    # 環境変数も状態の保存先も無ければ IdentityError
    monkeypatch.delenv("NDF_MVV_STATE_DIR")
    with pytest.raises(identity.IdentityError):
        mvv.record_path("mvv-validation")


@pytest.mark.parametrize("env", [None, ""])
def test_record_path_falls_back_to_the_state_dir_when_the_env_is_unset_or_empty(env: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    if env is None:
        monkeypatch.delenv("NDF_MVV_STATE_DIR", raising=False)
    else:
        monkeypatch.setenv("NDF_MVV_STATE_DIR", env)
    state = identity.load().state_dir
    assert mvv.record_path("mvv-validation") == state / "mvv-validation.jsonl"
    assert mvv.record_path("mvv-signals") == state / "mvv-signals.jsonl"


def _unloadable() -> identity.PluginIdentity:
    raise identity.IdentityError("plugin.json を読めない")
