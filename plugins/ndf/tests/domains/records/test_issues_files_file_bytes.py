"""作業場所の中のファイルの読み出し `file_bytes`（I-012 の共通化の前に今の振る舞いを固定する）。

親を 1 つずつリンクをたどらずに開く処理を `issues_replace._open_parent` と共有しても、読める・None を返す場合と、
開いた記述子を閉じ忘れないことが変わらないことを確かめる。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from ndf.domains.records.issues_files import file_bytes


def _open_fds() -> set[str]:
    """この処理が今開いている記述子の番号。"""
    return set(os.listdir("/proc/self/fd"))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    r = tmp_path / "work"
    (r / "a" / "b").mkdir(parents=True)
    (r / "top.md").write_bytes(b"top\n")
    (r / "a" / "b" / "deep.md").write_bytes(b"deep\x00bytes")
    return r


def test_reads_a_file_directly_under_root(root: Path) -> None:
    assert file_bytes(root, "top.md") == b"top\n"


def test_reads_a_nested_file(root: Path) -> None:
    assert file_bytes(root, "a/b/deep.md") == b"deep\x00bytes"


def test_reads_an_empty_file_as_empty_bytes(root: Path) -> None:
    (root / "empty.md").write_bytes(b"")
    assert file_bytes(root, "empty.md") == b""


@pytest.mark.parametrize("rel", ["missing.md", "a/missing.md", "nope/deep.md", "a/nope/b/deep.md"])
def test_missing_file_or_parent_is_none(root: Path, rel: str) -> None:
    assert file_bytes(root, rel) is None


def test_missing_root_is_none(tmp_path: Path) -> None:
    assert file_bytes(tmp_path / "absent", "top.md") is None


def test_root_that_is_a_file_is_none(root: Path) -> None:
    assert file_bytes(root / "top.md", "x.md") is None


def test_leaf_symlink_is_none_even_inside_root(root: Path) -> None:
    (root / "link.md").symlink_to(root / "top.md")
    assert file_bytes(root, "link.md") is None


def test_parent_symlink_inside_root_is_none(root: Path) -> None:
    (root / "alias").symlink_to(root / "a")
    assert file_bytes(root, "alias/b/deep.md") is None


def test_parent_symlink_to_outside_is_none(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_bytes(b"secret")
    (root / "a" / "out").symlink_to(outside)
    assert file_bytes(root, "a/out/secret.md") is None


def test_root_itself_may_be_a_symlink(root: Path, tmp_path: Path) -> None:
    alias = tmp_path / "alias-root"
    alias.symlink_to(root)
    assert file_bytes(alias, "a/b/deep.md") == b"deep\x00bytes"


def test_parent_that_is_a_file_is_none(root: Path) -> None:
    assert file_bytes(root, "top.md/inner.md") is None


# 今は `os.fdopen` がディレクトリで `IsADirectoryError` を上げ、末尾の記述子も閉じない（docstring の「None」と違う既存の不具合）。
# I-012 は親を開く処理の共有だけなので変えない。直したらこの xfail のマークを外す。
_DIR_LEAF_RAISES = pytest.mark.xfail(
    strict=True, raises=IsADirectoryError, reason="ディレクトリの末尾は None でなく IsADirectoryError（既存の不具合）"
)


@_DIR_LEAF_RAISES
def test_directory_leaf_is_none(root: Path) -> None:
    assert file_bytes(root, "a/b") is None


def test_fifo_leaf_is_none_without_blocking(root: Path) -> None:
    os.mkfifo(root / "pipe")
    assert file_bytes(root, "pipe") is None


@pytest.mark.parametrize(
    "rel",
    [
        "top.md",
        "a/b/deep.md",
        "missing.md",
        "nope/deep.md",
        "alias/b/deep.md",
        "top.md/x",
        pytest.param("a/b", marks=_DIR_LEAF_RAISES),
        "pipe",
    ],
)
def test_does_not_leak_descriptors(root: Path, rel: str) -> None:
    (root / "alias").symlink_to(root / "a")
    os.mkfifo(root / "pipe")
    before = _open_fds()
    file_bytes(root, rel)
    assert _open_fds() <= before
