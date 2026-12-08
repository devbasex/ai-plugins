"""`git ls-files -s -z` の出力の解釈（I-002 の直す前の振る舞いの固定）。

`issues_migrate._index_entries`・`issues_refs._index_blobs`・`issues_untracked._staged_entries` が、ステージ・モード・
特殊な字を含むパス・リテラルのパス指定をどう扱うかを、実物のインデックスで縛る。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters.git import Git
from ndf.domains.records import issues_migrate, issues_refs, issues_untracked

_TAB = "issues/1/a\tb c.md"
_RAW = b"issues/1/\xff.md"  # UTF-8 で読めない名前


def _blob(root: Path, text: str) -> str:
    return (
        subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=root, input=text.encode(), check=True, capture_output=True)
        .stdout.decode()
        .strip()
    )


def _index(root: Path, rows: list[tuple[str, str, int, bytes]]) -> None:
    """（モード, blob, ステージ, パス）をインデックスへ置く。"""
    data = b"".join(f"{mode} {sha} {stage}\t".encode() + path + b"\0" for mode, sha, stage, path in rows)
    subprocess.run(["git", "update-index", "-z", "--index-info"], cwd=root, input=data, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict[str, str]]:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "r"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q", "-b", "main")
    shas = {k: _blob(root, k) for k in ("plain", "exe", "link", "tab", "raw", "base", "ours", "theirs", "glob", "other")}
    _index(
        root,
        [
            ("100644", shas["plain"], 0, b"issues/1/plain.md"),
            ("100755", shas["exe"], 0, b"issues/1/run.sh"),
            ("120000", shas["link"], 0, b"issues/1/link"),
            ("100644", shas["tab"], 0, _TAB.encode()),
            ("100644", shas["raw"], 0, _RAW),
            ("100644", shas["base"], 1, b"issues/2/conflict.md"),
            ("100644", shas["ours"], 2, b"issues/2/conflict.md"),
            ("100644", shas["theirs"], 3, b"issues/2/conflict.md"),
            ("100644", shas["glob"], 0, b"issues/3/ab.md"),
            ("100644", shas["other"], 0, b"docs/x.md"),
        ],
    )
    return root, shas


def test_index_entries_splits_stage_zero_from_unmerged_under_issues(repo: tuple[Path, dict[str, str]]) -> None:
    root, shas = repo
    found, unmerged = issues_migrate._index_entries(Git(root))
    assert found == {
        "issues/1/plain.md": ("100644", shas["plain"]),
        "issues/1/run.sh": ("100755", shas["exe"]),
        "issues/1/link": ("120000", shas["link"]),
        _TAB: ("100644", shas["tab"]),
        os.fsdecode(_RAW): ("100644", shas["raw"]),
        "issues/3/ab.md": ("100644", shas["glob"]),
    }
    assert unmerged == frozenset({"issues/2/conflict.md"})
    assert isinstance(unmerged, frozenset)


def test_index_entries_is_empty_without_issue_entries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "e"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q", "-b", "main")
    assert issues_migrate._index_entries(Git(root)) == ({}, frozenset())


def test_staged_entries_returns_only_stage_zero_of_the_given_paths(repo: tuple[Path, dict[str, str]]) -> None:
    root, shas = repo
    got = issues_untracked._staged_entries(
        Git(root), ["issues/1/plain.md", _TAB, os.fsdecode(_RAW), "issues/2/conflict.md", "issues/9/none.md"]
    )
    assert got == {
        "issues/1/plain.md": ("100644", shas["plain"]),
        _TAB: ("100644", shas["tab"]),
        os.fsdecode(_RAW): ("100644", shas["raw"]),
    }


def test_staged_entries_reads_paths_literally(repo: tuple[Path, dict[str, str]]) -> None:
    root, _ = repo
    assert issues_untracked._staged_entries(Git(root), ["issues/3/a*.md", "issues/3/a?.md"]) == {}


def test_staged_entries_with_no_paths_does_not_run_git(tmp_path: Path) -> None:
    # git のリポジトリでない場所でも、パスが無ければ git を打たずに空を返す
    assert issues_untracked._staged_entries(Git(tmp_path), []) == {}


def test_index_blobs_keeps_the_stage_and_the_last_unmerged_stage(repo: tuple[Path, dict[str, str]]) -> None:
    root, shas = repo
    got = issues_refs._index_blobs(
        Git(root), ["issues/1/run.sh", "issues/1/link", _TAB, os.fsdecode(_RAW), "issues/2/conflict.md", "issues/9/none.md"]
    )
    assert got == {
        "issues/1/run.sh": ("100755", shas["exe"], "0"),
        "issues/1/link": ("120000", shas["link"], "0"),
        _TAB: ("100644", shas["tab"], "0"),
        os.fsdecode(_RAW): ("100644", shas["raw"], "0"),
        # 未解決の競合はステージ 1〜3 が順に並び、最後のステージ 3 が残る
        "issues/2/conflict.md": ("100644", shas["theirs"], "3"),
    }


def test_index_blobs_reads_paths_literally(repo: tuple[Path, dict[str, str]]) -> None:
    root, _ = repo
    assert issues_refs._index_blobs(Git(root), ["issues/3/a*.md"]) == {}


def test_index_blobs_with_no_paths_does_not_run_git(tmp_path: Path) -> None:
    assert issues_refs._index_blobs(Git(tmp_path), []) == {}
