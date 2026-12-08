"""一時インデックスの `Git`（`issues_refs.scratch_index`）の振る舞いを固定する（I-005 のリファクタリングの前）。

移行の書き換えは利用者のインデックスを触らず、`scratch_index` が返す `Git` で別のインデックスへ読み書きする。
作り方を `units_sync._scratch_index` と合わせて `Git` のメソッドへ移しても、次が変わらないことを縛る:
`GIT_INDEX_FILE` が渡したパスを指すこと・作業場所などほかの欄を引き継ぐこと・元の `Git` を変えないこと・
実際の git の操作が一時インデックスへ向き、利用者のインデックスを変えないこと。
"""

from __future__ import annotations

import time
from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters.git import Git, run_git
from ndf.domains.records import issues_refs


def _repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q")
    (root / "a.txt").write_text("a\n", encoding="utf-8")
    git_sandbox.sh(root, "add", "a.txt")
    git_sandbox.sh(root, "commit", "-q", "-m", "init", identity=True)
    return root


def test_scratch_index_points_git_index_file_at_the_given_path(tmp_path: Path) -> None:
    index = tmp_path / "scratch" / "index"
    got = issues_refs.scratch_index(Git(tmp_path), index)
    assert got.env == {"GIT_INDEX_FILE": str(index)}


def test_scratch_index_keeps_the_other_fields_and_leaves_the_original_unchanged(tmp_path: Path) -> None:
    deadline = time.monotonic() + 600
    original = Git(tmp_path, run_git, None, deadline)
    got = issues_refs.scratch_index(original, tmp_path / "index")
    assert (got.cwd, got.runner, got.deadline) == (tmp_path, run_git, deadline)
    assert got is not original
    assert original.env is None


def test_scratch_index_reads_and_writes_the_scratch_index_without_touching_the_users_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path, monkeypatch)
    users_index = root / ".git" / "index"
    before = users_index.read_bytes()
    scratch_path = tmp_path / "scratch-index"
    scratch = issues_refs.scratch_index(Git(root), scratch_path)

    scratch.run_bytes("read-tree", "HEAD")
    blob = scratch.run_bytes("hash-object", "-w", "--stdin", stdin=b"b\n").decode().strip()
    scratch.run_bytes("update-index", "--add", "--cacheinfo", f"100644,{blob},b.txt")
    listed = scratch.run_bytes("ls-files", "-z").split(b"\0")

    assert scratch_path.is_file()
    assert [p for p in listed if p] == [b"a.txt", b"b.txt"]
    assert users_index.read_bytes() == before
    assert git_sandbox.sh(root, "ls-files").splitlines() == ["a.txt"]
