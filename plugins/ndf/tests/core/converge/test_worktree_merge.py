"""作業場所の同期の部品: マージ・途中の操作・退避の参照（#4879）。実物の git で確かめる。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ndf.adapters import git
from ndf.core.converge import worktree


def _sh(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, name: str, text: str = "x") -> str:
    (repo / name).write_text(text)
    _sh(repo, "add", name)
    _sh(repo, "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-qm", f"add {name}")
    return _sh(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _sh(tmp_path, "init", "-q", "-b", "main")
    _sh(tmp_path, "config", "user.name", "t")
    _sh(tmp_path, "config", "user.email", "t@e")
    _commit(tmp_path, "base.txt", "base\n")
    return tmp_path


def _g(repo: Path) -> git.Git:
    return git.Git(repo)


def _branch_from_base(repo: Path, name: str, file: str, text: str = "x") -> str:
    _sh(repo, "checkout", "-q", "-b", name, "main")
    sha = _commit(repo, file, text)
    _sh(repo, "checkout", "-q", "main")
    return sha


def test_merge_in_makes_a_merge_commit_on_diverged_history(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "pr.txt")
    mine = _commit(repo, "mine.txt")
    done = worktree.merge_in(_g(repo), other, "merge pr")
    assert done.conflicts == () and done.before == mine and done.source == other
    assert _sh(repo, "rev-list", "--parents", "-n1", "HEAD").split()[1:] == [mine, other]
    assert _sh(repo, "log", "-1", "--format=%s") == "merge pr"


def test_merge_in_fast_forwards_without_a_merge_commit(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "pr.txt")
    done = worktree.merge_in(_g(repo), other, "merge pr")
    assert done.after == other == _sh(repo, "rev-parse", "HEAD")


def test_merge_in_does_nothing_when_already_contained(repo: Path) -> None:
    base = _sh(repo, "rev-parse", "HEAD")
    _commit(repo, "more.txt")
    head = _sh(repo, "rev-parse", "HEAD")
    done = worktree.merge_in(_g(repo), base, "merge")
    assert (done.before, done.after, done.conflicts) == (head, head, ())


def test_merge_in_leaves_conflict_and_merge_head(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "base.txt", "theirs\n")
    _commit(repo, "base.txt", "mine\n")
    done = worktree.merge_in(_g(repo), other, "merge pr")
    assert done.conflicts == ("base.txt",) and done.after == done.before
    assert worktree.in_progress(_g(repo)) == "MERGE_HEAD"


def test_merge_in_refuses_dirty_tracked_files(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "pr.txt")
    (repo / "base.txt").write_text("dirty\n")
    with pytest.raises(worktree.SyncRefused):
        worktree.merge_in(_g(repo), other, "merge pr")


def test_merge_in_refuses_untracked_file_that_would_be_overwritten(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "pr.txt", "theirs\n")
    _commit(repo, "mine.txt")
    (repo / "pr.txt").write_text("untracked\n")
    with pytest.raises(worktree.SyncRefused):
        worktree.merge_in(_g(repo), other, "merge pr")
    assert (repo / "pr.txt").read_text() == "untracked\n"


def test_merge_in_refuses_while_an_operation_is_in_progress(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "base.txt", "theirs\n")
    _commit(repo, "base.txt", "mine\n")
    worktree.merge_in(_g(repo), other, "merge pr")
    with pytest.raises(worktree.SyncRefused):
        worktree.merge_in(_g(repo), other, "again")


def test_merge_in_changes_nothing_when_it_fails_without_conflicts(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "pr.txt")
    mine = _commit(repo, "mine.txt")
    hook = repo / ".git" / "hooks" / "commit-msg"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(worktree.SyncRefused):
        worktree.merge_in(_g(repo), other, "merge pr")
    assert worktree.in_progress(_g(repo)) is None
    assert _sh(repo, "rev-parse", "HEAD") == mine and _sh(repo, "status", "--porcelain") == ""


def test_in_progress_is_none_when_nothing_is_running(repo: Path) -> None:
    assert worktree.in_progress(_g(repo)) is None


def test_in_progress_names_revert_head(repo: Path) -> None:
    first = _commit(repo, "base.txt", "a\n")
    _commit(repo, "base.txt", "b\n")
    subprocess.run(["git", "revert", "--no-edit", first], cwd=repo, capture_output=True)
    assert worktree.in_progress(_g(repo)) == "REVERT_HEAD"


def test_ref_save_list_delete(repo: Path) -> None:
    sha = _sh(repo, "rev-parse", "HEAD")
    g = _g(repo)
    worktree.save_ref(g, "refs/ndf/keep/a", sha)
    assert worktree.refs_under(g, "refs/ndf/keep/") == [("refs/ndf/keep/a", sha)]
    assert worktree.delete_ref(g, "refs/ndf/keep/a", sha) is True
    assert worktree.refs_under(g, "refs/ndf/keep/") == []


def test_save_ref_does_not_overwrite_an_existing_name(repo: Path) -> None:
    first = _sh(repo, "rev-parse", "HEAD")
    second = _commit(repo, "more.txt")
    g = _g(repo)
    worktree.save_ref(g, "refs/ndf/keep/a", first)
    with pytest.raises(worktree.SyncRefused):
        worktree.save_ref(g, "refs/ndf/keep/a", second)
    assert worktree.refs_under(g, "refs/ndf/keep/") == [("refs/ndf/keep/a", first)]


def test_delete_ref_keeps_a_ref_that_moved(repo: Path) -> None:
    first = _sh(repo, "rev-parse", "HEAD")
    second = _commit(repo, "more.txt")
    g = _g(repo)
    worktree.save_ref(g, "refs/ndf/keep/a", second)
    assert worktree.delete_ref(g, "refs/ndf/keep/a", first) is False
    assert worktree.refs_under(g, "refs/ndf/keep/") == [("refs/ndf/keep/a", second)]
