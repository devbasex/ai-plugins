"""`diff_facts._remote_tip` と `diff_facts._merge_tip` のリモートの有無の判定とリモート名の取得（I-009 の振る舞いの固定）。

2 つの関数は「`git remote` が空ならリモートを持たない」と判定し、持てば `Git.remote()`（`.ndf/worktree.json` の `remote`）の名前を使う。
判定を 1 つの関数へまとめる前後で、次が変わらないことを確かめる。

- リモートを持たなければリモート名を求めない（`.ndf/worktree.json` が壊れていても失敗しない）
- リモートを持てば、`git remote` の先頭ではなく `.ndf/worktree.json` の `remote` の名前で取得する
- detached HEAD では `_remote_tip` が None、`_merge_tip` は PR を読まずにリモートからマージ先を取得する
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest
import strategy_fixture

from ndf.adapters import git as git_mod
from ndf.progress import command, diff_facts

SPRINT = {"branch": "sprint/s1"}


def _git(repo: Path, *args: str) -> str:
    env = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    return subprocess.run(["git", "-C", str(repo), *env, *args], check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, changed: Mapping[str, str]) -> str:
    for name, content in changed.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "change")
    return _git(repo, "rev-parse", "HEAD")


def _gathered(repo: Path) -> str:
    """ベースブランチ develop から切ったスプリントブランチ sprint/s1 にユニットを 1 つ集め、集めた時点を返す。"""
    _git(repo, "checkout", "-q", "-b", "develop")
    strategy_fixture.write(repo, "web-develop")
    _commit(repo, {"README.md": "base\n"})
    _git(repo, "checkout", "-q", "-b", "sprint/s1")
    return _commit(repo, {"src/unit.py": "u = 1\n"})


def _bare(tmp_path: Path, name: str) -> Path:
    path = tmp_path / f"{name}.git"
    subprocess.run(["git", "init", "-q", "--bare", str(path)], check=True)
    return path


def _add_remote(repo: Path, tmp_path: Path, name: str) -> Path:
    """`name` のリモートを足し、develop と sprint/s1 を push する。"""
    path = _bare(tmp_path, name)
    _git(repo, "remote", "add", name, str(path))
    _git(repo, "push", "-q", name, "develop", "sprint/s1")
    return path


def _worktree_remote(repo: Path, value: object) -> None:
    """メインディレクトリの `.ndf/worktree.json` の `remote` を `value` にする（コミットしない）。"""
    path = repo / ".ndf" / "worktree.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "remote": value}) + "\n", encoding="utf-8")


def _broken_worktree_settings(repo: Path) -> None:
    """JSON としては読めるが、リモート名を求めると `RemoteError` になる `.ndf/worktree.json`（`remote` が `-` で始まる）。"""
    _worktree_remote(repo, "-bad")


def _record_pr(monkeypatch, target: str | None) -> list[tuple[str, str]]:
    """`_open_pr_target` を差し替え、渡されたリモート名とブランチを記録する。"""
    seen: list[tuple[str, str]] = []

    def fake(_git, remote, branch):
        seen.append((remote, branch))
        return target

    monkeypatch.setattr(diff_facts, "_open_pr_target", fake)
    return seen


# --- リモートを持たない ---------------------------------------------------------------------------


def test_remote_tip_is_none_without_a_remote(repo):
    gathered = _gathered(repo)
    assert diff_facts._remote_tip(git_mod.Git(repo), SPRINT, gathered) is None


def test_merge_tip_reads_the_local_base_without_a_remote_and_does_not_read_the_pr(repo, monkeypatch):
    _gathered(repo)
    seen = _record_pr(monkeypatch, "main")
    tip = diff_facts._merge_tip(git_mod.Git(repo), SPRINT, repo)
    assert tip == (_git(repo, "rev-parse", "refs/heads/develop"), False)
    assert seen == []


def test_without_a_remote_the_remote_name_is_not_asked(repo, monkeypatch):
    # リモートの有無を先に決め、持たなければ `.ndf/worktree.json` を読まない（`remote` の値が誤っていても失敗しない）
    gathered = _gathered(repo)
    _broken_worktree_settings(repo)
    _record_pr(monkeypatch, None)
    g = git_mod.Git(repo)
    assert diff_facts._remote_tip(g, SPRINT, gathered) is None
    assert diff_facts._merge_tip(g, SPRINT, repo) == (_git(repo, "rev-parse", "refs/heads/develop"), False)


# --- リモートを持つ -------------------------------------------------------------------------------


def test_remote_tip_reads_the_sprint_branch_of_the_remote(repo, tmp_path):
    gathered = _gathered(repo)
    _add_remote(repo, tmp_path, "origin")
    assert diff_facts._remote_tip(git_mod.Git(repo), SPRINT, gathered) == gathered


def test_merge_tip_reads_the_base_from_the_remote_and_reports_the_open_pr(repo, tmp_path, monkeypatch):
    _gathered(repo)
    _add_remote(repo, tmp_path, "origin")
    seen = _record_pr(monkeypatch, "develop")
    tip = diff_facts._merge_tip(git_mod.Git(repo), SPRINT, repo)
    assert tip == (_git(repo, "rev-parse", "develop"), True)
    assert seen == [("origin", "sprint/s1")]


def test_merge_tip_without_an_open_pr_uses_the_strategy_target_and_reports_no_pr(repo, tmp_path, monkeypatch):
    _gathered(repo)
    _add_remote(repo, tmp_path, "origin")
    _record_pr(monkeypatch, None)
    assert diff_facts._merge_tip(git_mod.Git(repo), SPRINT, repo) == (_git(repo, "rev-parse", "develop"), False)


def test_the_remote_name_comes_from_the_worktree_settings_not_the_first_remote(repo, tmp_path, monkeypatch):
    # `git remote` の先頭（a-first）ではなく、`.ndf/worktree.json` の `remote`（upstream）から読む
    gathered = _gathered(repo)
    first = _add_remote(repo, tmp_path, "a-first")
    _add_remote(repo, tmp_path, "upstream")
    pushed = _commit(repo, {"src/more.py": "m = 1\n"})
    _git(repo, "push", "-q", "upstream", "sprint/s1")
    _git(repo, "reset", "-q", "--hard", gathered)
    _git(repo, "--git-dir", str(first), "update-ref", "refs/heads/develop", gathered)
    _worktree_remote(repo, "upstream")
    seen = _record_pr(monkeypatch, "develop")
    g = git_mod.Git(repo)
    assert diff_facts._remote_tip(g, SPRINT, gathered) == pushed
    assert diff_facts._merge_tip(g, SPRINT, repo) == (_git(repo, "rev-parse", "develop"), True)
    assert seen == [("upstream", "sprint/s1")]


def test_a_configured_remote_that_does_not_exist_cannot_be_read(repo, tmp_path, monkeypatch):
    # リモートを持てば、設定の名前のリモートが無くても既定へ代えずに失敗する
    gathered = _gathered(repo)
    _add_remote(repo, tmp_path, "origin")
    _worktree_remote(repo, "missing")
    _record_pr(monkeypatch, None)
    g = git_mod.Git(repo)
    with pytest.raises(command.FactUnknown, match="レビューする PR の HEAD を取得できない"):
        diff_facts._remote_tip(g, SPRINT, gathered)
    with pytest.raises(command.FactUnknown, match="マージ先のブランチ develop を読み込めない"):
        diff_facts._merge_tip(g, SPRINT, repo)


def test_with_a_remote_broken_worktree_settings_are_an_error(repo, tmp_path, monkeypatch):
    gathered = _gathered(repo)
    _add_remote(repo, tmp_path, "origin")
    _broken_worktree_settings(repo)
    _record_pr(monkeypatch, None)
    g = git_mod.Git(repo)
    with pytest.raises(git_mod.RemoteError):
        diff_facts._remote_tip(g, SPRINT, gathered)
    with pytest.raises(git_mod.RemoteError):
        diff_facts._merge_tip(g, SPRINT, repo)


# --- detached HEAD --------------------------------------------------------------------------------


def test_detached_head_with_a_remote_reads_no_pr_but_reads_the_base_from_the_remote(repo, tmp_path, monkeypatch):
    gathered = _gathered(repo)
    _add_remote(repo, tmp_path, "origin")
    _git(repo, "checkout", "-q", "--detach")
    seen = _record_pr(monkeypatch, "main")
    g = git_mod.Git(repo)
    assert diff_facts._remote_tip(g, {}, gathered) is None
    assert diff_facts._merge_tip(g, {}, repo) == (_git(repo, "rev-parse", "develop"), False)
    assert seen == []


def test_detached_head_with_a_remote_does_not_ask_the_remote_name_for_the_pr_tip(repo, tmp_path):
    # `_remote_tip` はブランチを先に決め、detached HEAD ならリモート名を求めない
    gathered = _gathered(repo)
    _add_remote(repo, tmp_path, "origin")
    _git(repo, "checkout", "-q", "--detach")
    _broken_worktree_settings(repo)
    assert diff_facts._remote_tip(git_mod.Git(repo), {}, gathered) is None
