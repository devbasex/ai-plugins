"""コミットの中の設計の文書から触るファイルを求める（`ndf.core.design_results`。#4295）。

文書は設計の手順書（`skills/design/references/design-template.md`）の表の形で作り、git のコミットの読み取りは本物を打つ。
設計 PR の読み出しは偽にする。
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from ndf.adapters import github
from ndf.adapters.git import Git, GitError
from ndf.core import design_results
from ndf.core.plan import units_files

HEAD = "| 課題 | 扱い | 統合先 | 触るファイル |\n| --- | --- | --- | --- |\n"


def _design(*rows: str) -> str:
    return "# 設計\n\n## 設計の結果\n\n" + HEAD + "\n".join(rows) + "\n"


def _detail(*paths: str) -> str:
    rows = "\n".join(f"| `{p}` | 変更 | 役割 |" for p in paths)
    return f"# 詳細\n\n## モジュールマップ\n\n```text\nplugins/\n```\n\n| パス | 種類 | 役割 |\n| --- | --- | --- |\n{rows}\n"


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def _tree(tmp_path: Path, **docs: str) -> units_files.Tree:
    """`issues/<名前>.md` を持つコミット。名前の `_` は `-` にする。"""
    repo = tmp_path / "repo"
    (repo / "issues").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for name, text in docs.items():
        (repo / "issues" / f"{name.replace('_', '-')}.md").write_text(text, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "docs")
    return units_files.Tree(repo, _git(repo, "rev-parse", "HEAD"))


def test_the_files_are_the_union_of_the_results_and_the_map(tmp_path):
    cell = "`src/a.py::f`、`src/a.py::C.m`（`src/note.py` を参照）、`app/(admin)/page.tsx`"
    tree = _tree(
        tmp_path,
        issue_7_8_design=_design(
            f"| #7 | 実装する | — | {cell} |", "| #8 | 実装する | — | `src/b.py` |", "| #9 | 実装する | — | `other.py` |"
        ),
        issue_7_8_design_detail=_detail("./src/a.py", "other.py", "src/map_only.py"),
    )

    got = design_results.scope_of([7, 8], tree)

    assert got.files == ("src/a.py", "app/(admin)/page.tsx", "src/b.py", "src/map_only.py")
    assert [(s["path"], s["role"], s["issues"]) for s in got.sources] == [
        ("issues/issue-7-8-design.md", "design", [7, 8]),
        ("issues/issue-7-8-design-detail.md", "detail", [7, 8]),
    ]
    assert {s["commit"] for s in got.sources} == {tree.commit}


def test_a_merged_issue_takes_the_files_of_its_target_and_closed_issues_add_nothing(tmp_path):
    tree = _tree(
        tmp_path,
        issue_7_8_design=_design("| #7 | マージする | #8 | — |", "| #8 | 実装する | — | `src/b.py` |"),
        issue_9_design=_design("| #9 | 閉じる | — | — |"),
    )

    assert design_results.scope_of([7], tree).files == ("src/b.py",)
    assert design_results.scope_of([9], tree).files == ()


@pytest.mark.parametrize(
    ("docs", "word"),
    [
        ({}, "無い"),
        (
            {
                "issue_7_design": _design("| #7 | 実装する | — | `a.py` |"),
                "issue_6_7_design": _design("| #7 | 実装する | — | `a.py` |"),
            },
            "2 つ以上",
        ),
        ({"issue_7_design": _design("| #7 | 実装する | — |  |")}, "空"),
        ({"issue_7_design": _design("| #7 | マージする | #8 | — |")}, "統合先"),
        (
            {
                "issue_7_design": _design("| #7 | 実装する | — | `a.py` |"),
                "issue_7_design_detail": "# 詳細\n\n## モジュールマップ\n\n文だけ\n",
            },
            "モジュールマップ",
        ),
    ],
)
def test_missing_entries_give_no_files_and_a_reason(tmp_path, docs, word):
    got = design_results.scope_of([7], _tree(tmp_path, **docs))

    assert got.files is None and word in got.reason


def test_a_version_that_cannot_be_read_is_a_fetch_failure(tmp_path):
    tree = _tree(tmp_path)

    with pytest.raises(design_results.DocsUnreadable):
        design_results.scope_of([7], tree._replace(deadline=time.monotonic() - 1))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (_detail("a.py", "b.py"), ["a.py", "b.py"]),
        (_detail("a.py").replace("## モジュールマップ", "## 地図"), ["a.py"]),
        ("## モジュールマップ\n\n| 種類 |\n| --- |\n", None),
    ],
)
def test_map_paths_reads_the_path_column(text, expected):
    assert design_results.map_paths(text) == expected


class _Pull:
    def __init__(self, merged: bool, sha: str):
        self.merged, self.merge_sha = merged, sha


def _fake_hub(monkeypatch, pull=None, error=None):
    asked: list[float] = []

    class Hub:
        def __init__(self, repo, api):
            pass

        def pull(self, number, timeout=None):
            asked.append(timeout)
            if error is not None:
                raise error
            return pull

    monkeypatch.setattr(github, "GitHub", Hub)
    monkeypatch.setattr(github, "client", lambda *a, **k: None)
    return asked


def test_design_commit_returns_the_merge_commit_within_the_deadline(tmp_path, monkeypatch):
    tree = _tree(tmp_path)
    asked = _fake_hub(monkeypatch, _Pull(True, str(tree.commit)))

    got = design_results.design_commit(tree.root, 5, "o/r", "origin", time.monotonic() + 30)

    assert got == tree.commit and 0 < asked[0] <= 30


def test_design_commit_is_none_for_an_open_pr_and_fails_when_it_cannot_fetch(tmp_path, monkeypatch):
    tree = _tree(tmp_path)
    _fake_hub(monkeypatch, _Pull(False, ""))
    assert design_results.design_commit(tree.root, 5, "o/r", "origin", time.monotonic() + 30) is None
    _fake_hub(monkeypatch, _Pull(True, "0" * 40))
    with pytest.raises(design_results.DocsUnreadable):
        design_results.design_commit(tree.root, 5, "o/r", "origin", time.monotonic() + 30)
    _fake_hub(monkeypatch, error=github.GitHubError("不達", 0))
    with pytest.raises(design_results.DocsUnreadable):
        design_results.design_commit(tree.root, 5, "o/r", "origin", time.monotonic() + 30)


def test_design_commit_does_not_ask_without_time_left(tmp_path, monkeypatch):
    asked = _fake_hub(monkeypatch, _Pull(True, "0" * 40))

    with pytest.raises(design_results.DocsUnreadable):
        design_results.design_commit(tmp_path, 5, "o/r", "origin", time.monotonic() - 1)

    assert asked == []


def test_git_with_a_deadline_does_not_start_without_time_left(tmp_path):
    g = Git(tmp_path, deadline=time.monotonic() - 1)

    for call in (lambda: g.attempt("status"), lambda: g.run("status"), lambda: g.run_bytes("status")):
        with pytest.raises(GitError, match="時間"):
            call()


# --- 新旧の形の設計の文書（#5300 の決定 3「履歴を読む経路」） ------------------------------------------------------


def _tree_of(tmp_path, files: dict[str, str]) -> units_files.Tree:
    """`files`（リポジトリの根からのパス → 本文）を持つコミット。"""
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "docs")
    return units_files.Tree(repo, _git(repo, "rev-parse", "HEAD"))


def test_a_design_pr_in_the_new_form_gives_the_scope(tmp_path):
    tree = _tree_of(
        tmp_path,
        {
            "issues/7-8/design.md": _design("| #7 | 実装する | — | `src/a.py` |", "| #8 | 実装する | — | `src/b.py` |"),
            "issues/7-8/design-detail.md": _detail("src/a.py", "src/map_only.py"),
        },
    )
    got = design_results.scope_of([7, 8], tree)
    assert got.files == ("src/a.py", "src/b.py", "src/map_only.py")
    assert [(s["path"], s["role"]) for s in got.sources] == [("issues/7-8/design.md", "design"), ("issues/7-8/design-detail.md", "detail")]


def test_a_design_pr_in_the_legacy_form_gives_the_same_scope_as_the_new_form(tmp_path):
    legacy = _tree_of(
        tmp_path / "a",
        {
            "issues/issue-7-design.md": _design("| #7 | 実装する | — | `src/a.py` |"),
            "issues/issue-7-design-detail.md": _detail("src/a.py", "src/map_only.py"),
        },
    )
    new = _tree_of(
        tmp_path / "b",
        {
            "issues/7/design.md": _design("| #7 | 実装する | — | `src/a.py` |"),
            "issues/7/design-detail.md": _detail("src/a.py", "src/map_only.py"),
        },
    )
    assert design_results.scope_of([7], legacy).files == design_results.scope_of([7], new).files == ("src/a.py", "src/map_only.py")


def test_both_forms_in_one_commit_take_the_new_form(tmp_path):
    tree = _tree_of(
        tmp_path,
        {
            "issues/issue-7-design.md": _design("| #7 | 実装する | — | `src/old.py` |"),
            "issues/7/design.md": _design("| #7 | 実装する | — | `src/new.py` |"),
        },
    )
    got = design_results.scope_of([7], tree)
    assert got.files == ("src/new.py",) and [s["path"] for s in got.sources] == ["issues/7/design.md"]
    # 旧い形を無視したことを、結果の警告で示す
    assert any("issues/issue-7-design.md" in warning for warning in got.warnings)


def test_each_document_kind_is_read_once(tmp_path, monkeypatch):
    # 候補の選択と本文の取得で同じ文書を読み直さない（設計書と詳細設計書で、ツリーの一覧と本文の取得が各 1 回）
    tree = _tree_of(
        tmp_path,
        {
            "issues/7/design.md": _design("| #7 | 実装する | — | `src/a.py` |"),
            "issues/7/design-detail.md": _detail("src/a.py", "src/map_only.py"),
        },
    )
    calls: list[tuple[str, ...]] = []
    real = units_files.Tree.read_all
    monkeypatch.setattr(units_files.Tree, "read_all", lambda self, paths, *a: calls.append(tuple(paths)) or real(self, paths, *a))
    design_results.scope_of([7], tree)
    assert len(calls) == 2
