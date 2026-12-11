"""承認したバージョンと一致するかを確かめる `approved_leaf` と、中身の SHA-256 の読み出し `read_digest`（I-002 の共通化の前に今の振る舞いを固定する）。

`read_digest` を `issues_files` へ移して `open_regular_stat` の返す状態を使い、`approved_leaf` がその結果を `expected` と
比べるだけになっても、返す値・None になる場合・開いた記述子を閉じ忘れないことが変わらないことを確かめる。
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

from ndf.contracts import worker_paths
from ndf.domains.records import issues_files, issues_migrate_park, issues_quarantine

# 移した後は `issues_files` の、移す前は `issues_quarantine` の `read_digest` を確かめる
read_digest: Callable[[worker_paths.WorkDir, str], Optional[tuple[str, Any]]] = (
    getattr(issues_files, "read_digest", None) or issues_quarantine.read_digest
)

BODY = b"# approved\n\nbody\x00bytes\n"
SHA = hashlib.sha256(BODY).hexdigest()


def _open_fds() -> set[str]:
    """この処理が今開いている記述子の番号。"""
    return set(os.listdir("/proc/self/fd"))


@pytest.fixture
def wd(tmp_path: Path) -> Iterator[worker_paths.WorkDir]:
    d = tmp_path / "issues"
    d.mkdir()
    (d / "doc.md").write_bytes(BODY)
    (d / "empty.md").write_bytes(b"")
    (d / "sub").mkdir()
    os.symlink("doc.md", d / "link.md")
    os.symlink("missing.md", d / "dangling.md")
    os.mkfifo(d / "pipe")
    fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield worker_paths.WorkDir(d, fd)
    finally:
        os.close(fd)


# --- approved_leaf -------------------------------------------------------------------------------------------


def test_approved_leaf_returns_dev_ino_when_digest_matches(wd: worker_paths.WorkDir) -> None:
    st = os.stat(wd.path / "doc.md")
    assert issues_migrate_park.approved_leaf(wd, "doc.md", SHA) == (st.st_dev, st.st_ino)


def test_approved_leaf_matches_an_empty_file(wd: worker_paths.WorkDir) -> None:
    st = os.stat(wd.path / "empty.md")
    assert issues_migrate_park.approved_leaf(wd, "empty.md", hashlib.sha256(b"").hexdigest()) == (st.st_dev, st.st_ino)


def test_approved_leaf_is_none_when_digest_differs(wd: worker_paths.WorkDir) -> None:
    assert issues_migrate_park.approved_leaf(wd, "doc.md", hashlib.sha256(b"other").hexdigest()) is None


def test_approved_leaf_is_none_when_expected_is_none(wd: worker_paths.WorkDir) -> None:
    assert issues_migrate_park.approved_leaf(wd, "doc.md", None) is None


def test_approved_leaf_compares_the_digest_exactly(wd: worker_paths.WorkDir) -> None:
    assert issues_migrate_park.approved_leaf(wd, "doc.md", SHA.upper()) is None


@pytest.mark.parametrize("name", ["missing.md", "link.md", "dangling.md", "sub", "pipe"])
def test_approved_leaf_is_none_for_non_regular_or_missing(wd: worker_paths.WorkDir, name: str) -> None:
    assert issues_migrate_park.approved_leaf(wd, name, SHA) is None


def test_approved_leaf_reads_relative_to_the_directory_fd(wd: worker_paths.WorkDir, tmp_path: Path) -> None:
    """名前は `wd.fd` からの相対で開き、`wd.path` を名前で引き直さない（パスを差し替えても開いたディレクトリを読む）。"""
    st = os.stat(wd.path / "doc.md")
    moved = tmp_path / "moved"
    os.rename(wd.path, moved)
    wd.path.mkdir()
    (wd.path / "doc.md").write_bytes(b"replaced")
    assert issues_migrate_park.approved_leaf(wd, "doc.md", SHA) == (st.st_dev, st.st_ino)


@pytest.mark.parametrize("name", ["doc.md", "missing.md", "link.md", "pipe", "sub"])
@pytest.mark.parametrize("expected", [SHA, "0" * 64, None])
def test_approved_leaf_closes_its_descriptor(wd: worker_paths.WorkDir, name: str, expected: Optional[str]) -> None:
    before = _open_fds()
    issues_migrate_park.approved_leaf(wd, name, expected)
    assert _open_fds() == before


# --- read_digest ---------------------------------------------------------------------------------------------


def test_read_digest_returns_sha_and_stat_of_the_file(wd: worker_paths.WorkDir) -> None:
    got = read_digest(wd, "doc.md")
    assert got is not None
    digest, st = got
    want = os.stat(wd.path / "doc.md")
    assert digest == SHA
    assert (st.st_dev, st.st_ino, st.st_size, st.st_nlink, st.st_mode) == (
        want.st_dev,
        want.st_ino,
        want.st_size,
        want.st_nlink,
        want.st_mode,
    )


def test_read_digest_of_an_empty_file(wd: worker_paths.WorkDir) -> None:
    got = read_digest(wd, "empty.md")
    assert got is not None
    assert got[0] == hashlib.sha256(b"").hexdigest()
    assert got[1].st_size == 0


def test_read_digest_reports_hardlink_count(wd: worker_paths.WorkDir) -> None:
    os.link(wd.path / "doc.md", wd.path / "hard.md")
    got = read_digest(wd, "doc.md")
    assert got is not None
    assert got[1].st_nlink == 2


@pytest.mark.parametrize("name", ["missing.md", "link.md", "dangling.md", "sub", "pipe"])
def test_read_digest_is_none_for_non_regular_or_missing(wd: worker_paths.WorkDir, name: str) -> None:
    assert read_digest(wd, name) is None


@pytest.mark.parametrize("name", ["doc.md", "missing.md", "link.md", "pipe", "sub"])
def test_read_digest_closes_its_descriptor(wd: worker_paths.WorkDir, name: str) -> None:
    before = _open_fds()
    read_digest(wd, name)
    assert _open_fds() == before


def test_approved_leaf_agrees_with_read_digest(wd: worker_paths.WorkDir) -> None:
    """`approved_leaf` は `read_digest` の SHA-256 が `expected` と合うときだけ、その stat の（デバイス, i ノード）を返す。"""
    for name in ["doc.md", "empty.md", "missing.md", "link.md", "pipe", "sub"]:
        got = read_digest(wd, name)
        for expected in [SHA, hashlib.sha256(b"").hexdigest(), None]:
            want = None if got is None or got[0] != expected else (got[1].st_dev, got[1].st_ino)
            assert issues_migrate_park.approved_leaf(wd, name, expected) == want, (name, expected)
