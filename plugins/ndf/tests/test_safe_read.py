"""通常のファイルだけを読む `ndf.safe_read`（#5233 の受け入れ条件 1・3・4・5）。

リンクをたどらない・通常のファイルだけを読む・FIFO で止まらない。FIFO は書き込む側の端を同じプロセスで先に開いて渡すので、
実時間の待ちと子のプロセスを使わない。
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from typing import Iterator

import pytest

from ndf import safe_read
from ndf.checks import child_deps

CONTENT = b"content\n"


def _open_count() -> int:
    return len(os.listdir("/dev/fd"))


@pytest.fixture
def regular(tmp_path: Path) -> Path:
    path = tmp_path / "regular"
    path.write_bytes(CONTENT)
    return path


@pytest.fixture
def fifo(tmp_path: Path) -> Iterator[Path]:
    path = tmp_path / "fifo"
    os.mkfifo(path)
    writer = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    yield path
    os.close(writer)


@pytest.fixture
def link(tmp_path: Path, regular: Path) -> Path:
    path = tmp_path / "link"
    path.symlink_to(regular)
    return path


def _read_all(fd: int) -> bytes:
    with os.fdopen(fd, "rb") as handle:
        return handle.read()


def test_5233_5_read_regular_returns_the_content_and_the_state(regular: Path) -> None:
    got = safe_read.read_regular(regular)
    assert got is not None
    data, st = got
    assert data == CONTENT
    assert stat.S_ISREG(st.st_mode) and st.st_ino == regular.stat().st_ino


def test_5233_5_read_regular_of_an_empty_file(tmp_path: Path) -> None:
    (tmp_path / "empty").write_bytes(b"")
    got = safe_read.read_regular(tmp_path / "empty")
    assert got is not None and got[0] == b""


def test_5233_5_open_regular_returns_a_readable_descriptor(regular: Path) -> None:
    assert _read_all(safe_read.open_regular(regular)) == CONTENT


def test_5233_5_a_name_is_opened_inside_dir_fd(tmp_path: Path, regular: Path) -> None:
    folder = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert _read_all(safe_read.open_regular(regular.name, dir_fd=folder)) == CONTENT
        got = safe_read.read_regular(regular.name, dir_fd=folder)
    finally:
        os.close(folder)
    assert got is not None and got[0] == CONTENT


def test_5233_5_the_returned_state_is_taken_before_reading(regular: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """返す状態は読む前のもの。呼ばれた回数でなく、記述子の読み取り位置が進んだかで `fstat` の返りを変える。"""
    real = os.fstat
    before = regular.stat().st_mtime_ns

    def changed_after_read(fd: int) -> os.stat_result:
        st = real(fd)
        if stat.S_ISREG(st.st_mode) and os.lseek(fd, 0, os.SEEK_CUR) > 0:
            return os.stat_result(tuple(st), {"st_mtime_ns": st.st_mtime_ns + 1})
        return st

    monkeypatch.setattr(os, "fstat", changed_after_read)
    got = safe_read.read_regular(regular)
    assert got is not None and got[1].st_mtime_ns == before


def test_5233_3_a_symlink_is_not_followed(link: Path) -> None:
    with pytest.raises(OSError) as raised:
        safe_read.open_regular(link)
    assert raised.value.errno == errno.ELOOP
    assert safe_read.read_regular(link) is None


def test_5233_3_follow_links_opens_the_regular_file_behind_a_link(link: Path) -> None:
    assert _read_all(safe_read.open_regular(link, follow_links=True)) == CONTENT


def test_5233_4_follow_links_still_refuses_a_fifo_behind_a_link(tmp_path: Path, fifo: Path) -> None:
    (tmp_path / "to-fifo").symlink_to(fifo)
    with pytest.raises(OSError) as raised:
        safe_read.open_regular(tmp_path / "to-fifo", follow_links=True)
    assert raised.value.errno == errno.EINVAL


@pytest.mark.parametrize("kind", ["fifo", "directory"])
def test_5233_4_a_file_that_is_not_regular_is_refused_and_closed(kind: str, tmp_path: Path, fifo: Path) -> None:
    path = fifo if kind == "fifo" else tmp_path
    before = _open_count()
    with pytest.raises(OSError) as raised:
        safe_read.open_regular(path)
    assert raised.value.errno == errno.EINVAL and raised.value.filename == str(path)
    assert safe_read.read_regular(path) is None
    assert _open_count() == before


@pytest.mark.parametrize("read", [safe_read.open_regular, safe_read.read_regular])
def test_5233_4_the_file_is_opened_without_following_or_blocking(read, regular: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []

    def refuse(path, flags, *args, **kwargs):
        seen.append(flags)
        raise PermissionError(errno.EACCES, "denied", str(path))

    monkeypatch.setattr(os, "open", refuse)
    if read is safe_read.read_regular:
        assert read(regular) is None
    else:
        with pytest.raises(PermissionError):
            read(regular)
    assert len(seen) == 1
    assert seen[0] & os.O_NOFOLLOW and seen[0] & os.O_NONBLOCK


def test_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        safe_read.open_regular(tmp_path / "missing")
    assert safe_read.read_regular(tmp_path / "missing") is None


def test_a_failed_fstat_closes_the_descriptor(regular: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(fd: int) -> os.stat_result:
        raise OSError(errno.EIO, "io")

    before = _open_count()
    # pytest も `os.fstat` を呼ぶので、差し替えは呼び出しの間だけにする
    with monkeypatch.context() as patched, pytest.raises(OSError) as raised:
        patched.setattr(os, "fstat", broken)
        safe_read.open_regular(regular)
    assert raised.value.errno == errno.EIO
    assert _open_count() == before


def test_a_failure_while_reading_returns_none_and_closes_the_descriptor(regular: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args, **kwargs):
        raise OSError(errno.EIO, "io")

    before = _open_count()
    monkeypatch.setattr(os, "fdopen", broken)
    assert safe_read.read_regular(regular) is None
    assert _open_count() == before


def test_5233_open_regular_stat_returns_the_state_it_checked(regular: Path) -> None:
    fd, st = safe_read.open_regular_stat(regular)
    assert (st.st_dev, st.st_ino) == (os.stat(regular).st_dev, os.stat(regular).st_ino)
    assert _read_all(fd) == CONTENT


def test_5233_a_failing_fstat_is_told_apart_and_closes_the_descriptor(regular: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 開けた後に状態を取れない失敗は、パスの実体の問題（リンク・通常でない）と分けて `StatError` で返す
    def broken(fd: int) -> os.stat_result:
        raise OSError(errno.EIO, "I/O")

    before = _open_count()
    monkeypatch.setattr(os, "fstat", broken)
    with pytest.raises(safe_read.StatError) as got:
        safe_read.open_regular_stat(regular)
    monkeypatch.undo()
    assert (got.value.errno, got.value.filename) == (errno.EIO, None)  # 開いたパスを足さない
    assert _open_count() == before


def _cannot_read(children: child_deps.Children, module: str) -> list[str]:
    """`packages` を持つ子のうち、自分の `needs` の閉包だけでは `module` を読めない子。追補（`+` の子）の経路は数えない。"""
    home = child_deps.owner(module, children)
    return [c.name for c in children.rows.values() if c.packages and home not in {c.name, *child_deps.closure(c.name, children)}]


def test_5233_1_every_child_with_packages_can_read_the_module() -> None:
    # `ndf check` の child-deps は実際にある import だけを調べるので、まだ読んでいない子は表の上で確かめる
    table = Path(safe_read.__file__).parent / "checks" / "children.json"
    children = child_deps.load_children(table, child_deps.CHILDREN_REL)
    assert _cannot_read(children, "ndf.safe_read") == []


def test_5233_1_a_child_reaching_the_module_only_through_its_addendum_is_found() -> None:
    # 固定の表: A は X0 を読めず、追補 A+ だけが B 経由で X0 へ届く。追補の経路は A 自身の読める範囲に数えない
    def child(name: str, packages: tuple[str, ...], needs: tuple[str, ...]) -> child_deps.Child:
        return child_deps.Child(name, packages, needs, order=1, lane="l", closed=False)

    rows = [
        child("X0", ("ndf.safe_read",), ()),
        child("B", ("ndf.b",), ("X0",)),
        child("A", ("ndf.a",), ()),
        child("A+", (), ("A", "B")),
    ]
    children = child_deps.Children({c.name: c for c in rows}, {}, child_deps.CHILDREN_REL, {})
    assert _cannot_read(children, "ndf.safe_read") == ["A"]
