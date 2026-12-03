"""`merged_tree`: 2 つのコミットをメモリの上でマージしたツリーと衝突したファイル（`crossreview` とまとめの PR の確かめが共有する）。"""

from __future__ import annotations

from pathlib import Path

import git_sandbox

from ndf.adapters import git as git_mod
from ndf.adapters import git_merge


def _commit(repo: Path, name: str, text: str, message: str) -> str:
    (repo / name).write_text(text, encoding="utf-8")
    git_sandbox.sh(repo, "add", "-A")
    git_sandbox.sh(repo, "commit", "-q", "-m", message)
    return git_sandbox.sh(repo, "rev-parse", "HEAD").strip()


def test_merged_tree_returns_the_tree_without_touching_the_working_copy(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git_sandbox.sh(repo, "init", "-q", "-b", "main")
    git_sandbox.sh(repo, "config", "user.email", "t@example.com")
    git_sandbox.sh(repo, "config", "user.name", "t")
    base = _commit(repo, "a.txt", "a\n", "base")
    ours = _commit(repo, "b.txt", "b\n", "ours")
    git_sandbox.sh(repo, "switch", "-q", "-c", "theirs", base)
    theirs = _commit(repo, "c.txt", "c\n", "theirs")
    git_sandbox.sh(repo, "switch", "-q", "main")
    before = git_sandbox.sh(repo, "status", "--porcelain")
    tree, conflicted = git_merge.merged_tree(git_mod.Git(repo), ours, theirs)
    assert conflicted == () and git_mod.FULL_SHA.match(tree)
    assert sorted(git_sandbox.sh(repo, "ls-tree", "--name-only", tree).split()) == ["a.txt", "b.txt", "c.txt"]
    assert git_sandbox.sh(repo, "status", "--porcelain") == before


def test_merged_tree_reports_the_conflicting_files(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git_sandbox.sh(repo, "init", "-q", "-b", "main")
    git_sandbox.sh(repo, "config", "user.email", "t@example.com")
    git_sandbox.sh(repo, "config", "user.name", "t")
    base = _commit(repo, "a.txt", "a\n", "base")
    ours = _commit(repo, "a.txt", "ours\n", "ours")
    git_sandbox.sh(repo, "switch", "-q", "-c", "theirs", base)
    theirs = _commit(repo, "a.txt", "theirs\n", "theirs")
    _, conflicted = git_merge.merged_tree(git_mod.Git(repo), ours, theirs)
    assert conflicted == ("a.txt",)
