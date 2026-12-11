"""`merged_tree`・`merged_start`: 2 つのコミットをメモリの上でマージしたツリーと、そこから決める比較の起点（`crossreview`・工程の判定・まとめの PR の確かめが共有する）。"""

from __future__ import annotations

from pathlib import Path

import git_sandbox
import pytest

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


# --- merged_start: 集めた時点 G より後にマージ先のマージがあれば、G とマージ先を自動マージした状態を起点にする（#4721 の決定 2） ---


def _sprint(tmp_path: Path) -> tuple[Path, str, str]:
    """main の最初のコミットから切った sprint で G を積んだリポジトリ。(場所, 最初のコミット, G)。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    git_sandbox.sh(repo, "init", "-q", "-b", "main")
    git_sandbox.sh(repo, "config", "user.email", "t@example.com")
    git_sandbox.sh(repo, "config", "user.name", "t")
    base = _commit(repo, "a.txt", "a\n", "base")
    git_sandbox.sh(repo, "switch", "-q", "-c", "sprint")
    return repo, base, _commit(repo, "s.txt", "s\n", "gathered")


def _main_then_merged(repo: Path, name: str, text: str) -> tuple[str, str]:
    """main に 1 つ積んで sprint へマージする。(main の先頭, sprint の HEAD)。"""
    git_sandbox.sh(repo, "switch", "-q", "main")
    tip = _commit(repo, name, text, "main")
    git_sandbox.sh(repo, "switch", "-q", "sprint")
    git_sandbox.sh(repo, "merge", "-q", "--no-ff", "--no-edit", "main")
    return tip, git_sandbox.sh(repo, "rev-parse", "HEAD").strip()


def test_merged_start_merges_the_start_and_the_merged_target(tmp_path: Path) -> None:
    repo, _, start = _sprint(tmp_path)
    tip, head = _main_then_merged(repo, "m.txt", "m\n")
    got = git_merge.merged_start(git_mod.Git(repo), start, head, tip)
    assert got.conflicted == () and got.tree is not None
    assert sorted(git_sandbox.sh(repo, "ls-tree", "--name-only", got.tree).split()) == ["a.txt", "m.txt", "s.txt"]


def test_merged_start_reports_the_conflicting_files(tmp_path: Path) -> None:
    repo, _, start = _sprint(tmp_path)
    git_sandbox.sh(repo, "switch", "-q", "main")
    tip = _commit(repo, "s.txt", "main\n", "main")
    git_sandbox.sh(repo, "switch", "-q", "sprint")
    git_sandbox.sh(repo, "merge", "-q", "-X", "ours", "--no-edit", "main")
    head = git_sandbox.sh(repo, "rev-parse", "HEAD").strip()
    got = git_merge.merged_start(git_mod.Git(repo), start, head, tip)
    assert got.tree is not None and got.conflicted == ("s.txt",)


def test_merged_start_keeps_the_start_when_nothing_was_merged_after_it(tmp_path: Path) -> None:
    """マージ先の最新が G の祖先か G と同じなら、ツリーを作らない。"""
    repo, base, start = _sprint(tmp_path)
    head = _commit(repo, "t.txt", "t\n", "after")
    g = git_mod.Git(repo)
    assert git_merge.merged_start(g, start, head, base) == git_merge.MergedStart(None, ())
    assert git_merge.merged_start(g, start, head, start) == git_merge.MergedStart(None, ())


def test_merged_start_keeps_the_start_when_the_target_is_head_and_the_pr_is_not_known_to_be_open(tmp_path: Path) -> None:
    """`head` がマージ先の祖先: PR がマージ先へ入った後の読み直しと見分けられないので、差し引かない。"""
    repo, _, start = _sprint(tmp_path)
    head = _commit(repo, "t.txt", "t\n", "after")
    assert git_merge.merged_start(git_mod.Git(repo), start, head, head) == git_merge.MergedStart(None, ())


def test_left_out_end_is_the_one_rule_for_the_diff_and_the_round_records(tmp_path: Path) -> None:
    """PR 5577 の r5-2・r5-4: 差し引く変更の終わりは、差分の生成とラウンドの記録が同じ規則で決める。マージ先との merge-base が
    起点の祖先なら差し引かない。"""
    repo, base, start = _sprint(tmp_path)
    head = _commit(repo, "t.txt", "t\n", "after")
    g = git_mod.Git(repo)
    assert git_merge.left_out_end(g, start, head, base, True) == ""
    assert git_merge.left_out_end(g, start, head, start, True) == ""
    assert (git_merge.left_out_end(g, start, head, head, True), git_merge.left_out_end(g, start, head, head, False)) == (head, "")
    assert git_merge.merged_start(g, start, head, "0" * 40, end="") == git_merge.MergedStart(None, ())


def test_merged_start_right_after_a_fast_forward_with_an_open_pr_is_the_tree_of_head(tmp_path: Path, monkeypatch) -> None:
    """自動マージの結果は `head` のツリーと決まるので、`merge-tree` を打たない（PR 5577 の r1-6）。"""
    repo, _, start = _sprint(tmp_path)
    head = _commit(repo, "t.txt", "t\n", "after")
    monkeypatch.setattr(git_merge, "merged_tree", lambda *_a: pytest.fail("merge-tree を打った"))
    got = git_merge.merged_start(git_mod.Git(repo), start, head, head, opened=True)
    assert got == git_merge.MergedStart(f"{head}^{{tree}}", ())


def test_merged_start_uses_the_known_end(tmp_path: Path, monkeypatch) -> None:
    """求め済みの差し引く変更の終わりを渡せば、merge-base も祖先の確かめも打たない（PR 5577 の r5-4）。"""
    repo, _, start = _sprint(tmp_path)
    tip, head = _main_then_merged(repo, "m.txt", "m\n")
    g = git_mod.Git(repo)
    monkeypatch.setattr(git_mod.Git, "merge_base", lambda *_a: pytest.fail("merge-base を打った"))
    assert git_merge.merged_start(g, start, head, tip, end="") == git_merge.MergedStart(None, ())


def test_merged_start_fails_on_a_commit_that_is_not_here(tmp_path: Path) -> None:
    repo, _, start = _sprint(tmp_path)
    with pytest.raises(git_mod.GitError):
        git_merge.merged_start(git_mod.Git(repo), start, start, "0" * 40)
