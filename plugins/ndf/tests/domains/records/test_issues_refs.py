"""移行の参照の書き換え（`ndf.domains.records.issues_refs` と `migrate` の用語集・設定・相対リンク。#5300 の Task 9）。

受け入れ条件 5（用語集の検査が新しい配置の文書を照らす）と、設計書のテスト設計の「`migrate` の用語集」「移行が書き換える設定と書き先」の行を縛る。
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
from pathlib import Path
from typing import Any

import git_sandbox
import pytest

from ndf import cli
from ndf.adapters.git import Git
from ndf.adapters.github import GitHubError
from ndf.adapters.github_pulls import Unread
from ndf.contracts import result
from ndf.core import issue_docs
from ndf.domains.records import issues_cmd, issues_migrate, issues_migrate_moves, issues_refs

LEGACY = {
    "issues/issue-5-design.md": "design 5\n",
    "issues/issue-5-requirements.md": "req 5\n",
    "issues/issue-4061-4062-plan.md": "plan\n",
    "issues/notes.md": "notes\n",
}


class FakeHub:
    """`aliased_partial` だけを持つ GitHub。`states` は番号 → 状態（無い番号は読めない）。"""

    def __init__(self, states: dict[int, str]) -> None:
        self.repo = "o/r"
        self.states = states

    def aliased_partial(self, selections: dict[str, str]) -> tuple[dict[str, Any], list[Unread]]:
        got = {k: ({"state": self.states[int(k)]} if int(k) in self.states else None) for k in selections}
        missed = tuple(k for k, v in got.items() if v is None)
        return got, ([Unread(missed, GitHubError("not found"))] if missed else [])


class _StopOnce:
    """呼ばれた最初の 1 回だけ `OSError` で止まる関数の代役。"""

    def __init__(self, real: Any) -> None:
        self.real, self.calls = real, 0

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.calls += 1
        if self.calls == 1:
            raise OSError("disk full")
        return self.real(*args, **kwargs)


def _write(root: Path, rel: str, text: str = "x\n") -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


def _git(root: Path, *args: str) -> str:
    return git_sandbox.sh(root, *args, strip=True, identity=True)


def _status(root: Path) -> list[str]:
    return git_sandbox.sh(root, "status", "--porcelain").splitlines()


def _migrate(root: Path) -> dict[str, Any]:
    got = issues_migrate.migrate(root)
    assert result.errors(got, result.code_for(got)) == []
    return got


def _names(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in (root / "issues").rglob("*") if p.is_file())


def _left(got: dict[str, Any]) -> dict[str, str]:
    return {i["path"]: i["reason"] for i in got["items"] if i["category"] == "left"}


_SETTINGS = ".ndf/glossary.json"
_OLD_GLOBS = ["issues/*-requirements.md", "issues/*-design.md", "issues/*-design-decisions.md", "issues/*-design-detail.md"]


def _glossary_json(terms: list[dict[str, Any]]) -> str:
    return json.dumps({"version": 1, "contexts": [{"id": "c", "name": "c"}], "terms": terms}, ensure_ascii=False, indent=2) + "\n"


def _settings_json(paths: list[str]) -> str:
    raw = {"source": "g.json", "document": "g.md", "check": {"paths": paths, "term_sections": ["用語"]}}
    return json.dumps(raw, ensure_ascii=False, indent=2) + "\n"


_TERMS = [
    {"context": "c", "term": "語", "meaning": "m", "source": "", "pending_source": "issues/issue-5-design.md"},
    {"context": "c", "term": "残す語", "meaning": "m", "source": "", "pending_source": "issues/issue-7-design.md"},
]


def _glossary_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **extra: str) -> tuple[Path, Path]:
    """旧い形の文書・相対リンクを持つ文書・用語集・追跡している設定をコミットしたメインディレクトリと、その worktree。"""
    files = {
        **LEGACY,
        "issues/issue-5-design.md": "[要求](issue-5-requirements.md) [読む](notes.md)\n",
        "docs/guide.md": "[設計](../issues/issue-5-design.md)\n",
        "g.json": _glossary_json(_TERMS),
        **extra,
    }
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    main = tmp_path / "r"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _git(main, "remote", "add", "origin", "https://github.com/o/r.git")
    _write(main, "README.md")
    _write(main, ".gitignore", ".ndf/\n")
    for rel, text in files.items():
        _write(main, rel, text)
    _write(main, _SETTINGS, _settings_json(_OLD_GLOBS))
    _git(main, "add", "-A")
    _git(main, "add", "-f", _SETTINGS)
    _git(main, "commit", "-qm", "docs")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "feat", str(wt))
    return main, wt


def _show(root: Path, spec: str) -> str:
    return git_sandbox.sh(root, "show", spec)


def test_migrate_rewrites_glossary_references_and_links_in_a_second_commit_and_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wt = _glossary_worktree(tmp_path, monkeypatch)
    before = _git(wt, "rev-parse", "HEAD")
    got = _migrate(wt)
    assert got["status"] == "ok", got
    assert _git(wt, "rev-list", "--count", f"{before}..HEAD") == "2"
    renames = _git(wt, "diff", "--name-status", "-M100%", before, "HEAD~1").splitlines()
    assert sorted(line.split("\t")[0] for line in renames) == ["R100", "R100", "R100"]
    assert sorted(_git(wt, "diff", "--name-only", "HEAD~1", "HEAD").splitlines()) == ["docs/guide.md", "g.json", "issues/5/design.md"]
    terms = {t["term"]: t["pending_source"] for t in json.loads(_show(wt, "HEAD:g.json"))["terms"]}
    assert terms == {"語": "issues/5/design.md", "残す語": "issues/issue-7-design.md"}
    assert _show(wt, "HEAD:docs/guide.md") == "[設計](../issues/5/design.md)\n"
    assert _show(wt, "HEAD:issues/5/design.md") == "[要求](requirements.md) [読む](../notes.md)\n"
    # 手元のインデックスとworktreeにも同じ書き換えが入り、旧い参照の差分が残らない。設定は --with-settings が無ければ変えない
    assert _status(wt) == []
    assert json.loads((wt / "g.json").read_text(encoding="utf-8"))["terms"][0]["pending_source"] == "issues/5/design.md"
    assert json.loads((wt / _SETTINGS).read_text(encoding="utf-8"))["check"]["paths"] == _OLD_GLOBS


def test_migrate_does_not_rewrite_a_reference_to_a_file_it_left(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _glossary_worktree(tmp_path, monkeypatch, **{"issues/5/design.md": "taken\n"})
    got = _migrate(wt)
    assert _left(got)["issues/issue-5-design.md"] == "conflict"
    terms = {t["term"]: t["pending_source"] for t in json.loads(_show(wt, "HEAD:g.json"))["terms"]}
    assert terms["語"] == "issues/issue-5-design.md"
    assert _show(wt, "HEAD:docs/guide.md") == "[設計](../issues/issue-5-design.md)\n"


def test_migrate_keeps_a_users_change_to_a_rewritten_file_and_reports_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _glossary_worktree(tmp_path, monkeypatch)
    _write(wt, "docs/guide.md", "利用者の編集\n")
    got = _migrate(wt)
    assert got["status"] == "ok", got
    assert _left(got)["docs/guide.md"] == "user_changed"
    assert (wt / "docs/guide.md").read_text(encoding="utf-8") == "利用者の編集\n"
    assert _show(wt, "HEAD:docs/guide.md") == "[設計](../issues/5/design.md)\n"
    assert _status(wt) == [" M docs/guide.md"]


def test_migrate_with_settings_rewrites_the_globs_only_when_the_settings_are_approved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wt = _glossary_worktree(tmp_path, monkeypatch)
    asked: list[str] = []

    def refuse(root: Path, sha256: str) -> None:
        asked.append(sha256)

    got = issues_migrate.migrate(wt, with_settings=True, approvals=issues_migrate.Approvals(settings=refuse))
    assert got["status"] == "ok", got
    assert _left(got)[_SETTINGS] == "settings_unapproved"
    assert len(asked) == 1 and not [n for n in _names(wt) if n.startswith("issues/issue-")]
    assert json.loads(_show(wt, f"HEAD:{_SETTINGS}"))["check"]["paths"] == _OLD_GLOBS


def test_migrate_with_approved_settings_makes_new_form_documents_visible_to_the_glossary_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """受け入れ条件 5: 移行の後、設定の対象パスが新しい配置の要求仕様書・設計書・詳細設計書に当たり、`check` が旧い glob を報告しない。"""
    _, wt = _glossary_worktree(tmp_path, monkeypatch)
    approved = hashlib.sha256((wt / _SETTINGS).read_bytes()).hexdigest()
    ref = ("s1", "sha-of-list", 0)

    @contextlib.contextmanager
    def hold(root: Path, refs: Any) -> Any:
        yield frozenset(refs)

    approvals = issues_migrate.Approvals(settings=lambda root, sha: ref if sha == approved else None, hold=hold)
    got = issues_migrate.migrate(wt, with_settings=True, approvals=approvals)
    assert got["status"] == "ok" and _SETTINGS not in _left(got), got
    paths = json.loads(_show(wt, f"HEAD:{_SETTINGS}"))["check"]["paths"]
    assert paths == ["issues/*/requirements.md", "issues/*/design.md", "issues/*/design-decisions.md", "issues/*/design-detail.md"]
    assert json.loads((wt / _SETTINGS).read_text(encoding="utf-8"))["check"]["paths"] == paths
    assert any(fnmatch.fnmatch("issues/5/requirements.md", g) for g in paths)
    assert _SETTINGS in _git(wt, "diff", "--name-only", "HEAD~1", "HEAD").splitlines()
    assert [r for r in issues_cmd.check([wt], lambda r: FakeHub({5: "OPEN"}))["items"] if r.get("reason")] == []


def test_migrate_resumes_the_rewrites_after_stopping_before_the_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _glossary_worktree(tmp_path, monkeypatch)
    before = _git(wt, "rev-parse", "HEAD")
    stopper = _StopOnce(issues_migrate_moves.move_files)
    monkeypatch.setattr(issues_migrate_moves, "move_files", stopper)
    first = _migrate(wt)
    assert first["status"] == "stopped"
    second = _migrate(wt)
    assert second["status"] == "ok", second
    assert _git(wt, "rev-list", "--count", f"{before}..HEAD") == "2" and _status(wt) == []
    assert (wt / "docs/guide.md").read_text(encoding="utf-8") == "[設計](../issues/5/design.md)\n"


def test_check_migration_commits_reports_a_rewrite_outside_the_expected_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, wt = _glossary_worktree(tmp_path, monkeypatch)
    before = _git(wt, "rev-parse", "HEAD")
    _migrate(wt)
    renamed, built = _git(wt, "rev-parse", "HEAD~1"), _git(wt, "rev-parse", "HEAD")
    sources = ("issues/issue-4061-4062-plan.md", "issues/issue-5-design.md", "issues/issue-5-requirements.md")
    migration = issues_refs.Migration(Git(wt), before, renamed, tuple((m, str(issue_docs.migrated_path(m))) for m in sources))
    assert issues_refs.check_migration_commits(migration, built, settings=False, settings_rel=_SETTINGS) == []
    _write(wt, "README.md", "無関係な変更\n")
    _git(wt, "commit", "-qam", "unrelated")
    assert issues_refs.check_migration_commits(migration, _git(wt, "rev-parse", "HEAD"), settings=False, settings_rel=_SETTINGS) != []


def test_records_issues_migrate_with_settings_leaves_the_settings_without_an_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, last_result
) -> None:
    _, wt = _glossary_worktree(tmp_path, monkeypatch)
    monkeypatch.setenv("NDF_PROGRESS_DB", f"sqlite:///{tmp_path / 'missing' / 'progress.sqlite'}")
    code = cli.main(["records", "--cwd", str(wt), "issues", "migrate", "--with-settings"])
    got = last_result(capsys.readouterr().out)
    assert result.errors(got, code) == [] and got["status"] == "ok", got
    assert _left(got)[_SETTINGS] == "settings_unapproved"
    assert json.loads((wt / _SETTINGS).read_text(encoding="utf-8"))["check"]["paths"] == _OLD_GLOBS
