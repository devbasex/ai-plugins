"""作業場所の同期の部品: マージ・途中の操作・退避の参照（#4879）。

マージと参照の結果は実物の git で確かめ、最初のコミットはこのファイルで 1 回だけ作って写す。git の動作によらない判定は
`Git.runner` を差し替えて確かめる。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from ndf.adapters import git
from ndf.core.converge import worktree

SECRET = "https://user:token@example.com/x"


def _sh(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, name: str, text: str = "x") -> str:
    (repo / name).parent.mkdir(exist_ok=True)
    (repo / name).write_text(text)
    _sh(repo, "add", "-f", name)
    _sh(repo, "commit", "-qm", f"add {name}")
    return _sh(repo, "rev-parse", "HEAD")


def _configure(repo: Path, text: str) -> None:
    with (repo / ".git" / "config").open("a") as f:
        f.write(text)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("template")
    _sh(path, "init", "-q", "-b", "main")
    _configure(path, "[user]\n\tname = t\n\temail = t@e\n")
    (path / "old").mkdir()
    (path / "old" / "kept.txt").write_text("kept\n")
    _sh(path, "add", "old")
    _commit(path, "base.txt", "base\n")
    return path


@pytest.fixture
def repo(template: Path, tmp_path: Path) -> Path:
    return shutil.copytree(template, tmp_path / "repo")


def _g(repo: Path) -> git.Git:
    return git.Git(repo)


def _answering(*answers: git.Completed) -> tuple[git.Git, list[list[str]]]:
    """git を起動せず `answers` を順に返す `Git` と、渡された引数の記録。"""
    calls: list[list[str]] = []

    def run(args: list[str], _cwd: object) -> git.Completed:
        calls.append(args)
        return answers[len(calls) - 1]

    return git.Git(Path("/nonexistent"), run), calls


def _hook(repo: Path, name: str, body: str) -> None:
    hook = repo / ".git" / "hooks" / name
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\n{body}\n")
    hook.chmod(0o755)


def _branch_from_base(repo: Path, name: str, file: str, text: str = "x") -> str:
    _sh(repo, "checkout", "-q", "-b", name, "main")
    sha = _commit(repo, file, text)
    _sh(repo, "checkout", "-q", "main")
    return sha


def test_merge_in_makes_a_merge_commit_whatever_the_branch_merge_options(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "pr.txt")
    mine = _commit(repo, "mine.txt")
    _configure(repo, '[merge]\n\tff = only\n[branch "main"]\n\tmergeOptions = --no-commit -s ours\n')
    done = worktree.merge_in(_g(repo), other, "merge pr")
    assert done.conflicts == () and done.before == mine and done.source == other
    assert _sh(repo, "log", "-1", "--format=%H %P %s") == f"{done.after} {mine} {other} merge pr"
    assert (repo / "pr.txt").exists()


def test_merge_in_fast_forwards_then_does_nothing_when_contained(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "pr.txt")
    _configure(repo, "[merge]\n\tff = false\n")
    assert worktree.merge_in(_g(repo), other, "merge pr").after == other == _sh(repo, "rev-parse", "HEAD")
    again = worktree.merge_in(_g(repo), other, "merge pr")
    assert (again.before, again.after, again.conflicts) == (other, other, ())


def test_merge_in_leaves_a_conflict_and_commits_once_rerere_has_resolved_it(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "base.txt", "theirs\n")
    mine = _commit(repo, "base.txt", "mine\n")
    _configure(repo, "[rerere]\n\tenabled = true\n\tautoupdate = true\n")
    done = worktree.merge_in(_g(repo), other, "merge pr")
    assert done.conflicts == ("base.txt",) and done.after == done.before
    assert worktree.in_progress(_g(repo)) == "MERGE_HEAD"
    _commit(repo, "base.txt", "both\n")
    _sh(repo, "reset", "-q", "--hard", mine)
    done = worktree.merge_in(_g(repo), other, "merge pr")
    assert done.conflicts == () and (repo / "base.txt").read_text() == "both\n"
    assert _sh(repo, "log", "-1", "--format=%H %P %s") == f"{done.after} {mine} {other} merge pr"


def test_merge_in_keeps_the_signature_check_of_the_branch(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "pr.txt")
    _configure(repo, '[branch "main"]\n\tmergeOptions = --no-commit --verify-signatures\n')
    with pytest.raises(worktree.SyncRefused, match="署名を検証できない"):
        worktree.merge_in(_g(repo), other, "merge pr")
    assert not (repo / "pr.txt").exists()


def test_merge_in_restores_the_files_when_a_hook_refuses_the_fast_forward(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "base.txt", "theirs\n")
    _hook(repo, "reference-transaction", '[ "$1" = prepared ] && grep -q refs/heads/main && exit 1\nexit 0')
    with pytest.raises(worktree.SyncRefused, match="hook が拒んだ"):
        worktree.merge_in(_g(repo), other, "merge pr")
    assert (repo / "base.txt").read_text() == "base\n" and _sh(repo, "status", "--porcelain") == ""


def test_merge_in_hides_the_output_of_a_failed_preview(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = _branch_from_base(repo, "pr", "pr.txt")

    def failing(*_: object) -> None:
        raise git.GitError("driver: token")

    monkeypatch.setattr(worktree, "merge_preview", failing)
    with pytest.raises(worktree.SyncRefused) as refused:
        worktree.merge_in(_g(repo), other, "merge pr")
    assert "token" not in str(refused.value)


def test_merge_in_refuses_dirty_tracked_files() -> None:
    g, calls = _answering(git.Completed(0, " M base.txt\n", ""))
    with pytest.raises(worktree.SyncRefused):
        worktree.merge_in(g, "pr", "merge pr")
    assert [c[0] for c in calls] == ["status"]


def test_merge_in_refuses_an_ignored_file_where_a_renamed_directory_receives_a_file(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "old/settings.ini", "theirs\n")
    _sh(repo, "mv", "old", "new")
    head = _commit(repo, ".gitignore", "settings.ini\n")
    (repo / "new" / "settings.ini").write_text("untracked\n")
    with pytest.raises(worktree.SyncRefused, match="new/settings.ini"):
        worktree.merge_in(_g(repo), other, "merge pr")
    assert (repo / "new" / "settings.ini").read_text() == "untracked\n"
    assert _sh(repo, "rev-parse", "HEAD") == head


def test_merge_in_keeps_an_untracked_file_the_merge_does_not_write(repo: Path) -> None:
    other = _branch_from_base(repo, "pr", "pr.txt")
    _sh(repo, "rm", "-q", "old/kept.txt")
    _commit(repo, "mine.txt")
    (repo / "old").mkdir(exist_ok=True)
    (repo / "old" / "kept.txt").write_text("untracked\n")
    assert worktree.merge_in(_g(repo), other, "merge pr").conflicts == ()
    assert (repo / "old" / "kept.txt").read_text() == "untracked\n"


def test_merge_in_changes_nothing_and_hides_hook_output_when_a_hook_refuses(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = _branch_from_base(repo, "pr", "pr.txt")
    mine = _commit(repo, "mine.txt")
    _hook(repo, "commit-msg", f"echo {SECRET} >&2\nexit 1")
    (repo / "note.txt").write_text("untracked\n")
    # 未追跡のファイルとの確かめで求めた衝突の有無を使い、マージした結果を求め直さない
    monkeypatch.setattr(worktree.git_merge, "merged_tree", lambda *_: pytest.fail("求め直した"))
    with pytest.raises(worktree.SyncRefused) as refused:
        worktree.merge_in(_g(repo), other, "merge pr")
    assert "token" not in str(refused.value) and "終了コード 1" in str(refused.value)
    assert worktree.in_progress(_g(repo)) is None
    assert _sh(repo, "rev-parse", "HEAD") == mine and _sh(repo, "status", "--porcelain") == "?? note.txt"


@pytest.mark.parametrize("name", ["REVERT_HEAD", "rebase-merge"])
def test_merge_in_refuses_from_a_subdirectory_while_an_operation_is_in_progress(repo: Path, name: str) -> None:
    left = repo / ".git" / name
    if name.endswith("HEAD"):
        shutil.copy(repo / ".git" / "refs" / "heads" / "main", left)
    else:
        left.mkdir()
    with pytest.raises(worktree.SyncRefused, match=name):
        worktree.merge_in(_g(repo / "old"), "HEAD", "merge")


def test_refs_are_saved_once_and_deleted_only_while_unmoved(repo: Path) -> None:
    first = _sh(repo, "rev-parse", "HEAD")
    second = _commit(repo, "more.txt")
    g = _g(repo)
    worktree.save_ref(g, "refs/ndf/keep/a", first)
    with pytest.raises(worktree.SyncRefused):
        worktree.save_ref(g, "refs/ndf/keep/a", second)
    assert worktree.delete_ref(g, "refs/ndf/keep/a", second) is False
    assert worktree.refs_under(g, "refs/ndf/keep/") == [("refs/ndf/keep/a", first)]
    assert worktree.delete_ref(g, "refs/ndf/keep/a", first) is True
    assert worktree.refs_under(g, "refs/ndf/keep/") == []


def test_delete_ref_does_not_follow_a_symbolic_ref(repo: Path) -> None:
    sha = _sh(repo, "rev-parse", "HEAD")
    link = repo / ".git" / "refs" / "ndf" / "keep"
    link.parent.mkdir()
    link.write_text("ref: refs/heads/main\n")
    worktree.delete_ref(_g(repo), "refs/ndf/keep", sha)
    assert worktree.refs_under(_g(repo), "refs/heads/") == [("refs/heads/main", sha)]


@pytest.mark.parametrize("sha", ["", "0" * 40, "abc1234"])
def test_delete_ref_does_not_start_git_without_a_full_sha(sha: str) -> None:
    g, calls = _answering()
    assert worktree.delete_ref(g, "refs/ndf/keep/a", sha) is False
    assert calls == []


def test_save_ref_hides_hook_output() -> None:
    g, _ = _answering(git.Completed(1, "", ""), git.Completed(128, "", f"hook: {SECRET}"))
    with pytest.raises(worktree.SyncRefused) as refused:
        worktree.save_ref(g, "refs/ndf/keep/a", "a" * 40)
    assert "token" not in str(refused.value) and "終了コード 128" in str(refused.value)


def test_save_ref_does_not_write_over_a_symbolic_ref() -> None:
    g, calls = _answering(git.Completed(0, "refs/heads/unborn\n", ""))
    with pytest.raises(worktree.SyncRefused):
        worktree.save_ref(g, "refs/ndf/keep/a", "a" * 40)
    assert [c[0] for c in calls] == ["symbolic-ref"]
