"""`reviewed_pr.synced_base` の、マージ先の取得と取得元の確かめの振る舞い（`--follow-base` の起動と `--base` を渡した起動）。

偽の Git と読む口で直接呼び、読む順序・止まる時点・停止理由に書く用途・返す `Based` を確かめる。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from ndf.adapters import git
from ndf.core.converge import worktree
from ndf.domains.crossreview import reviewed_pr, threads
from ndf.domains.crossreview.settings import DriveStopped

PR = 7
SHA = "a" * 40
TIP = "b" * 40
REPO = "owner/repo"


class FakeGit:
    def __init__(self, calls: list[Any]):
        self.calls = calls

    def remote(self) -> str:
        return "origin"

    def remote_repo(self, remote: str) -> str:
        self.calls.append(("remote_repo", remote))
        return REPO

    def commit_named(self, base: str) -> Optional[str]:
        self.calls.append(("commit_named", base))
        return None


class FakeReader:
    def __init__(self, calls: list[Any], base: str = "sprint/y", repo: str = REPO):
        self.calls, self._base, self._repo = calls, base, repo

    def base(self, window: Optional[threads.Window] = None) -> str:
        self.calls.append(("base", window is not None))
        return self._base

    def repo(self) -> str:
        self.calls.append(("repo",))
        return self._repo


def _cfg(tmp_path: Path, base: str, follow_base: bool, remote_target: Optional[str] = None) -> Any:
    return SimpleNamespace(state_dir=tmp_path, pr=PR, branch="feature", base=base, follow_base=follow_base, remote_target=remote_target)


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """同期を偽物にして、呼ばれた順を 1 つの列に記録する。"""
    seen: list[Any] = []

    def sync(g: Any, head: str, remote: Optional[str] = None, base_branch: Optional[str] = None) -> worktree.SyncResult:
        seen.append(("sync", head, remote, base_branch))
        return worktree.SyncResult("h0", "h1", 0, (), remote or "", TIP)

    monkeypatch.setattr(worktree, "sync_worktree", sync)
    # ディレクトリの conftest が差し替えた取得元を、本物の読み方（`g.remote_repo`）へ戻す
    monkeypatch.setattr(reviewed_pr, "fetch_repo", lambda g, remote: g.remote_repo(remote))
    return seen


def _reader_for(calls: list[Any], **kw: Any):
    def reader_for(pr: int) -> FakeReader:
        calls.append(("reader_for", pr))
        return FakeReader(calls, **kw)

    return reader_for


def test_follow_base_reads_the_target_checks_the_source_then_syncs(tmp_path: Path, calls: list[Any]) -> None:
    got = reviewed_pr.synced_base(_cfg(tmp_path, "main", True), FakeGit(calls), _reader_for(calls))
    assert (got.branch, got.commit, got.remote, got.synced.base) == ("sprint/y", TIP, "origin", TIP)
    # マージ先を読み、取得元を確かめてから、そのマージ先で同期する（`--base` の値は使わない）
    assert calls == [
        ("reader_for", PR),
        ("base", False),
        ("reader_for", PR),
        ("repo",),
        ("remote_repo", "origin"),
        ("sync", "feature", "origin", "sprint/y"),
    ]


def test_base_commit_takes_the_target_for_mvv_and_keeps_the_commit(tmp_path: Path, calls: list[Any]) -> None:
    got = reviewed_pr.synced_base(_cfg(tmp_path, SHA, False), FakeGit(calls), _reader_for(calls))
    assert (got.branch, got.commit, got.remote) == ("sprint/y", SHA, "origin")
    assert calls == [
        ("reader_for", PR),
        ("base", False),
        ("reader_for", PR),
        ("repo",),
        ("remote_repo", "origin"),
        ("sync", "feature", "origin", "sprint/y"),
    ]


@pytest.mark.parametrize("base", ["release", "origin/release"])
def test_base_branch_checks_the_source_without_reading_the_target(tmp_path: Path, calls: list[Any], base: str) -> None:
    got = reviewed_pr.synced_base(_cfg(tmp_path, base, False), FakeGit(calls), _reader_for(calls))
    assert (got.branch, got.commit, got.remote) == ("release", TIP, "origin")
    # 渡したブランチの先頭からラウンドテストの設定を読むので、マージ先は読まずに取得元だけを確かめてから同期する（#5108）
    assert calls == [("reader_for", PR), ("repo",), ("remote_repo", "origin"), ("sync", "feature", "origin", "release")]


@pytest.mark.parametrize(
    ("base", "follow_base", "role", "branch"),
    [
        ("main", True, "比較元", "sprint/y"),
        (SHA, False, "MVV とラウンドテストの設定を読む先", "sprint/y"),
        ("release", False, "MVV とラウンドテストの設定を読む先", "release"),
    ],
    ids=["follow-base", "base-commit", "base-branch"],
)
@pytest.mark.parametrize("fetched", ["fork/repo", None], ids=["other-repo", "unknown"])
def test_source_mismatch_stops_before_sync_and_names_the_use(
    tmp_path: Path,
    calls: list[Any],
    monkeypatch: pytest.MonkeyPatch,
    base: str,
    follow_base: bool,
    role: str,
    branch: str,
    fetched: Optional[str],
) -> None:
    monkeypatch.setattr(reviewed_pr, "fetch_repo", lambda g, remote: fetched)
    with pytest.raises(DriveStopped) as exc:
        reviewed_pr.synced_base(_cfg(tmp_path, base, follow_base), FakeGit(calls), _reader_for(calls))
    assert exc.value.kind == "precondition"
    assert f"ブランチ {branch} を{role}にできない" in str(exc.value)
    assert not [c for c in calls if c[0] == "sync"]


@pytest.mark.parametrize(("base", "follow_base"), [("release", False), ("main", True)], ids=["base-branch", "follow-base"])
def test_source_is_read_right_before_the_fetch_even_if_known_while_preparing(
    tmp_path: Path, calls: list[Any], monkeypatch: pytest.MonkeyPatch, base: str, follow_base: bool
) -> None:
    """準備の段階で作業場所のリモートから対象を決めていても、取得元は取得の直前に同じリモート名で読み直して確かめる。準備の後に
    リモートが変われば、取得する前に止まる（PR 5594 の r4-1）。"""
    monkeypatch.setattr(reviewed_pr, "fetch_repo", lambda g, remote: "fork/repo")
    with pytest.raises(DriveStopped):
        reviewed_pr.synced_base(_cfg(tmp_path, base, follow_base, REPO), FakeGit(calls), _reader_for(calls))
    assert not [c for c in calls if c[0] == "sync"]


@pytest.mark.parametrize(
    ("base", "follow_base"), [("main", True), (SHA, False), ("release", False)], ids=["follow-base", "base-commit", "base-branch"]
)
def test_no_reader_stops_before_sync(tmp_path: Path, calls: list[Any], base: str, follow_base: bool) -> None:
    with pytest.raises(DriveStopped) as exc:
        reviewed_pr.synced_base(_cfg(tmp_path, base, follow_base), FakeGit(calls), None)
    assert exc.value.kind == "precondition"
    assert calls == []


@pytest.mark.parametrize(
    ("base", "follow_base"), [("main", True), (SHA, False), ("release", False)], ids=["follow-base", "base-commit", "base-branch"]
)
def test_unreadable_base_repo_stops_before_sync(tmp_path: Path, calls: list[Any], base: str, follow_base: bool) -> None:
    class Broken(FakeReader):
        def repo(self) -> str:
            raise RuntimeError("通信の失敗")

    with pytest.raises(DriveStopped) as exc:
        reviewed_pr.synced_base(_cfg(tmp_path, base, follow_base), FakeGit(calls), lambda pr: Broken(calls))
    assert exc.value.kind == "precondition"
    assert "ベースリポジトリを読めない" in str(exc.value)
    assert not [c for c in calls if c[0] == "sync"]


@pytest.mark.parametrize(("base", "follow_base"), [("main", True), (SHA, False)], ids=["follow-base", "base-commit"])
def test_window_from_open_window_is_used_to_read_the_target(tmp_path: Path, calls: list[Any], base: str, follow_base: bool) -> None:
    window = threads.Window(1e6, lambda: 0.0, lambda pr: True)
    opened: list[int] = []

    def open_window() -> threads.Window:
        opened.append(1)
        return window

    reviewed_pr.synced_base(_cfg(tmp_path, base, follow_base), FakeGit(calls), _reader_for(calls), open_window)
    assert (opened, ("base", True) in calls) == ([1], True)


def test_short_commit_checks_the_source_again_before_fetching_the_target(
    tmp_path: Path, calls: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """短縮した SHA はまずブランチとして取得を試み、失敗したら PR のマージ先を読んで取得し直す。間に GitHub を読むので、取得し
    直す前にも取得元を確かめ直す（PR 5594 の r5-1）。"""

    class ShortGit(FakeGit):
        def commit_named(self, base: str) -> Optional[str]:
            self.calls.append(("commit_named", base))
            return SHA

    def sync(g: Any, head: str, remote: Optional[str] = None, base_branch: Optional[str] = None) -> worktree.SyncResult:
        calls.append(("sync", head, remote, base_branch))
        if base_branch == "abc1234":
            raise git.GitError("ブランチでない")
        return worktree.SyncResult("h0", "h1", 0, (), remote or "", TIP)

    monkeypatch.setattr(worktree, "sync_worktree", sync)
    got = reviewed_pr.synced_base(_cfg(tmp_path, "abc1234", False), ShortGit(calls), _reader_for(calls))
    assert (got.branch, got.commit) == ("sprint/y", SHA)
    checks = [i for i, c in enumerate(calls) if c[0] == "remote_repo"]
    syncs = [i for i, c in enumerate(calls) if c[0] == "sync"]
    # 取得の 2 回それぞれの直前に、取得元を読む
    assert len(checks) == 2 and checks[0] < syncs[0] < checks[1] < syncs[1]
