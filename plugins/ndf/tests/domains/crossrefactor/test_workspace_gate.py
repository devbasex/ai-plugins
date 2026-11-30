"""作業場所の保存先・PR ごとの排他・手元の最終ゲートのログの期限（`workspace`。#4566）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest

from ndf.adapters import git
from ndf.domains.crossrefactor import cli, local_gate, store, workspace

DAY = 86_400.0
KEEP = 30 * DAY


def _repo(tmp_path: Path, name: str, monkeypatch: pytest.MonkeyPatch) -> git.Git:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    path = tmp_path / name
    git_sandbox.sh(tmp_path, "init", "-q", "-b", "main", str(path))
    git_sandbox.sh(path, "commit", "-q", "--allow-empty", "-m", "初め")
    return git.Git(path)


def test_without_the_shared_base_the_root_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.delenv("NDF_WORKTREE_BASE", raising=False)
    repo = _repo(tmp_path, "a", monkeypatch)
    assert workspace.root_of(repo, 7) == (tmp_path / "a").resolve() / ".ndf" / "var" / "work" / "rf7"
    assert repo.run("status", "--porcelain") == ""


def _old_root(repo: git.Git) -> Path:
    return repo.common_dir().parent / ".worktrees" / ".ndf" / "rf7"


def test_a_root_in_progress_at_the_previous_location_is_kept(tmp_path, monkeypatch):
    monkeypatch.delenv("NDF_WORKTREE_BASE", raising=False)
    repo = _repo(tmp_path, "a", monkeypatch)
    old = _old_root(repo)
    store.save(store.path_of(old), {"items": []})
    assert workspace.root_of(repo, 7) == old
    git_sandbox.sh(repo.cwd, "worktree", "add", "-q", "-b", "feat", str(tmp_path / "wt"))
    assert workspace.root_of(git.Git(tmp_path / "wt"), 7) == old


@pytest.mark.parametrize("held", [None, "", "broken", {}, {"gate_logs": []}, {"gate_logs": [], "repo": "/r"}])
def test_a_finished_root_at_the_previous_location_is_not_used(tmp_path, monkeypatch, held):
    monkeypatch.delenv("NDF_WORKTREE_BASE", raising=False)
    repo = _repo(tmp_path, "a", monkeypatch)
    old = _old_root(repo)
    old.mkdir(parents=True)
    if isinstance(held, dict):
        store.save(store.path_of(old), held)
    elif held is not None:
        store.path_of(old).write_text(held, encoding="utf-8")
    assert workspace.root_of(repo, 7) != old


def test_the_new_root_wins_over_the_previous_location(tmp_path, monkeypatch):
    monkeypatch.delenv("NDF_WORKTREE_BASE", raising=False)
    repo = _repo(tmp_path, "a", monkeypatch)
    fresh = workspace.root_of(repo, 7)
    fresh.mkdir(parents=True)
    store.save(store.path_of(_old_root(repo)), {"items": []})
    assert workspace.root_of(repo, 7) == fresh


def test_two_repositories_sharing_the_base_get_different_roots(tmp_path, monkeypatch):
    a, b = _repo(tmp_path, "a", monkeypatch), _repo(tmp_path, "b", monkeypatch)
    monkeypatch.setenv("NDF_WORKTREE_BASE", str(tmp_path / "shared"))
    ra, rb = workspace.root_of(a, 7), workspace.root_of(b, 7)
    assert ra != rb
    assert ra.parent.name.startswith("repo-") and ra.parent.parent == tmp_path / "shared"


def test_the_shared_base_holds_the_root_from_a_linked_worktree_too(tmp_path, monkeypatch):
    # 現状固定（#4243-10）: 差し替えの保存先は `<値>/repo-<キー>/rf<PR>` で、どの worktree から引いても同じ
    a = _repo(tmp_path, "a", monkeypatch)
    monkeypatch.setenv("NDF_WORKTREE_BASE", str(tmp_path / "shared"))
    git_sandbox.sh(a.cwd, "worktree", "add", "-q", "-b", "feat", str(tmp_path / "wt"))
    got = workspace.root_of(a, 7)
    assert got == tmp_path / "shared" / f"repo-{workspace.repo_key(a.common_dir())}" / "rf7"
    assert workspace.root_of(git.Git(tmp_path / "wt"), 7) == got


def test_an_owned_legacy_root_is_kept_and_an_unknown_one_is_not_used(tmp_path, monkeypatch):
    a = _repo(tmp_path, "a", monkeypatch)
    shared = tmp_path / "shared"
    monkeypatch.setenv("NDF_WORKTREE_BASE", str(shared))
    legacy = shared / "rf7"
    store.save(store.path_of(legacy), {"items": [], "repo": "/somewhere/else"})
    assert workspace.root_of(a, 7) != legacy
    store.save(store.path_of(legacy), {"items": [], "repo": str(a.common_dir())})
    assert workspace.root_of(a, 7) == legacy


def test_hold_is_exclusive_and_the_lock_file_is_outside_the_root(tmp_path):
    first = workspace.hold_pr(tmp_path, 7)
    assert first is not None
    assert workspace.hold_pr(tmp_path, 7) is None
    assert (tmp_path / "locks" / "rf7.lock").exists()
    first.release()
    again = workspace.hold_pr(tmp_path, 7)
    assert again is not None
    again.release()


def _log(root: Path, name: str, age: float, now: float, state: dict[str, Any]) -> Path:
    path = workspace.write_private_log(root / "logs", name, "x", state, lambda: store.save(store.path_of(root), state))
    os.utime(path, (now - age, now - age))
    return path


def test_sweep_removes_only_recorded_expired_logs(tmp_path):
    now = 10 * KEEP
    own = tmp_path / "rf7"
    state: dict[str, Any] = {"items": []}
    old = _log(own, "local-gate-0-head-1.log", KEEP + DAY, now, state)
    fresh = _log(own, "local-gate-1-head-1.log", DAY, now, state)
    stray = own / "logs" / "local-gate-9-head-1.log"
    stray.write_text("user", encoding="utf-8")
    os.utime(stray, (0, 0))
    other = own / "logs" / "agent.out"
    other.write_text("a", encoding="utf-8")
    assert workspace.sweep_gate_logs([tmp_path], None, "r", own, KEEP, now) == 1
    assert not old.exists() and fresh.exists() and stray.exists() and other.exists()
    assert [e["name"] for e in store.load(store.path_of(own))["gate_logs"]] == ["local-gate-1-head-1.log"]


def test_sweep_keeps_a_file_put_later_under_the_same_name(tmp_path):
    now = 10 * KEEP
    own = tmp_path / "rf7"
    state: dict[str, Any] = {}
    path = _log(own, "local-gate-0-head-1.log", KEEP + DAY, now, state)
    # ログを移した後に同じ名前へ別のファイルを置く（移したファイルは残るので inode は再利用されない）
    path.rename(tmp_path / "moved.log")
    path.write_text("user", encoding="utf-8")
    os.utime(path, (0, 0))
    assert workspace.sweep_gate_logs([tmp_path], None, "r", own, KEEP, now) == 0
    assert path.exists()


def test_sweep_skips_a_locked_pr_and_removes_the_state_when_only_logs_remain(tmp_path):
    now = 10 * KEEP
    own, other = tmp_path / "rf7", tmp_path / "rf8"
    state8: dict[str, Any] = {}
    _log(other, "local-gate-0-head-1.log", KEEP + DAY, now, state8)
    held = workspace.hold_pr(tmp_path, 8)
    assert workspace.sweep_gate_logs([tmp_path], None, "r", own, KEEP, now) == 0
    held.release()
    assert workspace.sweep_gate_logs([tmp_path], None, "r", own, KEEP, now) == 1
    # 記録がログだけで空になったので、状態ファイルと空のディレクトリも消える。ロックファイルは残る
    assert not other.exists()
    assert (tmp_path / "locks" / "rf8.lock").exists()


def test_sweep_expires_logs_left_at_the_previous_location(tmp_path, monkeypatch):
    # 片付けの済んだ前の位置は `root_of` が返さないので、新しい位置の掃除が見る
    monkeypatch.delenv("NDF_WORKTREE_BASE", raising=False)
    repo = SimpleNamespace(common_dir=lambda: tmp_path / ".git")
    now = 100 * KEEP
    previous = tmp_path / ".worktrees" / ".ndf"
    own = tmp_path / ".ndf" / "var" / "work" / "rf7"
    logs = [_log(previous / f"rf{n}", "local-gate-0-head-1.log", 50 * KEEP, now, {}) for n in (7, 8)]
    held = workspace.hold_pr(previous, 8)
    assert workspace.sweep(repo, own, now) == 1
    assert not (previous / "rf7").exists() and logs[1].exists()
    held.release()
    assert workspace.sweep(repo, own, now) == 1
    assert not (previous / "rf8").exists()


def test_sweep_verify_trees_respects_the_lock_kinds(tmp_path, monkeypatch):
    repo = _repo(tmp_path, "a", monkeypatch)
    head = repo.rev_parse("HEAD")
    paths = {k: tmp_path / "rf7" / k for k in ("none", "ndf", "user")}
    for k, p in paths.items():
        repo.run("worktree", "add", "--detach", str(p), head)
    repo.run("worktree", "lock", "--reason", "ndf cross-refactoring pr7 host=h at=t", str(paths["ndf"]))
    repo.run("worktree", "lock", "--reason", "mine", str(paths["user"]))
    stray = tmp_path / "rf7" / "stray"
    stray.mkdir()
    state: dict[str, Any] = {"verify_trees": [str(p) for p in (*paths.values(), stray)]}
    kept = local_gate.sweep_verify_trees(repo, state, lambda: None)
    assert not paths["none"].exists() and not paths["ndf"].exists()
    assert paths["user"].exists() and stray.exists()
    assert len(kept) == 2
    assert json.dumps(state["verify_trees"]) == json.dumps([str(paths["user"]), str(stray)])


def test_release_keeps_the_path_of_a_verify_dir_it_could_not_remove(tmp_path, monkeypatch):
    repo = _repo(tmp_path, "a", monkeypatch)
    root = tmp_path / "rf7"
    stray = root / "verify-abc"
    stray.mkdir(parents=True)
    store.save(store.path_of(root), {"items": [], "verify_trees": [str(stray)], "gate_logs": []})
    kept, _ = cli._release_held(repo, root)
    assert stray.exists() and len(kept) == 1
    assert store.load(store.path_of(root)) == {"gate_logs": [], "verify_trees": [str(stray)]}
