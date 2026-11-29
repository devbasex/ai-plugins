"""確定仕様化の作業場所の判定と削除（`domains/worktree/spec.py`。#4050 の決定 19）を、一時の git のリポジトリで確かめる。"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable, Optional

import pytest

from ndf.adapters.git import Git
from ndf.adapters.github import Pull
from ndf.domains.worktree import cleanup_decide, create, repo, spec

REF = "origin/develop"
HEAD = "a" * 40


@pytest.mark.parametrize(
    ("ahead", "dirty", "pull", "want"),
    [
        (False, False, None, spec.REMOVE),  # (2) 書くことが無かった
        (True, False, None, spec.KEEP_AHEAD),  # PR を作らずにコミットが残った
        (True, False, ("MERGED", HEAD), spec.REMOVE),  # (1) スカッシュマージで先頭が基の祖先でなくても消す
        (True, False, ("MERGED", "b" * 40), spec.KEEP_NEWER),  # マージした PR に無いローカルのコミット
        (False, False, ("OPEN", HEAD), cleanup_decide.KEEP_OPEN),
        (False, False, ("CLOSED", HEAD), cleanup_decide.KEEP_UNMERGED),
        (False, True, None, cleanup_decide.KEEP_DIRTY),
        (True, True, ("MERGED", HEAD), cleanup_decide.KEEP_DIRTY),
    ],
    ids=["unchanged", "ahead", "merged", "newer", "open", "closed", "dirty", "dirty-merged"],
)
def test_spec_verdict(ahead: bool, dirty: bool, pull: Optional[tuple[str, str]], want: str) -> None:
    assert spec.spec_verdict(ahead, dirty, pull, HEAD) == want
    assert want in cleanup_decide.REASONS


def _pull(branch: str, state: str, merged: bool, head: str) -> Pull:
    return Pull(1, state, merged, head, branch, "develop", "", "clean", "u", "MEMBER")


class FakeHub:
    def __init__(self, pulls: dict[str, list[Pull]]) -> None:
        self.pulls = pulls
        self.asked: list[list[str]] = []

    def pulls_by_head(self, branches: Iterable[str]) -> dict[str, list[Pull]]:
        wanted = list(branches)
        self.asked.append(wanted)
        return {b: self.pulls.get(b, []) for b in wanted}


def _item(main: Path, branch: str) -> repo.Worktree:
    return next(w for w in Git(main).worktrees() if w.branch == branch)


def _commit(path: Path, run_git: Callable[..., str]) -> str:
    (path / "spec.md").write_text("x", encoding="utf-8")
    run_git(path, "add", "spec.md")
    run_git(path, "commit", "-q", "-m", "spec")
    return run_git(path, "rev-parse", "HEAD").strip()


def test_remove_spec_removes_an_unchanged_branch_without_reading_github(main_repo: Path) -> None:
    path = create.create(main_repo, "spec/4050-phases").path
    hub = FakeHub({})
    [got] = spec.remove_spec(Git(main_repo), [_item(main_repo, "spec/4050-phases")], hub, REF)
    assert (got.verdict, got.removed, got.branch_deleted) == (spec.REMOVE, True, True)
    assert not path.exists() and not Git(main_repo).run("branch", "--list", "spec/4050-phases").strip()
    assert hub.asked == [["spec/4050-phases"]]


def test_remove_spec_removes_a_squash_merged_branch_with_the_same_head(main_repo: Path, run_git: Callable[..., str]) -> None:
    path = create.create(main_repo, "spec/4050-phases").path
    head = _commit(path, run_git)
    hub = FakeHub({"spec/4050-phases": [_pull("spec/4050-phases", "closed", True, head)]})
    [got] = spec.remove_spec(Git(main_repo), [_item(main_repo, "spec/4050-phases")], hub, REF)
    assert (got.verdict, got.removed, got.branch_deleted) == (spec.REMOVE, True, True)
    assert not path.exists()


@pytest.mark.parametrize(
    ("pulls", "want"),
    [
        ([], spec.KEEP_AHEAD),
        ([_pull("spec/4050-phases", "open", False, HEAD)], cleanup_decide.KEEP_OPEN),
        ([_pull("spec/4050-phases", "closed", True, HEAD)], spec.KEEP_NEWER),
    ],
    ids=["no-pr", "open", "merged-older-head"],
)
def test_remove_spec_keeps_a_branch_whose_commits_are_not_on_the_base(
    main_repo: Path, run_git: Callable[..., str], pulls: list[Pull], want: str
) -> None:
    path = create.create(main_repo, "spec/4050-phases").path
    _commit(path, run_git)
    hub = FakeHub({"spec/4050-phases": pulls})
    [got] = spec.remove_spec(Git(main_repo), [_item(main_repo, "spec/4050-phases")], hub, REF)
    assert (got.verdict, got.removed, got.branch_deleted) == (want, False, False)
    assert path.exists() and got.item()["reason"] == cleanup_decide.REASONS[want]


def test_remove_spec_keeps_a_dirty_worktree_and_an_unknown_ref_counts_as_ahead(main_repo: Path) -> None:
    dirty = create.create(main_repo, "spec/4050-a").path
    (dirty / "new.txt").write_text("x", encoding="utf-8")
    plain = create.create(main_repo, "spec/4050-b").path
    items = [_item(main_repo, "spec/4050-a"), _item(main_repo, "spec/4050-b")]
    got = {o.branch: o for o in spec.remove_spec(Git(main_repo), items, FakeHub({}), "origin/no-such-branch")}
    assert got["spec/4050-a"].verdict == cleanup_decide.KEEP_DIRTY
    # 基の追跡参照が無ければ、基のブランチに無いコミットがあるとみなして消さない
    assert got["spec/4050-b"].verdict == spec.KEEP_AHEAD
    assert dirty.exists() and plain.exists()


def test_remove_spec_with_no_items_does_not_read_github(main_repo: Path) -> None:
    hub = FakeHub({})
    assert spec.remove_spec(Git(main_repo), [], hub, REF) == []
    assert hub.asked == []
