"""置き換える前に照らすファイルの状態 `issues_replace._leaf_state`・`_checked_leaf`（I-003 の前に今の振る舞いを固定する）。

開いた後の `fstat` のし直しをやめ、`open_regular_stat` が返す状態を使うようにしても、返す（状態, 中身）・None・False と、
置き換えが元のモードを保つこと、開いた記述子を閉じ忘れないことが変わらないことを確かめる。
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest

from ndf.domains.records import issues_replace
from ndf.domains.records.issues_files import content_sha256


def _open_fds() -> set[str]:
    """この処理が今開いている記述子の番号。"""
    return set(os.listdir("/proc/self/fd"))


@pytest.fixture
def parent(tmp_path: Path) -> Iterator[int]:
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield fd
    finally:
        os.close(fd)


def test_returns_the_state_and_content_of_the_file(tmp_path: Path, parent: int) -> None:
    path = tmp_path / "a.md"
    path.write_bytes(b"body\x00bytes")
    path.chmod(0o640)
    seen = issues_replace._leaf_state(parent, "a.md")
    assert seen is not None
    st, data = seen
    on_disk = os.lstat(path)
    assert data == b"body\x00bytes"
    assert (st.st_ino, st.st_dev, st.st_nlink, st.st_uid, st.st_size) == (
        on_disk.st_ino,
        on_disk.st_dev,
        on_disk.st_nlink,
        on_disk.st_uid,
        on_disk.st_size,
    )
    assert stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o640


def test_an_empty_file_is_empty_bytes(tmp_path: Path, parent: int) -> None:
    (tmp_path / "e.md").write_bytes(b"")
    seen = issues_replace._leaf_state(parent, "e.md")
    assert seen is not None and seen[1] == b"" and seen[0].st_size == 0


def test_a_missing_name_is_none(parent: int) -> None:
    assert issues_replace._leaf_state(parent, "missing.md") is None
    assert issues_replace._checked_leaf(parent, "missing.md") is None


def test_a_link_raises_and_is_checked_as_false(tmp_path: Path, parent: int) -> None:
    (tmp_path / "real.md").write_bytes(b"x")
    (tmp_path / "link.md").symlink_to(tmp_path / "real.md")
    with pytest.raises(OSError):
        issues_replace._leaf_state(parent, "link.md")
    assert issues_replace._checked_leaf(parent, "link.md") is False


def test_a_directory_and_a_fifo_are_checked_as_false(tmp_path: Path, parent: int) -> None:
    (tmp_path / "dir.md").mkdir()
    os.mkfifo(tmp_path / "fifo.md")
    assert issues_replace._checked_leaf(parent, "dir.md") is False
    assert issues_replace._checked_leaf(parent, "fifo.md") is False


def test_the_state_of_a_hard_linked_file_counts_both_names(tmp_path: Path, parent: int) -> None:
    (tmp_path / "a.md").write_bytes(b"x")
    os.link(tmp_path / "a.md", tmp_path / "b.md")
    seen = issues_replace._leaf_state(parent, "a.md")
    assert seen is not None and seen[0].st_nlink == 2


@pytest.mark.parametrize("name", ["a.md", "missing.md", "link.md", "dir.md"])
def test_no_descriptor_is_left_open(tmp_path: Path, parent: int, name: str) -> None:
    (tmp_path / "a.md").write_bytes(b"x")
    (tmp_path / "link.md").symlink_to(tmp_path / "a.md")
    (tmp_path / "dir.md").mkdir()
    before = _open_fds()
    issues_replace._checked_leaf(parent, name)
    assert _open_fds() == before


def test_replace_verified_keeps_the_mode_read_from_the_leaf_state(tmp_path: Path) -> None:
    path = tmp_path / "a.md"
    path.write_bytes(b"old")
    path.chmod(0o640)
    assert issues_replace.replace_verified(tmp_path, "a.md", content_sha256(b"old"), b"new")
    assert path.read_bytes() == b"new" and stat.S_IMODE(path.stat().st_mode) == 0o640


def test_replace_verified_refuses_a_link_and_different_content(tmp_path: Path) -> None:
    (tmp_path / "real.md").write_bytes(b"old")
    (tmp_path / "link.md").symlink_to(tmp_path / "real.md")
    assert not issues_replace.replace_verified(tmp_path, "link.md", content_sha256(b"old"), b"new")
    assert not issues_replace.replace_verified(tmp_path, "real.md", content_sha256(b"other"), b"new")
    assert (tmp_path / "real.md").read_bytes() == b"old"
