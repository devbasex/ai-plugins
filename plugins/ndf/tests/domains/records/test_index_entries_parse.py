"""`git ls-files -s -z` の出力の解釈（I-002 の直す前の振る舞いの固定）。

`issues_migrate._index_entries`・`issues_refs._index_blobs`・`issues_untracked._staged_entries` が、ステージ・モード・
特殊な字を含むパス・リテラルのパス指定をどう扱うかを縛る。モード・ステージ・パスの解析は `ls-files` の出力のバイト列を
差し替えて確かめ、実 Git が必要なもの（リテラルのパス指定と、特殊な字を含むパスの出力の形）は 1 つのリポジトリでまとめて確かめる。
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
from pathlib import Path
from typing import Optional

import git_sandbox
import pytest

from ndf.adapters.git import Git
from ndf.core import issue_docs
from ndf.domains.records import issues_migrate, issues_refs, issues_untracked

_TAB = "issues/1/a\tb c.md"
_RAW = b"issues/1/\xff.md"  # UTF-8 で読めない名前
_SHA = {k: f"{n:040x}" for n, k in enumerate(("plain", "exe", "link", "tab", "raw", "base", "ours", "theirs", "glob"), start=1)}


@dataclasses.dataclass(frozen=True)
class _Recorded(Git):
    """`run_bytes` の引数を記録し、決めたバイト列を返す（git を起動しない）。"""

    out: bytes = b""
    calls: list[tuple[str, ...]] = dataclasses.field(default_factory=list)

    def run_bytes(self, *args: str, stdin: Optional[bytes] = None, codes: object = (0,)) -> bytes:
        self.calls.append(args)
        return self.out


def _ls(rows: list[tuple[str, str, int, bytes]]) -> bytes:
    """（モード, blob, ステージ, パス）を `git ls-files -s -z` の出力の形にする。"""
    return b"".join(f"{mode} {sha} {stage}\t".encode() + path + b"\0" for mode, sha, stage, path in rows)


_ROWS = [
    ("100644", _SHA["plain"], 0, b"issues/1/plain.md"),
    ("100755", _SHA["exe"], 0, b"issues/1/run.sh"),
    ("120000", _SHA["link"], 0, b"issues/1/link"),
    ("100644", _SHA["tab"], 0, _TAB.encode()),
    ("100644", _SHA["raw"], 0, _RAW),
    ("100644", _SHA["base"], 1, b"issues/2/conflict.md"),
    ("100644", _SHA["ours"], 2, b"issues/2/conflict.md"),
    ("100644", _SHA["theirs"], 3, b"issues/2/conflict.md"),
    ("100644", _SHA["glob"], 0, b"issues/3/ab.md"),
]


def test_index_entries_splits_stage_zero_from_unmerged_under_issues() -> None:
    git = _Recorded(out=_ls(_ROWS))
    found, unmerged = issues_migrate._index_entries(git)
    assert git.calls == [("ls-files", "-s", "-z", "--", issue_docs.folder())]
    assert found == {
        "issues/1/plain.md": ("100644", _SHA["plain"]),
        "issues/1/run.sh": ("100755", _SHA["exe"]),
        "issues/1/link": ("120000", _SHA["link"]),
        _TAB: ("100644", _SHA["tab"]),
        os.fsdecode(_RAW): ("100644", _SHA["raw"]),
        "issues/3/ab.md": ("100644", _SHA["glob"]),
    }
    assert unmerged == frozenset({"issues/2/conflict.md"})
    assert isinstance(unmerged, frozenset)


def test_index_entries_is_empty_without_issue_entries() -> None:
    assert issues_migrate._index_entries(_Recorded(out=b"")) == ({}, frozenset())


def test_staged_entries_returns_only_stage_zero() -> None:
    git = _Recorded(out=_ls([r for r in _ROWS if r[3] in (b"issues/1/plain.md", _TAB.encode(), _RAW, b"issues/2/conflict.md")]))
    got = issues_untracked._staged_entries(git, ["issues/1/plain.md", _TAB, os.fsdecode(_RAW), "issues/2/conflict.md", "issues/9/none.md"])
    assert got == {
        "issues/1/plain.md": ("100644", _SHA["plain"]),
        _TAB: ("100644", _SHA["tab"]),
        os.fsdecode(_RAW): ("100644", _SHA["raw"]),
    }


def test_staged_entries_with_no_paths_does_not_run_git() -> None:
    git = _Recorded(out=b"")
    assert issues_untracked._staged_entries(git, []) == {}
    assert git.calls == []


def test_index_blobs_keeps_the_stage_and_the_last_unmerged_stage() -> None:
    wanted = ["issues/1/run.sh", "issues/1/link", _TAB, os.fsdecode(_RAW), "issues/2/conflict.md", "issues/9/none.md"]
    git = _Recorded(out=_ls([r for r in _ROWS if os.fsdecode(r[3]) in wanted]))
    got = issues_refs._index_blobs(git, wanted)
    assert git.calls == [("ls-files", "-s", "-z", "--", *(f":(literal){p}" for p in wanted))]
    assert got == {
        "issues/1/run.sh": ("100755", _SHA["exe"], "0"),
        "issues/1/link": ("120000", _SHA["link"], "0"),
        _TAB: ("100644", _SHA["tab"], "0"),
        os.fsdecode(_RAW): ("100644", _SHA["raw"], "0"),
        # 未解決の競合はステージ 1〜3 が順に並び、最後のステージ 3 が残る
        "issues/2/conflict.md": ("100644", _SHA["theirs"], "3"),
    }


def test_index_blobs_with_no_paths_does_not_run_git() -> None:
    git = _Recorded(out=b"")
    assert issues_refs._index_blobs(git, []) == {}
    assert git.calls == []


def test_real_git_reads_paths_literally_and_keeps_special_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "r"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q", "-b", "main")
    sha = (
        subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=root, input=b"x", check=True, capture_output=True)
        .stdout.decode()
        .strip()
    )
    rows = [("100644", sha, 0, p) for p in (_TAB.encode(), _RAW, b"issues/3/ab.md", b"docs/x.md")]
    rows.append(("100644", sha, 2, b"issues/2/conflict.md"))
    subprocess.run(["git", "update-index", "-z", "--index-info"], cwd=root, input=_ls(rows), check=True, capture_output=True)
    git = Git(root)
    # 特殊な字を含むパスは実 Git の出力でもそのまま読め、`issues/` の外は含まない
    assert issues_migrate._index_entries(git) == (
        {_TAB: ("100644", sha), os.fsdecode(_RAW): ("100644", sha), "issues/3/ab.md": ("100644", sha)},
        frozenset({"issues/2/conflict.md"}),
    )
    assert issues_refs._index_blobs(git, [_TAB, os.fsdecode(_RAW)]) == {
        _TAB: ("100644", sha, "0"),
        os.fsdecode(_RAW): ("100644", sha, "0"),
    }
    # パスの指定はワイルドカードとして読まない
    assert issues_refs._index_blobs(git, ["issues/3/a*.md", "issues/3/a?.md"]) == {}
