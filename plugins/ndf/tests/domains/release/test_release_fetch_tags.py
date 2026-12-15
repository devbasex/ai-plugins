"""版上げのタグの取得が、古い追跡ブランチとリモートのブランチの名前の衝突で落ちない（#6141）。"""

from __future__ import annotations

from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters import git as git_mod
from ndf.domains.release import gather


def _stale_docs_clone(tmp_path: Path) -> tuple[Path, Path]:
    """origin に `docs` ブランチとタグ v1.0.0 があり、手元に古い追跡ブランチ `origin/docs/x` が残った clone を作る。"""
    seed, origin, work = tmp_path / "seed", tmp_path / "origin.git", tmp_path / "work"
    seed.mkdir()
    git_sandbox.sh(seed, "init", "-q", "-b", "main")
    git_sandbox.sh(seed, "commit", "-q", "--allow-empty", "-m", "init", identity=True)
    git_sandbox.sh(seed, "branch", "docs/x")
    git_sandbox.sh(tmp_path, "clone", "-q", "--bare", str(seed), str(origin))
    git_sandbox.sh(tmp_path, "clone", "-q", str(origin), str(work))
    # origin で docs/x が消え、組み立て用の docs ができる（手元の origin/docs/x は残る）
    git_sandbox.sh(origin, "branch", "-D", "docs/x")
    git_sandbox.sh(origin, "branch", "docs", "main")
    git_sandbox.sh(origin, "tag", "v1.0.0", "main")
    return origin, work


def test_fetch_tags_passes_with_stale_tracking_branch_under_docs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    origin, work = _stale_docs_clone(tmp_path)
    assert git_sandbox.sh(work, "for-each-ref", "--format=%(refname)", "refs/remotes/origin/docs/") != ""

    gather.fetch_tags(git_mod.Git(work), "origin")

    assert git_sandbox.sh(work, "rev-parse", "v1.0.0", strip=True) == git_sandbox.sh(origin, "rev-parse", "v1.0.0", strip=True)


def test_fetch_tags_still_refuses_a_local_tag_that_differs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    _, work = _stale_docs_clone(tmp_path)
    git_sandbox.sh(work, "commit", "-q", "--allow-empty", "-m", "local", identity=True)
    git_sandbox.sh(work, "tag", "v1.0.0")

    with pytest.raises(git_mod.GitError):
        gather.fetch_tags(git_mod.Git(work), "origin")
