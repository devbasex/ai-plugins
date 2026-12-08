"""追跡していない文書とステージした追加の移行・参照の書き換えだけの直し・設定の書き換えの決め方（#5300 の Task 9）。

設計書のテスト設計の「`migrate` が動かす範囲」「移行が書き換える設定と書き先」の行と、詳細設計の `migrate` の追跡していない
ファイル・ステージした追加・追跡している設定の個別の承認の確かめを縛る。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from pathlib import Path
from typing import Any

import git_sandbox
import pytest

from ndf.contracts import result
from ndf.domains.records import issues_cmd, issues_decide, issues_migrate, issues_migrate_park, issues_untracked

_SETTINGS = ".ndf/glossary.json"
_OLD_GLOBS = ["issues/*-requirements.md", "issues/*-design.md"]
_NEW_GLOBS = ["issues/*/requirements.md", "issues/*/design.md"]


def _write(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


def _git(root: Path, *args: str) -> str:
    return git_sandbox.sh(root, *args, strip=True, identity=True)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _glossary(terms: dict[str, str]) -> str:
    rows = [{"context": "c", "term": t, "meaning": "m", "source": "", "pending_source": p} for t, p in terms.items()]
    return json.dumps({"version": 1, "contexts": [{"id": "c", "name": "c"}], "terms": rows}, ensure_ascii=False, indent=2) + "\n"


def _settings(paths: list[str]) -> str:
    return json.dumps({"source": "g.json", "document": "g.md", "check": {"paths": paths, "term_sections": ["用語"]}}, indent=2) + "\n"


def _repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, terms: dict[str, str], settings: bool = True) -> tuple[Path, Path]:
    """旧い形の設計書・要求仕様書と用語集（と追跡している設定）をコミットしたメインディレクトリと、その worktree。"""
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    main = tmp_path / "r"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _write(main, "README.md", "x\n")
    _write(main, ".gitignore", ".ndf/\n")
    _write(main, "issues/issue-5-design.md", "[要求](issue-5-requirements.md)\n")
    _write(main, "issues/issue-5-requirements.md", "req\n")
    _write(main, "g.json", _glossary(terms))
    _git(main, "add", "-A")
    if settings:
        _write(main, _SETTINGS, _settings(_OLD_GLOBS))
        _git(main, "add", "-f", _SETTINGS)
    _git(main, "commit", "-qm", "docs")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "feat", str(wt))
    return main, wt


def _migrate(root: Path, **kw: Any) -> dict[str, Any]:
    got = issues_migrate.migrate(root, **kw)
    assert result.errors(got, result.code_for(got)) == [], got
    assert got["status"] == "ok", got
    return got


def _left(got: dict[str, Any]) -> dict[str, str]:
    return {i["path"]: i["reason"] for i in got["items"] if i["category"] == "left"}


def _refs_left(got: dict[str, Any]) -> dict[str, str]:
    """設定の行を除いた残した行（設定の行は別のテストが縛る）。"""
    return {k: v for k, v in _left(got).items() if k != _SETTINGS}


def _moved(got: dict[str, Any]) -> set[str]:
    return {i["path"] for i in got["items"] if i["category"] == "moved"}


def _rows_approved(rows: list[dict[str, Any]]) -> issues_migrate.Approvals:
    """一覧 `rows` に今の承認があり、拒否も移し終えた記録も無いときの承認（行には一覧の識別子と行の番号を足す）。"""
    listed = [{**r, "list_id": "l1", "list_sha256": "s1", "row": i} for i, r in enumerate(rows)]

    @contextlib.contextmanager
    def hold(root: Path, refs: Any) -> Any:
        yield frozenset(refs)

    return issues_migrate.Approvals(rows=lambda root: [listed], hold=hold)


_SETTINGS_REF = ("s1", "sha-of-list", 0)


def _settings_approved(sha: str, *, revoked: bool = False) -> issues_migrate.Approvals:
    """設定の一覧の行 `_SETTINGS_REF` に、書き換える前の SHA-256 が `sha` の今の承認があるときの承認。`revoked` なら書く直前の
    確かめ直しで承認が取り消されている。"""

    @contextlib.contextmanager
    def hold(root: Path, refs: Any) -> Any:
        yield frozenset() if revoked else frozenset(refs)

    return issues_migrate.Approvals(settings=lambda root, s: _SETTINGS_REF if s == sha else None, hold=hold)


def _index(root: Path, rel: str) -> str:
    return git_sandbox.sh(root, "show", f":{rel}")


def test_untracked_document_moves_with_its_links_and_glossary_reference_after_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={"計画の語": "issues/issue-5-plan.md"})
    _migrate(wt)  # 追跡している文書を先に移す（追跡していない文書は承認待ちで残る）
    plan = "[設計](issue-5-design.md) [無い](nothing.md)\n"
    _write(wt, "issues/issue-5-plan.md", plan)
    rows = issues_untracked.untracked_rows(wt)
    after = "[設計](design.md) [無い](nothing.md)\n"
    assert rows == [
        {
            "path": "issues/issue-5-plan.md",
            "target": "issues/5/plan.md",
            "before": _sha(plan),
            "after": _sha(after),
            "index_before": None,
            "index_after": None,
            "changes": [{"line": 1, "before": "issue-5-design.md", "after": "design.md"}],  # 承認する人に見せる変わるリンク先
            "index_changes": None,
        }
    ]
    assert _left(_migrate(wt))["issues/issue-5-plan.md"] == "awaiting_approval"  # 承認の前は動かさない
    got = _migrate(wt, approvals=_rows_approved(rows))
    assert _moved(got) == {"issues/issue-5-plan.md"}
    assert (wt / "issues/5/plan.md").read_text(encoding="utf-8") == after
    assert not (wt / "issues/issue-5-plan.md").exists()
    terms = {t["term"]: t["pending_source"] for t in json.loads(_git(wt, "show", "HEAD:g.json"))["terms"]}
    assert terms == {"計画の語": "issues/5/plan.md"}
    assert "issues/5/plan.md" not in _git(wt, "ls-files")  # 追跡していない文書はコミットに載らない


def test_untracked_document_edited_after_approval_is_left_as_rewrite_changed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={})
    _write(wt, "issues/issue-6-design.md", "draft\n")
    rows = issues_untracked.untracked_rows(wt)
    _write(wt, "issues/issue-6-design.md", "edited\n")
    got = _migrate(wt, approvals=_rows_approved(rows))
    assert _left(got)["issues/issue-6-design.md"] == "rewrite_changed"
    assert (wt / "issues/issue-6-design.md").read_text(encoding="utf-8") == "edited\n" and not (wt / "issues/6").exists()


def test_partially_staged_document_moves_both_versions_with_their_own_links(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={})
    _migrate(wt)
    _write(wt, "issues/issue-6-design.md", "[r](issue-5-design.md) v1\n")
    _git(wt, "add", "issues/issue-6-design.md")
    _write(wt, "issues/issue-6-design.md", "[r](issue-5-design.md) v2\n")
    rows = issues_untracked.untracked_rows(wt)
    assert rows[0]["index_after"] == _sha("[r](../5/design.md) v1\n") and rows[0]["after"] == _sha("[r](../5/design.md) v2\n")
    got = _migrate(wt, approvals=_rows_approved(rows))
    assert _moved(got) == {"issues/issue-6-design.md"}
    assert _index(wt, "issues/6/design.md") == "[r](../5/design.md) v1\n"
    assert (wt / "issues/6/design.md").read_text(encoding="utf-8") == "[r](../5/design.md) v2\n"
    assert "issues/issue-6-design.md" not in _git(wt, "ls-files") and not (wt / "issues/issue-6-design.md").exists()


def test_changing_only_the_worktree_version_after_approval_keeps_both_versions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={})
    _write(wt, "issues/issue-6-design.md", "v1\n")
    _git(wt, "add", "issues/issue-6-design.md")
    rows = issues_untracked.untracked_rows(wt)
    _write(wt, "issues/issue-6-design.md", "v2\n")
    got = _migrate(wt, approvals=_rows_approved(rows))
    assert _left(got)["issues/issue-6-design.md"] == "rewrite_changed"
    assert _index(wt, "issues/issue-6-design.md") == "v1\n" and (wt / "issues/issue-6-design.md").read_text(encoding="utf-8") == "v2\n"


def test_staged_document_removed_from_the_worktree_moves_only_in_the_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={})
    _write(wt, "issues/issue-6-design.md", "v1\n")
    _git(wt, "add", "issues/issue-6-design.md")
    (wt / "issues/issue-6-design.md").unlink()
    rows = issues_untracked.untracked_rows(wt)
    assert (rows[0]["before"], rows[0]["after"], rows[0]["index_before"]) == (None, None, _sha("v1\n"))
    got = _migrate(wt, approvals=_rows_approved(rows))
    assert "issues/issue-6-design.md" in _moved(got)
    assert _index(wt, "issues/6/design.md") == "v1\n"
    assert not (wt / "issues/6/design.md").exists() and not (wt / "issues/issue-6-design.md").exists()


def test_migrate_resumes_the_worktree_version_after_stopping_once_the_index_moved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={})
    _migrate(wt)
    _write(wt, "issues/issue-6-design.md", "[r](issue-5-design.md)\n")
    _git(wt, "add", "issues/issue-6-design.md")
    rows = issues_untracked.untracked_rows(wt)
    calls = []

    def stop_once(root: Path, source: str, target: str, expected: Any) -> Any:
        calls.append(source)
        raise OSError("disk full")

    monkeypatch.setattr(issues_migrate_park, "move_untracked_file", stop_once)
    first = issues_migrate.migrate(wt, approvals=_rows_approved(rows))
    assert first["status"] == "stopped" and calls
    assert _index(wt, "issues/6/design.md") == "[r](../5/design.md)\n"  # インデックスは付け替え済み
    monkeypatch.undo()
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    got = _migrate(wt, approvals=_rows_approved(rows))
    assert _moved(got) == {"issues/issue-6-design.md"}
    assert (wt / "issues/6/design.md").read_text(encoding="utf-8") == "[r](../5/design.md)\n"
    assert _git(wt, "status", "--porcelain") == "A  issues/6/design.md"


def test_reference_left_after_an_earlier_migration_is_rewritten_only_for_the_same_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={})
    _migrate(wt)
    # 前の移行の後に、旧いパスへの参照だけが用語集へ入った（参照の書き換えだけが残った状態）
    _write(wt, "g.json", _glossary({"語": "issues/issue-5-design.md", "記録の無い語": "issues/issue-9-design.md"}))
    _git(wt, "commit", "-qam", "旧い参照を足す")
    got = _migrate(wt)
    assert _refs_left(got) == {"issues/issue-9-design.md": "unrecorded"}
    terms = {t["term"]: t["pending_source"] for t in json.loads(_git(wt, "show", "HEAD:g.json"))["terms"]}
    assert terms == {"語": "issues/5/design.md", "記録の無い語": "issues/issue-9-design.md"}
    assert _git(wt, "status", "--porcelain") == ""


def test_reference_to_a_document_edited_after_the_migration_is_unrecorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={})
    _migrate(wt)
    _write(wt, "issues/5/design.md", "書き直した\n")
    _write(wt, "g.json", _glossary({"語": "issues/issue-5-design.md"}))
    _git(wt, "commit", "-qam", "編集")
    before = _git(wt, "rev-parse", "HEAD")
    got = _migrate(wt)
    assert _refs_left(got) == {"issues/issue-5-design.md": "unrecorded"}
    assert _git(wt, "rev-parse", "HEAD") == before


def test_untracked_settings_are_rewritten_only_with_a_current_approval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={}, settings=False)
    _write(wt, _SETTINGS, _settings(_OLD_GLOBS))
    sha = hashlib.sha256((wt / _SETTINGS).read_bytes()).hexdigest()
    got = _migrate(wt, with_settings=True, approvals=issues_migrate.Approvals(settings=lambda root, s: None))
    assert _left(got)[_SETTINGS] == "settings_unapproved"
    got = _migrate(wt, with_settings=True, approvals=_settings_approved(sha, revoked=True))  # 書く直前に取り消された
    assert _left(got)[_SETTINGS] == "settings_unapproved"
    assert json.loads((wt / _SETTINGS).read_text(encoding="utf-8"))["check"]["paths"] == _OLD_GLOBS
    assert json.loads((wt / _SETTINGS).read_text(encoding="utf-8"))["check"]["paths"] == _OLD_GLOBS
    row = issues_untracked.settings_row(wt)
    assert row is not None and row["before"] == sha
    got = _migrate(wt, with_settings=True, approvals=_settings_approved(sha))
    assert _SETTINGS not in _left(got)
    assert json.loads((wt / _SETTINGS).read_text(encoding="utf-8"))["check"]["paths"] == _NEW_GLOBS
    assert hashlib.sha256((wt / _SETTINGS).read_bytes()).hexdigest() == row["after"]


def test_settings_ready_without_the_flag_are_reported_as_with_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={})
    got = _migrate(wt, approvals=issues_migrate.Approvals(gate=True))
    assert _left(got)[_SETTINGS] == "with_settings"


def test_tracked_settings_are_committed_without_a_list_when_the_gate_shows_the_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={})
    asked: list[str] = []
    got = _migrate(wt, with_settings=True, approvals=issues_migrate.Approvals(settings=lambda r, s: asked.append(s), gate=True))
    assert _SETTINGS not in _left(got) and asked == []
    assert json.loads(_git(wt, "show", f"HEAD:{_SETTINGS}"))["check"]["paths"] == _NEW_GLOBS


def test_tracked_settings_approved_for_the_worktree_version_only_are_not_committed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={})
    _write(wt, _SETTINGS, _settings([*_OLD_GLOBS, "docs/*.md"]))
    worktree_sha = hashlib.sha256((wt / _SETTINGS).read_bytes()).hexdigest()
    got = _migrate(wt, with_settings=True, approvals=_settings_approved(worktree_sha))
    assert _left(got)[_SETTINGS] == "settings_unapproved"
    assert json.loads(_git(wt, "show", f"HEAD:{_SETTINGS}"))["check"]["paths"] == _OLD_GLOBS


def test_settings_gate_is_false_outside_a_sprint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={})
    assert issues_cmd.settings_gate(wt, None, None) is False


@pytest.mark.parametrize(
    ("change", "holds"),
    [
        ({}, True),
        ({"own_diff": False}, False),  # 承認ゲートが見るのは後の版上げの PR の差分か、承認の経路がレビュー
        ({"sprint_target": "develop"}, False),
        ({"gate_ahead": False}, False),  # 承認ゲートの工程が始まった・終えた（この後の差分を人が見ると言えない）
        ({"pr_known": False}, False),
        ({"same_place": False}, False),
    ],
)
def test_settings_gate_holds_only_when_every_condition_is_confirmed(change: dict[str, Any], holds: bool) -> None:
    facts: dict[str, Any] = {
        "own_diff": True,
        "sprint_target": "main",
        "production": "main",
        "gate_ahead": True,
        "pr_known": True,
        "same_place": True,
    }
    assert issues_decide.settings_gate_holds(**{**facts, **change}) is holds


def test_proposal_rows_and_approval_use_the_same_pairs_and_recheck_after_dropping_a_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """承認した一覧の 1 行が落ちると、その文書へのリンクを直した残りの行も聞き直しになる（移さない文書を指すリンクを承認と取り違えない）。"""
    _, wt = _repo(tmp_path, monkeypatch, terms={})
    _write(wt, "issues/issue-7-design.md", "[計画](issue-7-plan.md)\n")
    _write(wt, "issues/issue-7-plan.md", "plan\n")
    rows = issues_untracked.untracked_rows(wt)
    _write(wt, "issues/issue-7-plan.md", "changed\n")
    got = _migrate(wt, approvals=_rows_approved(rows))
    assert _left(got)["issues/issue-7-plan.md"] == "rewrite_changed"
    assert _left(got)["issues/issue-7-design.md"] == "rewrite_changed"


def _untracked_glossary(wt: Path) -> None:
    """用語集の SSOT を追跡から外してコミットする（利用者の手元にだけある形）。"""
    _git(wt, "rm", "-q", "--cached", "g.json")
    _write(wt, ".gitignore", ".ndf/\ng.json\n")
    _git(wt, "add", ".gitignore")
    _git(wt, "commit", "-qm", "untrack glossary")


def test_untracked_glossary_is_rewritten_only_after_its_list_is_approved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={"設計の語": "issues/issue-5-design.md"})
    _untracked_glossary(wt)
    before = (wt / "g.json").read_text(encoding="utf-8")
    rows = issues_untracked.untracked_rows(wt)
    assert [r["path"] for r in rows if r["target"] is None] == ["g.json"]
    assert _left(_migrate(wt))["g.json"] == "awaiting_approval"  # 承認の前は書かない
    assert (wt / "g.json").read_text(encoding="utf-8") == before
    got = _migrate(wt, approvals=_rows_approved(rows))
    assert "g.json" not in _left(got), got
    assert json.loads((wt / "g.json").read_text(encoding="utf-8"))["terms"][0]["pending_source"] == "issues/5/design.md"
    assert "g.json" not in _git(wt, "ls-files").splitlines()


def test_untracked_glossary_edited_after_approval_is_not_rewritten(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _repo(tmp_path, monkeypatch, terms={"設計の語": "issues/issue-5-design.md"})
    _untracked_glossary(wt)
    _migrate(wt)
    rows = issues_untracked.untracked_rows(wt)
    edited = _glossary({"設計の語": "issues/issue-5-design.md", "足した語": ""})
    _write(wt, "g.json", edited)
    got = _migrate(wt, approvals=_rows_approved(rows))
    assert _left(got)["g.json"] == "awaiting_approval"
    assert (wt / "g.json").read_text(encoding="utf-8") == edited
