"""`ndf records issues check`（`ndf.domains.records.issues_cmd`。#5300 の詳細設計の issues_cmd）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import git_sandbox
import pytest

from ndf import cli
from ndf.adapters.github import GitHubError
from ndf.adapters.github_pulls import Unread
from ndf.contracts import result
from ndf.domains.records import issues_cmd, issues_migrate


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


def test_check_reports_legacy_files_and_closed_documents_together(root: Path) -> None:
    _write(root, "issues/issue-5-design.md")
    _write(root, "issues/notes.md")
    _write(root, "issues/7/design.md")
    got = _check([root], {root: FakeHub("o/r", {7: "CLOSED"})})
    assert got["cause"]["kind"] == "check_failed"
    assert [r["path"] for r in _rows(got, "legacy_layout")] == ["issues/issue-5-design.md"]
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


def test_check_reports_legacy_glossary_references_and_globs(root: Path) -> None:
    _write(root, "issues/issue-5-design.md")
    _write(
        root,
        ".ndf/glossary.json",
        json.dumps({"source": "g.json", "document": "g.md", "check": {"paths": ["issues/*-design.md", "issues/*/design.md"]}}),
    )
    terms = [{"context": "c", "term": "語", "meaning": "m", "pending_source": "issues/issue-5-design.md"}]
    _write(root, "g.json", json.dumps({"contexts": [{"id": "c", "name": "c"}], "terms": terms}))
    got = _check([root], {root: FakeHub("o/r", {})})
    refs = _rows(got, "legacy_reference")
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


def _must_not_be_called(root: Path) -> FakeHub:
    pytest.fail("Issue のディレクトリが無い作業場所で GitHub のクライアントを作った")


def test_check_without_issue_directories_does_not_ask_for_credentials(root: Path) -> None:
    _write(root, "issues/issue-5-design.md")
    got = issues_cmd.check([root], _must_not_be_called)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "check_failed")
    assert [r["category"] for r in got["items"]] == ["legacy_layout"]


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


def _migrate(root: Path, *, dry_run: bool = False) -> dict[str, Any]:
    got = issues_migrate.migrate(root, dry_run=dry_run)
    assert result.errors(got, result.code_for(got)) == []
    return got


def _names(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in (root / "issues").rglob("*") if p.is_file())


def test_migrate_moves_tracked_files_with_a_rename_only_commit_and_a_clean_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    before = _git(wt, "rev-parse", "HEAD")
    got = _migrate(wt)
    assert got["status"] == "ok", got
    assert _names(wt) == ["issues/4061-4062/plan.md", "issues/5/design.md", "issues/5/requirements.md", "issues/README.md"]
    assert _git(wt, "status", "--porcelain") == ""
    assert _git(wt, "rev-list", "--count", f"{before}..HEAD") == "1"
    diff = _git(wt, "diff", "--name-status", "-M100%", before, "HEAD").splitlines()
    assert sorted(line.split("\t")[0] for line in diff) == ["R100", "R100", "R100"]
    assert sorted((i["path"], i["target"]) for i in got["items"] if i["category"] == "moved") == [
        ("issues/issue-4061-4062-plan.md", "issues/4061-4062/plan.md"),
        ("issues/issue-5-design.md", "issues/5/design.md"),
        ("issues/issue-5-requirements.md", "issues/5/requirements.md"),
    ]


def test_migrate_twice_changes_nothing_and_dry_run_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    dry = _migrate(wt, dry_run=True)
    assert len([i for i in dry["items"] if i["category"] == "moved"]) == 3
    assert _git(wt, "rev-list", "--count", "HEAD") == "2" and "issues/issue-5-design.md" in _names(wt)
    assert not (wt / ".ndf").exists()
    _migrate(wt)
    head = _git(wt, "rev-parse", "HEAD")
    again = _migrate(wt)
    assert (again["status"], again["items"]) == ("ok", [])
    assert _git(wt, "rev-parse", "HEAD") == head and _git(wt, "status", "--porcelain") == ""


def test_migrate_leaves_a_conflicting_target_and_an_undetermined_one_and_moves_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {**LEGACY, "issues/issue-4061-4062-requirements.md": "two numbers\n", "issues/issue-159-telemetry.md": "extra\n"}
    _, wt = _worktree(tmp_path, monkeypatch, files)
    _write(wt, "issues/5/design.md", "someone else's\n")  # 移し先に同じ名前のファイル（追跡していない）
    got = _migrate(wt)
    left = {i["path"]: i["reason"] for i in got["items"] if i["category"] == "left"}
    assert left == {"issues/issue-5-design.md": "conflict", "issues/issue-4061-4062-requirements.md": "undetermined"}
    assert (wt / "issues/5/design.md").read_text(encoding="utf-8") == "someone else's\n"
    assert (wt / "issues/issue-5-design.md").read_text(encoding="utf-8") == "design 5\n"
    assert (wt / "issues/159/telemetry.md").read_text(encoding="utf-8") == "extra\n"
    assert (wt / "issues/4061-4062/plan.md").is_file() and (wt / "issues/5/requirements.md").is_file()


def test_migrate_keeps_uncommitted_and_staged_work_out_of_the_commit_and_on_the_new_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    before = _git(wt, "rev-parse", "HEAD")
    (wt / "issues/issue-5-design.md").write_text("design 5\nunstaged edit\n", encoding="utf-8")
    (wt / "issues/issue-5-requirements.md").write_text("req 5\nstaged edit\n", encoding="utf-8")
    _git(wt, "add", "issues/issue-5-requirements.md")
    _write(wt, "unrelated.txt", "staged elsewhere\n")
    _git(wt, "add", "unrelated.txt")
    _migrate(wt)
    assert _git(wt, "show", "HEAD:issues/5/design.md") == "design 5"  # コミットはコミット済みのバージョン
    assert (wt / "issues/5/design.md").read_text(encoding="utf-8") == "design 5\nunstaged edit\n"
    assert _git(wt, "show", ":issues/5/requirements.md") == "req 5\nstaged edit"
    assert sorted(_status(wt)) == [" M issues/5/design.md", "A  unrelated.txt", "M  issues/5/requirements.md"]
    assert "unrelated.txt" not in _git(wt, "diff", "--name-only", before, "HEAD")


def test_migrate_keeps_a_staged_delete_staged_and_does_not_move_a_staged_add(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    _git(wt, "rm", "-q", "--cached", "issues/issue-5-design.md")  # ステージした削除（worktreeにファイルは残る）
    _write(wt, "issues/issue-9-design.md", "new\n")
    _git(wt, "add", "issues/issue-9-design.md")  # ステージした追加（HEAD に無い）
    got = _migrate(wt)
    assert "D  issues/5/design.md" in _status(wt)
    assert (wt / "issues/issue-5-design.md").is_file()  # worktreeのファイルは追跡していないファイルとして残る
    assert (wt / "issues/issue-9-design.md").is_file() and not (wt / "issues/9").exists()
    assert {i["path"]: i["reason"] for i in got["items"] if i["category"] == "left"} == {"issues/issue-9-design.md": "awaiting_approval"}


def test_migrate_moves_a_file_deleted_from_the_worktree_and_does_not_recreate_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    (wt / "issues/issue-5-design.md").unlink()
    _migrate(wt)
    assert not (wt / "issues/5/design.md").exists()
    assert _git(wt, "show", "HEAD:issues/5/design.md") == "design 5"
    assert _status(wt) == [" D issues/5/design.md"]


def test_migrate_does_not_move_tracked_files_in_the_main_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, _ = _worktree(tmp_path, monkeypatch, LEGACY)
    head = _git(main, "rev-parse", "HEAD")
    got = _migrate(main)
    assert got["items"] == [] and _git(main, "rev-parse", "HEAD") == head
    assert "issues/issue-5-design.md" in _names(main)


def test_migrate_commit_pairs_each_file_with_its_own_target_when_contents_are_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {"issues/issue-5-design.md": "same\n", "issues/issue-6-design.md": "same\n"}
    _, wt = _worktree(tmp_path, monkeypatch, files)
    before = _git(wt, "rev-parse", "HEAD")
    _migrate(wt)
    pairs = sorted(line.split("\t")[1:] for line in _git(wt, "diff", "--name-status", "-M100%", before, "HEAD").splitlines())
    assert pairs == [["issues/issue-5-design.md", "issues/5/design.md"], ["issues/issue-6-design.md", "issues/6/design.md"]]


def test_commit_moves_stops_without_leaving_a_commit_when_a_source_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    with pytest.raises(issues_migrate.MigrateError):
        issues_migrate.commit_moves(
            issues_migrate.Git(wt), _git(wt, "rev-parse", "HEAD"), [("issues/issue-404-design.md", "issues/404/design.md")]
        )
    assert _git(wt, "rev-list", "--count", "HEAD") == "2"


class _StopOnce:
    """呼ばれた最初の 1 回だけ `OSError` で止まる関数の代役。"""

    def __init__(self, real: Any) -> None:
        self.real, self.calls = real, 0

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.calls += 1
        if self.calls == 1:
            raise OSError("disk full")
        return self.real(*args, **kwargs)


@pytest.mark.parametrize("step", ["_swap_index", "_move_files"])
def test_migrate_resumes_after_stopping_midway_without_a_second_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    before = _git(wt, "rev-parse", "HEAD")
    stopper = _StopOnce(getattr(issues_migrate, step))
    monkeypatch.setattr(issues_migrate, step, stopper)
    first = _migrate(wt)
    assert (first["status"], first["cause"]["kind"]) == ("stopped", "interrupted")
    built = _git(wt, "rev-parse", "HEAD")
    assert built != before
    second = _migrate(wt)
    assert second["status"] == "ok" and len([i for i in second["items"] if i["category"] == "moved"]) == 3
    assert _git(wt, "rev-parse", "HEAD") == built and _git(wt, "rev-list", "--count", f"{before}..HEAD") == "1"
    assert _git(wt, "status", "--porcelain") == "" and not [n for n in _names(wt) if n.startswith("issues/issue-")]


def test_migrate_resumes_when_the_record_was_not_written_after_advancing_the_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    real = issues_migrate._mark_stage
    seen: list[str] = []

    def lose_the_first_record(root: Path, git: Any, record: Any, stage: str) -> Any:
        seen.append(stage)
        if len(seen) == 1:
            raise OSError("killed before the record was written")
        return real(root, git, record, stage)

    monkeypatch.setattr(issues_migrate, "_mark_stage", lose_the_first_record)
    assert _migrate(wt)["cause"]["kind"] == "interrupted"
    assert _git(wt, "rev-list", "--count", "HEAD") == "3"  # ブランチは進んだが、記録は built のまま
    assert _migrate(wt)["status"] == "ok"
    assert _git(wt, "status", "--porcelain") == "" and "issues/5/design.md" in _names(wt)


def test_migrate_stops_when_the_branch_is_neither_the_recorded_head_nor_the_built_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    monkeypatch.setattr(issues_migrate, "_swap_index", _StopOnce(issues_migrate._swap_index))
    _migrate(wt)
    _git(wt, "commit", "-q", "--allow-empty", "-m", "user moved the branch")
    moved = _git(wt, "rev-parse", "HEAD")
    got = _migrate(wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert _git(wt, "rev-parse", "HEAD") == moved


def test_migrate_stops_with_store_in_use_while_another_migrate_holds_the_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from filelock import FileLock

    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    folder = wt / ".ndf/tmp/issues-migrate"
    folder.mkdir(parents=True)
    with FileLock(str(folder / "migrate.lock")):
        got = _migrate(wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "store_in_use")
    assert "issues/issue-5-design.md" in _names(wt)


def test_publish_index_writes_nothing_when_the_index_changed_after_it_was_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    index = wt / _git(wt, "rev-parse", "--git-path", "index")
    before = index.read_bytes()
    _git(wt, "update-index", "--add", "--cacheinfo", f"100644,{_git(wt, 'hash-object', '-w', 'README.md', '--no-filters')},extra.md")
    changed = index.read_bytes()
    with pytest.raises(issues_migrate.MigrateError) as exc:
        issues_migrate._publish_index(index, before, b"new index")
    assert exc.value.kind == "store_in_use" and index.read_bytes() == changed
    assert not index.with_name("index.lock").exists()


def test_migrate_does_not_overwrite_a_stale_index_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    index = wt / _git(wt, "rev-parse", "--git-path", "index")
    index.with_name("index.lock").write_text("other git", encoding="utf-8")
    got = _migrate(wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "store_in_use")
    assert index.with_name("index.lock").read_text(encoding="utf-8") == "other git"


def test_rename_noreplace_moves_and_never_overwrites(tmp_path: Path) -> None:
    from ndf.contracts import worker_paths

    (tmp_path / "a").write_text("A", encoding="utf-8")
    (tmp_path / "b").write_text("B", encoding="utf-8")
    with worker_paths.open_resolved(tmp_path) as wd:
        with pytest.raises(FileExistsError):
            issues_migrate.rename_noreplace(wd, "a", wd, "b")
        issues_migrate.rename_noreplace(wd, "a", wd, "c")
    assert (tmp_path / "a").exists() is False and (tmp_path / "b").read_text(encoding="utf-8") == "B"
    assert (tmp_path / "c").read_text(encoding="utf-8") == "A"


@pytest.mark.parametrize("code", ["ENOSYS", "EINVAL"])
def test_rename_noreplace_does_not_fall_back_to_link_and_unlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str) -> None:
    import errno

    from ndf.contracts import worker_paths

    (tmp_path / "a").write_text("A", encoding="utf-8")
    monkeypatch.setattr(issues_migrate, "_renameat2", lambda *a: getattr(errno, code))
    with worker_paths.open_resolved(tmp_path) as wd, pytest.raises(issues_migrate.NoReplaceUnsupported):
        issues_migrate.rename_noreplace(wd, "a", wd, "c")
    assert (tmp_path / "a").read_text(encoding="utf-8") == "A" and not (tmp_path / "c").exists()


def test_rename_noreplace_leaves_the_source_when_the_filesystems_differ(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import errno

    from ndf.contracts import worker_paths

    (tmp_path / "a").write_text("A", encoding="utf-8")
    monkeypatch.setattr(issues_migrate, "_renameat2", lambda *a: errno.EXDEV)
    with worker_paths.open_resolved(tmp_path) as wd, pytest.raises(OSError) as exc:
        issues_migrate.rename_noreplace(wd, "a", wd, "c")
    assert exc.value.errno == errno.EXDEV and not isinstance(exc.value, issues_migrate.NoReplaceUnsupported)
    assert (tmp_path / "a").exists()


def _renameat2_fails_from(monkeypatch: pytest.MonkeyPatch, call: int, *, forever: bool = False) -> list[int]:
    """`call` 回目の名前の変更で `EINVAL` を返し、その後は本物へ戻す（`forever` なら以後もずっと `EINVAL`）。呼ばれた回数を返す。"""
    import errno

    real, calls = issues_migrate._renameat2, [0]

    def fake(*args: Any) -> int:
        calls[0] += 1
        return errno.EINVAL if calls[0] == call or (forever and calls[0] > call) else real(*args)

    monkeypatch.setattr(issues_migrate, "_renameat2", fake)
    return calls


def test_migrate_without_noreplace_changes_nothing_and_is_not_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import errno

    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    before, status = _git(wt, "rev-parse", "HEAD"), _git(wt, "status", "--porcelain")
    monkeypatch.setattr(issues_migrate, "_renameat2", lambda *a: errno.EINVAL)
    got = _migrate(wt)
    assert {i["reason"] for i in got["items"] if i["category"] == "left"} == {"noreplace_unsupported"}
    assert (_git(wt, "rev-parse", "HEAD"), _git(wt, "status", "--porcelain")) == (before, status)
    assert "issues/issue-5-design.md" in _names(wt) and not [n for n in _names(wt) if "probe" in n]
    again = _migrate(wt)  # 同じ環境でもう一度実行しても、同じ移行を続けない
    assert {i["reason"] for i in again["items"] if i["category"] == "left"} == {"noreplace_unsupported"}
    assert _git(wt, "rev-parse", "HEAD") == before


@pytest.mark.parametrize("fail_at", [4, 5])
def test_migrate_rolls_back_the_branch_the_index_and_the_moved_files_when_noreplace_stops_working(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_at: int
) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    before, status = _git(wt, "rev-parse", "HEAD"), _git(wt, "status", "--porcelain")
    # 1 回目は使えるかの確かめ、2・3 回目は 2 つの Issue のディレクトリを本来の名前へ移す。4 回目が移す 1 つ目
    _renameat2_fails_from(monkeypatch, fail_at)
    got = _migrate(wt)
    assert got["status"] == "ok" and {i["reason"] for i in got["items"] if i["category"] == "left"} == {"noreplace_unsupported"}
    assert _git(wt, "rev-parse", "HEAD") == before and _git(wt, "status", "--porcelain") == status
    assert sorted(_names(wt)) == sorted(LEGACY) and not (wt / "issues/5").exists()
    record = json.loads((wt / ".ndf/tmp/issues-migrate/record.json").read_text(encoding="utf-8"))
    assert record["stage"] == "done" and sorted(record["unmovable"]) == sorted(p for p in LEGACY if "README" not in p)


def test_migrate_resumes_a_rollback_that_stopped_midway(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    before = _git(wt, "rev-parse", "HEAD")
    _renameat2_fails_from(monkeypatch, 5)
    # _swap_index の 1 回目は移行のインデックスの付け替え。それは止めずに、戻すときの 2 回目を止める
    first_swap = issues_migrate._swap_index
    calls = [0]

    def stop_on_the_rollback(git: Any, pairs: Any) -> Any:
        calls[0] += 1
        if calls[0] == 2:
            raise OSError("stopped while rolling back")
        return first_swap(git, pairs)

    monkeypatch.setattr(issues_migrate, "_swap_index", stop_on_the_rollback)
    stopped = _migrate(wt)
    assert (stopped["status"], stopped["cause"]["kind"]) == ("stopped", "interrupted")
    assert json.loads((wt / ".ndf/tmp/issues-migrate/record.json").read_text(encoding="utf-8"))["stage"] == "rolling_back"
    done = _migrate(wt)
    assert done["status"] == "ok" and _git(wt, "rev-parse", "HEAD") == before
    assert sorted(_names(wt)) == sorted(LEGACY) and _git(wt, "status", "--porcelain") == ""


def test_migrate_stops_when_the_rollback_finds_both_the_old_and_new_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    _renameat2_fails_from(monkeypatch, 5)
    real = issues_migrate._finish_rollback

    def clobber_first(root: Path, git: Any, record: Any) -> Any:
        _write(root, "issues/issue-4061-4062-plan.md", "recreated meanwhile\n")  # 移した 1 つ目の戻し先に別のファイルが現れた
        return real(root, git, record)

    monkeypatch.setattr(issues_migrate, "_finish_rollback", clobber_first)
    got = _migrate(wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert json.loads((wt / ".ndf/tmp/issues-migrate/record.json").read_text(encoding="utf-8"))["stage"] == "rolling_back"
    assert (wt / "issues/issue-4061-4062-plan.md").read_text(encoding="utf-8") == "recreated meanwhile\n"
    assert (wt / "issues/4061-4062/plan.md").read_text(encoding="utf-8") == "plan\n"


def _left(got: dict[str, Any]) -> dict[str, str]:
    return {i["path"]: i["reason"] for i in got["items"] if i["category"] == "left"}


def _record_stage(root: Path) -> str:
    return json.loads((root / ".ndf/tmp/issues-migrate/record.json").read_text(encoding="utf-8"))["stage"]


def test_migrate_rolls_back_when_the_target_is_on_another_filesystem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import errno

    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    before, status = _git(wt, "rev-parse", "HEAD"), _git(wt, "status", "--porcelain")
    real, calls = issues_migrate._renameat2, [0]

    def cross_device_on_the_second_move(*args: Any) -> int:
        calls[0] += 1
        return errno.EXDEV if calls[0] == 5 else real(*args)

    monkeypatch.setattr(issues_migrate, "_renameat2", cross_device_on_the_second_move)
    got = _migrate(wt)
    assert got["status"] == "ok" and set(_left(got).values()) == {"noreplace_unsupported"}
    assert _git(wt, "rev-parse", "HEAD") == before and _git(wt, "status", "--porcelain") == status
    assert sorted(_names(wt)) == sorted(LEGACY)


def test_migrate_rollback_keeps_a_users_file_on_the_new_path_and_a_directory_made_before_the_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    (wt / "issues/5").mkdir()  # 利用者が移行の前に用意した空の Issue のディレクトリ
    _renameat2_fails_from(monkeypatch, 4)  # 作るのは issues/4061-4062 だけ。移した 1 つ目は issues/4061-4062/plan.md
    real = issues_migrate._finish_rollback

    def replace_the_moved_file(root: Path, git: Any, record: Any) -> Any:
        # 移したファイルと別の、利用者のファイル。消してから同じ名前で作ると、解放した i ノードの番号が再び付くことがある
        # ので、移したファイルがある間に別の名前で書いてから置き換える（エディタの保存と同じ形）
        _write(root, "issues/4061-4062/plan.md.new", "user's own plan\n")
        os.replace(root / "issues/4061-4062/plan.md.new", root / "issues/4061-4062/plan.md")
        return real(root, git, record)

    monkeypatch.setattr(issues_migrate, "_finish_rollback", replace_the_moved_file)
    got = _migrate(wt)
    assert got["status"] == "ok" and _record_stage(wt) == "done"
    assert (wt / "issues/4061-4062/plan.md").read_text(encoding="utf-8") == "user's own plan\n"
    assert not (wt / "issues/issue-4061-4062-plan.md").exists()
    assert (wt / "issues/5").is_dir()


def test_migrate_stops_before_moving_the_branch_while_a_merge_conflict_is_unresolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    _git(wt, "checkout", "-q", "-b", "other")
    _write(wt, "issues/issue-5-design.md", "theirs\n")
    _git(wt, "commit", "-qam", "theirs")
    _git(wt, "checkout", "-q", "feat")
    _write(wt, "issues/issue-5-design.md", "ours\n")
    _git(wt, "commit", "-qam", "ours")
    before = _git(wt, "rev-parse", "HEAD")
    subprocess.run(["git", *git_sandbox.IDENTITY, "merge", "-q", "other"], cwd=wt, capture_output=True, check=False)
    got = _migrate(wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert _git(wt, "rev-parse", "HEAD") == before and (wt / "issues/issue-5-design.md").is_file()


def test_migrate_stops_after_switching_to_another_branch_at_the_same_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    monkeypatch.setattr(issues_migrate, "_swap_index", _StopOnce(issues_migrate._swap_index))
    _migrate(wt)
    built = _git(wt, "rev-parse", "HEAD")
    _git(wt, "checkout", "-q", "-b", "other")
    got = _migrate(wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert _git(wt, "rev-parse", "other") == built and _git(wt, "rev-parse", "feat") == built


def test_migrate_leaves_a_target_staged_and_removed_from_the_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    _write(wt, "issues/5/design.md", "user's\n")
    _git(wt, "add", "issues/5/design.md")
    (wt / "issues/5/design.md").unlink()
    got = _migrate(wt)
    assert _left(got) == {"issues/issue-5-design.md": "conflict"}
    assert _git(wt, "show", ":issues/5/design.md") == "user's"
    assert _git(wt, "ls-tree", "-r", "--name-only", "HEAD", "--", "issues/issue-5-design.md") == "issues/issue-5-design.md"
    assert (wt / "issues/issue-5-design.md").read_text(encoding="utf-8") == "design 5\n"


def test_migrate_leaves_a_tracked_symlink_and_keeps_it_out_of_head_and_the_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    (wt / "issues/issue-7-design.md").symlink_to("issue-5-design.md")
    _git(wt, "add", "issues/issue-7-design.md")
    _git(wt, "commit", "-qm", "link")
    got = _migrate(wt)
    assert _left(got) == {"issues/issue-7-design.md": "symlink"}
    assert _git(wt, "ls-files", "--", "issues/issue-7-design.md", "issues/7") == "issues/issue-7-design.md"
    assert _git(wt, "ls-tree", "-r", "--name-only", "HEAD", "--", "issues/7") == ""
    assert (wt / "issues/issue-7-design.md").is_symlink() and _git(wt, "status", "--porcelain") == ""


def test_migrate_does_not_move_a_file_the_user_untracked_while_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    monkeypatch.setattr(issues_migrate, "_swap_index", _StopOnce(issues_migrate._swap_index))
    _migrate(wt)  # ブランチを進めた後、インデックスを付け替える前に止まる
    _git(wt, "rm", "-q", "--cached", "issues/issue-5-design.md")
    got = _migrate(wt)
    assert _left(got) == {"issues/issue-5-design.md": "awaiting_approval"}
    assert (wt / "issues/issue-5-design.md").read_text(encoding="utf-8") == "design 5\n" and not (wt / "issues/5/design.md").exists()


def test_migrate_untracks_the_new_path_when_a_users_file_takes_it_while_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    monkeypatch.setattr(issues_migrate, "_move_files", _StopOnce(issues_migrate._move_files))
    _migrate(wt)  # インデックスを付け替えた後、worktreeで移す前に止まる
    _write(wt, "issues/5/design.md", "user's\n")
    got = _migrate(wt)
    assert _left(got) == {"issues/issue-5-design.md": "conflict"}
    assert _git(wt, "ls-files", "--", "issues/5/design.md", "issues/issue-5-design.md") == "issues/issue-5-design.md"
    assert (wt / "issues/5/design.md").read_text(encoding="utf-8") == "user's\n"
    assert (wt / "issues/issue-5-design.md").read_text(encoding="utf-8") == "design 5\n"
    again = _migrate(wt)  # 残した組を外して書いた記録を、次の実行が読める
    assert again["status"] == "ok" and _left(again) == {"issues/issue-5-design.md": "conflict"}


def test_migrate_finishes_the_index_when_the_user_removed_the_whole_issues_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    shutil.rmtree(wt / "issues")
    got = _migrate(wt)
    assert got["status"] == "ok" and _record_stage(wt) == "done"
    assert _git(wt, "show", "HEAD:issues/5/design.md") == "design 5" and not (wt / "issues").exists()


def test_migrate_stops_before_moving_the_branch_when_an_issue_directory_is_writable_by_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    before = _git(wt, "rev-parse", "HEAD")
    (wt / "issues/5").mkdir()
    (wt / "issues/5").chmod(0o777)  # ほかの利用者が名前を作る・差し替えることができる
    got = _migrate(wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert _git(wt, "rev-parse", "HEAD") == before and "issues/issue-5-design.md" in _names(wt)


def test_migrate_does_not_move_a_branch_switched_to_while_scanning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    before = _git(wt, "rev-parse", "HEAD")
    real = issues_migrate.scan

    def switch_after_scanning(*args: Any, **kwargs: Any) -> Any:
        found = real(*args, **kwargs)
        _git(wt, "checkout", "-q", "-b", "other")  # 同じコミットを指す別のブランチへ切り替える
        return found

    monkeypatch.setattr(issues_migrate, "scan", switch_after_scanning)
    got = _migrate(wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert _git(wt, "rev-parse", "feat") == before and _git(wt, "rev-parse", "other") == before
    assert _git(wt, "status", "--porcelain") == "" and "issues/issue-5-design.md" in _names(wt)


def test_migrate_leaves_an_old_path_the_user_replaced_with_a_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    (wt / "issues/issue-5-design.md").unlink()
    _write(wt, "issues/issue-5-design.md/notes.md", "user's work\n")
    got = _migrate(wt)
    assert _left(got) == {"issues/issue-5-design.md": "conflict"}
    assert _git(wt, "ls-tree", "-r", "--name-only", "HEAD", "--", "issues/issue-5-design.md") == "issues/issue-5-design.md"
    assert (wt / "issues/issue-5-design.md/notes.md").read_text(encoding="utf-8") == "user's work\n"
    assert "issues/5/requirements.md" in _names(wt)


def test_migrate_makes_issue_directories_others_cannot_write_under_a_group_writable_umask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ndf.contracts import worker_paths_open

    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)  # 新しい worktree（記録の保存先の .ndf/ もまだ無い）
    monkeypatch.setattr(worker_paths_open, "_private_group", lambda gid: False)  # 共有のグループの環境
    old = os.umask(0o002)
    try:
        got = _migrate(wt)
    finally:
        os.umask(old)
    assert got["status"] == "ok" and _record_stage(wt) == "done"
    assert (wt / "issues/5").stat().st_mode & 0o022 == 0 and "issues/5/design.md" in _names(wt)
    assert all((wt / d).stat().st_mode & 0o022 == 0 for d in (".ndf", ".ndf/tmp", ".ndf/tmp/issues-migrate"))


def test_migrate_rollback_keeps_an_issue_directory_the_user_made_after_the_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    _renameat2_fails_from(monkeypatch, 5)  # 移した 1 つ目（issues/4061-4062/plan.md）の後に戻し始める
    real = issues_migrate._make_issue_dirs

    def user_makes_it_first(root: Path, issues: Any, record: Any) -> Any:
        (wt / "issues/5").mkdir()  # 名前が空いていたのを見た後、作る前に利用者が作った
        return real(root, issues, record)

    monkeypatch.setattr(issues_migrate, "_make_issue_dirs", user_makes_it_first)
    got = _migrate(wt)
    assert got["status"] == "ok" and _record_stage(wt) == "done"
    assert (wt / "issues/5").is_dir() and not (wt / "issues/4061-4062").exists()
    assert sorted(_names(wt)) == sorted(LEGACY) and not _staging_left(wt)


def test_migrate_rollback_removes_published_directories_when_renames_keep_failing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    before, status = _git(wt, "rev-parse", "HEAD"), _git(wt, "status", "--porcelain")
    # 1 回目は確かめ、2 回目で issues/4061-4062 を本来の名前へ移す。3 回目（issues/5）から先はずっと使えない
    _renameat2_fails_from(monkeypatch, 3, forever=True)
    got = _migrate(wt)
    assert got["status"] == "ok" and _record_stage(wt) == "done"
    assert not (wt / "issues/4061-4062").exists() and not (wt / "issues/5").exists() and not _staging_left(wt)
    assert _git(wt, "rev-parse", "HEAD") == before and _git(wt, "status", "--porcelain") == status


def test_migrate_rollback_after_stopping_keeps_a_directory_the_user_made_meanwhile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    real = issues_migrate.rename_noreplace

    def killed_before_renaming(src: Any, name: str, dst: Any, new: str) -> None:
        if name.startswith(".ndf-migrate-dir-"):
            raise OSError("killed")
        real(src, name, dst, new)

    monkeypatch.setattr(issues_migrate, "rename_noreplace", killed_before_renaming)
    assert _migrate(wt)["cause"]["kind"] == "interrupted"
    monkeypatch.setattr(issues_migrate, "rename_noreplace", real)
    (wt / "issues/5").mkdir()  # 止まっている間に利用者が作った（記録の created には一時のディレクトリの i ノードが残っている）
    _renameat2_fails_from(monkeypatch, 2)  # 続き: issues/4061-4062 だけを作り直し、移す 1 つ目で戻し始める
    got = _migrate(wt)
    assert got["status"] == "ok" and _record_stage(wt) == "done"
    assert (wt / "issues/5").is_dir() and not (wt / "issues/4061-4062").exists() and not _staging_left(wt)


def _staging_left(root: Path) -> list[str]:
    return [p.name for p in (root / "issues").iterdir() if p.name.startswith(".ndf-migrate-dir-")]


def test_migrate_removes_the_directories_it_made_even_after_stopping_before_renaming_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    real = issues_migrate.rename_noreplace

    def killed_before_renaming(src: Any, name: str, dst: Any, new: str) -> None:
        if name.startswith(".ndf-migrate-dir-"):
            raise OSError("killed")  # 一時の名前で作って記録した後、本来の名前へ移す前に止まる
        real(src, name, dst, new)

    monkeypatch.setattr(issues_migrate, "rename_noreplace", killed_before_renaming)
    assert _migrate(wt)["cause"]["kind"] == "interrupted" and _staging_left(wt)
    monkeypatch.setattr(issues_migrate, "rename_noreplace", real)
    _renameat2_fails_from(monkeypatch, 3)  # もう一度実行する: 2 つのディレクトリを作り直し、移す 1 つ目で戻し始める
    got = _migrate(wt)
    assert got["status"] == "ok" and _record_stage(wt) == "done"
    assert not (wt / "issues/4061-4062").exists() and not (wt / "issues/5").exists() and not _staging_left(wt)
    assert sorted(_names(wt)) == sorted(LEGACY)


def test_migrate_keeps_one_issue_directory_open_at_a_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import contextlib

    from ndf.contracts import worker_paths

    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    real, opened, most = worker_paths.open_subdir, [0], [0]

    @contextlib.contextmanager
    def counted(wd: Any, name: str, **kwargs: Any) -> Any:
        issue = name[0].isdigit()
        with real(wd, name, **kwargs) as sub:
            opened[0] += issue
            most[0] = max(most[0], opened[0])
            try:
                yield sub
            finally:
                opened[0] -= issue

    monkeypatch.setattr(worker_paths, "open_subdir", counted)
    assert _migrate(wt)["status"] == "ok" and _names(wt)[:2] == ["issues/4061-4062/plan.md", "issues/5/design.md"]
    assert most[0] == 1


def _stop_the_rollback_midway(wt: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """5 回目の名前の変更（移す 2 つ目）で戻し始め、インデックスを戻す前に止める（ファイルは旧いパスへ戻り、インデックスとブランチは新しいまま）。"""
    _renameat2_fails_from(monkeypatch, 5)
    real, calls = issues_migrate._swap_index, [0]

    def stop_on_the_rollback(git: Any, pairs: Any) -> Any:
        calls[0] += 1
        if calls[0] == 2:
            raise OSError("stopped while rolling back")
        return real(git, pairs)

    monkeypatch.setattr(issues_migrate, "_swap_index", stop_on_the_rollback)
    assert _migrate(wt)["cause"]["kind"] == "interrupted" and _record_stage(wt) == "rolling_back"


def test_migrate_does_not_finish_a_rollback_while_both_index_entries_exist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    _stop_the_rollback_midway(wt, monkeypatch)
    built = _git(wt, "rev-parse", "HEAD")
    _git(wt, "add", "issues/issue-5-design.md")  # 戻した旧いパスの中身をステージする（新しいパスのエントリも残る）
    got = _migrate(wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert _record_stage(wt) == "rolling_back" and _git(wt, "rev-parse", "HEAD") == built


def test_migrate_dry_run_while_rolling_back_shows_the_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    _stop_the_rollback_midway(wt, monkeypatch)
    got = _migrate(wt, dry_run=True)
    assert [i for i in got["items"] if i["category"] == "moved"] == []
    assert set(_left(got).values()) == {"noreplace_unsupported"} and len(_left(got)) == 3


def test_migrate_does_not_use_a_record_behind_a_symlink_or_from_another_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    before = _git(wt, "rev-parse", "HEAD")
    record = {"head": before, "commit": before, "stage": "built", "moves": [], "unmovable": {}, "root": str(tmp_path / "elsewhere")}
    record |= {"ref": "refs/heads/feat", "inodes": {}, "created": {}, "indexed": [], "staging": {}}
    _write(wt, ".ndf/tmp/issues-migrate/record.json", json.dumps(record))
    (wt / ".ndf/tmp/issues-migrate/record.json").chmod(0o600)
    got = _migrate(wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition") and "別の作業場所" in got["cause"]["detail"]
    outside = tmp_path / "outside"
    (wt / ".ndf/tmp").rename(outside)
    (wt / ".ndf/tmp").symlink_to(outside)
    got = _migrate(wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert _git(wt, "rev-parse", "HEAD") == before and "issues/issue-5-design.md" in _names(wt)


def test_migrate_stops_on_a_symlinked_issues_directory_and_moves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    before = _git(wt, "rev-parse", "HEAD")
    outside = tmp_path / "outside"
    outside.mkdir()
    (wt / "issues").rename(tmp_path / "moved-issues")
    (wt / "issues").symlink_to(outside)
    got = _migrate(wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert _git(wt, "rev-parse", "HEAD") == before and list(outside.iterdir()) == []


def test_migrate_stops_on_a_symlinked_issue_directory_and_moves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    before = _git(wt, "rev-parse", "HEAD")
    outside = tmp_path / "outside"
    outside.mkdir()
    (wt / "issues/5").symlink_to(outside)
    got = _migrate(wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert _git(wt, "rev-parse", "HEAD") == before and list(outside.iterdir()) == []
    assert "issues/issue-5-design.md" in _names(wt)


def test_records_issues_migrate_runs_through_the_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, last_result) -> None:
    _, wt = _worktree(tmp_path, monkeypatch, LEGACY)
    code = cli.main(["records", "--cwd", str(wt), "issues", "migrate", "--dry-run"])
    got = last_result(capsys.readouterr().out)
    assert code == 0 and result.errors(got, code) == []
    assert len([i for i in got["items"] if i["category"] == "moved"]) == 3 and "issues/issue-5-design.md" in _names(wt)
    code = cli.main(["records", "--cwd", str(wt), "issues", "migrate"])
    got = last_result(capsys.readouterr().out)
    assert code == 0 and result.errors(got, code) == [] and "issues/5/design.md" in _names(wt)
