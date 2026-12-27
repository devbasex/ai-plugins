"""`ndf records issues check`（`ndf.domains.records.issues_cmd`。#5300 の詳細設計の issues_cmd）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import git_sandbox
import pytest

from ndf import cli
from ndf.adapters.git import GitError
from ndf.adapters.github import GitHubError
from ndf.adapters.github_pulls import Unread
from ndf.contracts import result
from ndf.domains.records import issues_cmd


class FakeHub:
    """`aliased_partial` だけを持つ GitHub。`states` は番号 → 状態（無い番号は読めない）。照会の回数を数える。"""

    def __init__(self, repo: str, states: dict[int, str], *, failing: bool = False) -> None:
        self.repo = repo
        self.states = states
        self.failing = failing
        self.calls: list[list[int]] = []

    def aliased_partial(self, selections: dict[str, str]) -> tuple[dict[str, Any], list[Unread]]:
        if self.failing:
            raise GitHubError("down")
        self.calls.append(sorted(int(k) for k in selections))
        got = {k: ({"state": self.states[int(k)]} if int(k) in self.states else None) for k in selections}
        missed = tuple(k for k, v in got.items() if v is None)
        return got, ([Unread(missed, GitHubError("not found"))] if missed else [])


def _write(root: Path, rel: str, text: str = "x\n") -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


def _repo(tmp_path: Path, name: str = "r") -> Path:
    root = tmp_path / name
    root.mkdir()
    git_sandbox.sh(root, "init", "-q", "-b", "main")
    git_sandbox.sh(root, "remote", "add", "origin", f"https://github.com/o/{name}.git")
    _write(root, "README.md")
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-qm", "root", identity=True)
    return root


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    return _repo(tmp_path)


def _check(roots: list[Path], hubs: dict[Path, FakeHub]) -> dict[str, Any]:
    got = issues_cmd.check(roots, lambda r: hubs[r])  # type: ignore[arg-type,return-value]
    assert result.errors(got, result.code_for(got)) == []
    return got


def _rows(got: dict[str, Any], category: str) -> list[dict[str, Any]]:
    return [i for i in got["items"] if i["category"] == category]


def test_check_reports_a_closed_issue_directory_tracked_or_not_with_per_file_tracking(root: Path) -> None:
    _write(root, "issues/7/design.md")
    git_sandbox.sh(root, "add", "issues/7/design.md")
    _write(root, "issues/7/requirements.md")  # 追跡していない
    hub = FakeHub("o/r", {7: "CLOSED"})
    got = _check([root], {root: hub})
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "check_failed")
    [row] = _rows(got, "stale_docs")
    assert (row["numbers"], row["path"], row["root"]) == ([7], "issues/7", str(root))
    assert {e["path"]: e["tracked"] for e in row["entries"]} == {"issues/7/design.md": True, "issues/7/requirements.md": False}


def test_check_reports_an_untracked_only_closed_directory(root: Path) -> None:
    _write(root, "issues/8/requirements.md")
    got = _check([root], {root: FakeHub("o/r", {8: "CLOSED"})})
    [row] = _rows(got, "stale_docs")
    assert [e["tracked"] for e in row["entries"]] == [False]


def test_check_does_not_report_a_directory_shared_with_an_open_issue(root: Path) -> None:
    _write(root, "issues/7-8/design.md")
    _write(root, "issues/9/requirements.md")
    got = _check([root], {root: FakeHub("o/r", {7: "CLOSED", 8: "OPEN", 9: "OPEN"})})
    assert got["status"] == "ok" and got["items"] == []


def test_check_stops_with_github_when_a_state_cannot_be_read_and_keeps_the_readable_part(root: Path) -> None:
    _write(root, "issues/7/design.md")
    _write(root, "issues/8/design.md")
    got = _check([root], {root: FakeHub("o/r", {7: "CLOSED"})})
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "github")
    assert [r["path"] for r in _rows(got, "stale_docs")] == ["issues/7"]
    assert [r["path"] for r in _rows(got, "unreadable")] == ["issues/8"]


def test_check_stops_with_github_and_never_says_ok_when_the_whole_query_fails(root: Path) -> None:
    _write(root, "issues/7/design.md")
    got = _check([root], {root: FakeHub("o/r", {}, failing=True)})
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "github")
    assert [r["category"] for r in got["items"]] == ["unreadable"]


def test_check_reports_old_files_and_closed_documents_together(root: Path) -> None:
    _write(root, "issues/issue-5-design.md")
    _write(root, "issues/notes.md")
    _write(root, "issues/7/design.md")
    got = _check([root], {root: FakeHub("o/r", {7: "CLOSED"})})
    assert got["cause"]["kind"] == "check_failed"
    assert [r["path"] for r in _rows(got, "old_layout")] == ["issues/issue-5-design.md"]
    assert [r["path"] for r in _rows(got, "stale_docs")] == ["issues/7"]


def test_check_is_ok_without_issues_directory(root: Path) -> None:
    got = _check([root], {root: FakeHub("o/r", {})})
    assert got["status"] == "ok" and got["items"] == []


def test_check_reads_the_state_once_for_roots_of_the_same_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    a, b = _repo(tmp_path, "r"), _repo(tmp_path, "r2")
    _write(a, "issues/7/design.md")
    _write(b, "issues/7/design.md")
    _write(b, "issues/8/design.md")
    # 大文字と小文字だけが違うリポジトリ名は同じリポジトリとして 1 回だけ照会する
    hub_a, hub_b = FakeHub("O/R", {7: "CLOSED", 8: "OPEN"}), FakeHub("o/r", {7: "CLOSED", 8: "OPEN"})
    got = _check([a, b], {a: hub_a, b: hub_b})
    assert (hub_a.calls, hub_b.calls) == ([[7, 8]], [])
    assert [(r["root"], r["path"]) for r in _rows(got, "stale_docs")] == [(str(a), "issues/7"), (str(b), "issues/7")]


def test_check_reads_each_repository_with_its_own_states(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    a, b = _repo(tmp_path, "r"), _repo(tmp_path, "r2")
    _write(a, "issues/7/design.md")
    _write(b, "issues/7/design.md")
    hub_a, hub_b = FakeHub("o/r", {7: "CLOSED"}), FakeHub("o/r2", {7: "OPEN"})
    got = _check([a, b], {a: hub_a, b: hub_b})
    assert (hub_a.calls, hub_b.calls) == ([[7]], [[7]])
    assert [(r["root"], r["path"]) for r in _rows(got, "stale_docs")] == [(str(a), "issues/7")]


def test_check_reports_old_glossary_references_and_globs(root: Path) -> None:
    _write(root, "issues/issue-5-design.md")
    _write(
        root,
        ".ndf/glossary.json",
        json.dumps({"source": "g.json", "document": "g.md", "check": {"paths": ["issues/*-design.md", "issues/*/design.md"]}}),
    )
    terms = [{"context": "c", "term": "語", "meaning": "m", "pending_source": "issues/issue-5-design.md"}]
    _write(root, "g.json", json.dumps({"contexts": [{"id": "c", "name": "c"}], "terms": terms}))
    got = _check([root], {root: FakeHub("o/r", {})})
    refs = _rows(got, "old_reference")
    assert [(r["path"], r.get("term")) for r in refs] == [("issues/issue-5-design.md", "語"), ("issues/*-design.md", None)]


def test_check_stops_on_a_symlinked_issues_directory(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    (outside / "7").mkdir(parents=True)
    (outside / "7" / "design.md").write_text("x", encoding="utf-8")
    (root / "issues").symlink_to(outside)
    got = issues_cmd.check([root], lambda r: FakeHub("o/r", {7: "CLOSED"}))  # type: ignore[arg-type,return-value]
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")


def test_check_stops_on_a_symlinked_issue_directory(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "design.md").write_text("x", encoding="utf-8")
    (root / "issues").mkdir()
    (root / "issues" / "7").symlink_to(outside)
    got = issues_cmd.check([root], lambda r: FakeHub("o/r", {7: "CLOSED"}))  # type: ignore[arg-type,return-value]
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")


def test_scan_reads_index_head_and_digests(root: Path) -> None:
    _write(root, "issues/issue-5-design.md", "old\n")
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-qm", "doc", identity=True)
    _write(root, "issues/issue-6-design.md", "untracked\n")
    seen = {f.path: f for f in issues_cmd.scan(root, digests=True, head=_git(root, "rev-parse", "HEAD")).files}
    assert (seen["issues/issue-5-design.md"].in_head, seen["issues/issue-5-design.md"].in_index) == (True, True)
    assert (seen["issues/issue-6-design.md"].in_head, seen["issues/issue-6-design.md"].in_index) == (False, False)
    assert seen["issues/issue-6-design.md"].sha256 is not None
    plain = {f.path: f for f in issues_cmd.scan(root).files}
    assert plain["issues/issue-5-design.md"].sha256 is None and not plain["issues/issue-5-design.md"].in_head


def test_scan_lists_old_files_missing_from_the_worktree(root: Path) -> None:
    """現状固定（#6177 の scan）: worktree に無い旧い形のファイルは、HEAD のもの・ステージした追加の順に後ろへ並ぶ。
    ステージした追加は `head` を渡したときだけ拾う。"""
    _write(root, "issues/issue-5-design.md", "old\n")
    _write(root, "issues/issue-7-design.md", "kept\n")
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-qm", "doc", identity=True)
    (root / "issues/issue-5-design.md").unlink()
    _write(root, "issues/issue-6-design.md", "staged\n")
    git_sandbox.sh(root, "add", "issues/issue-6-design.md")
    (root / "issues/issue-6-design.md").unlink()
    got = issues_cmd.scan(root, head=_git(root, "rev-parse", "HEAD")).files
    assert [(f.path, f.in_head, f.in_index, f.in_worktree) for f in got] == [
        ("issues/issue-7-design.md", True, True, True),
        ("issues/issue-5-design.md", True, True, False),
        ("issues/issue-6-design.md", False, True, False),
    ]
    assert [f.path for f in issues_cmd.scan(root).files] == ["issues/issue-7-design.md"]


def test_records_issues_check_runs_through_the_command(root: Path, monkeypatch: pytest.MonkeyPatch, capsys, last_result) -> None:
    _write(root, "issues/7/design.md")
    monkeypatch.setattr(issues_cmd, "repo_hub", lambda r: FakeHub("o/r", {7: "CLOSED"}))
    code = cli.main(["records", "--cwd", str(root), "issues", "check"])
    got = last_result(capsys.readouterr().out)
    assert code != 0 and result.errors(got, code) == []
    assert [r["path"] for r in _rows(got, "stale_docs")] == ["issues/7"]


def _no_credentials(root: Path) -> FakeHub:
    raise GitHubError("GitHub の認証が無い")


def test_check_without_credentials_reports_unreadable_like_a_failed_query(root: Path) -> None:
    _write(root, "issues/7/design.md")
    got = issues_cmd.check([root], _no_credentials)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "github")
    assert [r["path"] for r in _rows(got, "unreadable")] == ["issues/7"]


def _no_remote(root: Path) -> FakeHub:
    raise GitError("リモートが無い")


def test_check_stops_when_the_remote_cannot_be_read(root: Path) -> None:
    # 現状固定（#7324）
    _write(root, "issues/7/design.md")
    got = issues_cmd.check([root], _no_remote)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert "作業場所のリモートを読めない: リモートが無い" in got["summary"]


def _must_not_be_called(root: Path) -> FakeHub:
    pytest.fail("Issue のディレクトリが無い作業場所で GitHub のクライアントを作った")


def test_check_without_issue_directories_does_not_ask_for_credentials(root: Path) -> None:
    _write(root, "issues/issue-5-design.md")
    got = issues_cmd.check([root], _must_not_be_called)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "check_failed")
    assert [r["category"] for r in got["items"]] == ["old_layout"]


@pytest.mark.parametrize("source", ["../outside/g.json", "link/g.json"])
def test_check_does_not_read_a_glossary_source_outside_the_worktree(root: Path, tmp_path: Path, source: str) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "g.json").write_text(json.dumps({"contexts": [], "terms": []}), encoding="utf-8")
    (root / "link").symlink_to(outside)
    _write(root, ".ndf/glossary.json", json.dumps({"source": source, "document": "g.md"}))
    got = issues_cmd.check([root], lambda r: FakeHub("o/r", {}))  # type: ignore[arg-type,return-value]
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")


def test_check_does_not_read_a_glossary_settings_link_outside_the_worktree(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"source": "g.json", "document": "g.md"}), encoding="utf-8")
    (root / ".ndf").mkdir()
    (root / ".ndf" / "glossary.json").symlink_to(outside)
    got = issues_cmd.check([root], lambda r: FakeHub("o/r", {}))  # type: ignore[arg-type,return-value]
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")


# ---- migrate（追跡しているファイルの移行）-------------------------------------------------------------------


def _git(root: Path, *args: str) -> str:
    return git_sandbox.sh(root, *args, strip=True, identity=True)


def _status(root: Path) -> list[str]:
    return git_sandbox.sh(root, "status", "--porcelain").splitlines()


def _worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]) -> tuple[Path, Path]:
    """メインディレクトリ（`files` を `HEAD` にコミット済み）と、そこから作った worktree。"""
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    main = _repo(tmp_path)
    _write(main, ".gitignore", ".ndf/\n")
    for rel, text in files.items():
        _write(main, rel, text)
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "docs")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "feat", str(wt))
    return main, wt


LEGACY = {
    "issues/issue-5-design.md": "design 5\n",
    "issues/issue-5-requirements.md": "req 5\n",
    "issues/issue-4061-4062-plan.md": "plan\n",
    "issues/README.md": "readme\n",
}


def _names(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in (root / "issues").rglob("*") if p.is_file())


def _left(got: dict[str, Any]) -> dict[str, str]:
    return {i["path"]: i["reason"] for i in got["items"] if i["category"] == "left"}
