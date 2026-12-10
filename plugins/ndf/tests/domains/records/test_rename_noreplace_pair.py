"""上書きしない名前の変更の 2 つのエントリポイント（`issues_migrate_moves.rename_noreplace` と `requirements_stash.rename_without_overwrite`）の
今の振る舞いを固定する（I-001 の共通化の前）。

内部の差し替え口（`_renameat2`・`_rename_call`）には頼らず、実際のファイルシステムか、`ctypes.CDLL` が返す libc を差し替えて確かめる。
"""

from __future__ import annotations

import ctypes
import errno
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf.contracts import worker_paths
from ndf.domains.records import issues_migrate_moves
from ndf.progress import requirements_stash

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="renameat2 を持つ Linux の振る舞いを固定する")

Rename = Callable[[worker_paths.WorkDir, str, worker_paths.WorkDir, str], None]
MOVES: dict[str, Rename] = {
    "rename_noreplace": issues_migrate_moves.rename_noreplace,
    "rename_without_overwrite": requirements_stash.rename_without_overwrite,
}
UNSUPPORTED = {
    "rename_noreplace": issues_migrate_moves.NoReplaceUnsupported,
    "rename_without_overwrite": requirements_stash.NoAtomicRename,
}
UNSUPPORTED_CODES = ["ENOSYS", "EINVAL", "ENOTSUP", "EOPNOTSUPP"]


def _clear_rename_caches() -> None:
    """libc の関数を覚えておく `functools.cache` を、ndf のモジュールから探して捨てる（共通化の後の保存先にも追従する）。"""
    for name, module in list(sys.modules.items()):
        if not name.startswith("ndf"):
            continue
        for attr in list(vars(module).values()):
            if callable(getattr(attr, "cache_clear", None)) and "rename" in getattr(attr, "__name__", "").lower():
                attr.cache_clear()


@pytest.fixture
def fake_libc(monkeypatch: pytest.MonkeyPatch):
    """`ctypes.CDLL` を、`renameat2` が `code` の errno で失敗する（`code` が None なら関数を持たない）libc に差し替える。"""

    def install(code: Optional[int]) -> list[tuple[Any, ...]]:
        calls: list[tuple[Any, ...]] = []

        def renameat2(*args: Any) -> int:
            calls.append(args)
            ctypes.set_errno(code or 0)
            return -1

        class FakeLib:
            def __init__(self, *_a: Any, **_k: Any) -> None:
                if code is not None:
                    self.renameat2 = renameat2

        monkeypatch.setattr(ctypes, "CDLL", FakeLib)
        _clear_rename_caches()
        return calls

    yield install
    monkeypatch.undo()
    _clear_rename_caches()


@pytest.fixture
def two_dirs(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "dst").mkdir()
    with worker_paths.open_resolved(tmp_path / "src") as src, worker_paths.open_resolved(tmp_path / "dst") as dst:
        yield tmp_path / "src", src, tmp_path / "dst", dst


# --- 実際のファイルシステム ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("which", MOVES)
def test_moves_a_file_between_directories(two_dirs, which: str) -> None:
    src_path, src, dst_path, dst = two_dirs
    (src_path / "a").write_bytes(b"A")
    assert MOVES[which](src, "a", dst, "b") is None
    assert not (src_path / "a").exists() and (dst_path / "b").read_bytes() == b"A"


@pytest.mark.parametrize("which", MOVES)
def test_moves_a_directory_with_its_contents(two_dirs, which: str) -> None:
    src_path, src, dst_path, dst = two_dirs
    (src_path / "d").mkdir()
    (src_path / "d" / "f").write_bytes(b"F")
    MOVES[which](src, "d", dst, "e")
    assert not (src_path / "d").exists() and (dst_path / "e" / "f").read_bytes() == b"F"


@pytest.mark.parametrize("which", MOVES)
@pytest.mark.parametrize("occupant", ["file", "empty_dir"])
def test_an_existing_target_is_file_exists_error_naming_the_target(two_dirs, which: str, occupant: str) -> None:
    src_path, src, dst_path, dst = two_dirs
    (src_path / "a").write_bytes(b"A")
    if occupant == "file":
        (dst_path / "b").write_bytes(b"B")
    else:
        (dst_path / "b").mkdir()
    with pytest.raises(FileExistsError) as exc:
        MOVES[which](src, "a", dst, "b")
    assert (exc.value.errno, exc.value.filename, exc.value.strerror) == (errno.EEXIST, "b", os.strerror(errno.EEXIST))
    assert (src_path / "a").read_bytes() == b"A"
    assert (dst_path / "b").read_bytes() == b"B" if occupant == "file" else (dst_path / "b").is_dir()


@pytest.mark.parametrize(("which", "named"), [("rename_noreplace", "a"), ("rename_without_overwrite", "b")])
def test_a_missing_source_is_a_plain_os_error(two_dirs, which: str, named: str) -> None:
    """ほかの errno は `OSError` のまま返す。添える名前は rename_noreplace が移す元、rename_without_overwrite が移し先。"""
    _, src, dst_path, dst = two_dirs
    with pytest.raises(OSError) as exc:
        MOVES[which](src, "a", dst, "b")
    assert type(exc.value) is FileNotFoundError  # OSError(ENOENT) は FileNotFoundError として作られる
    assert (exc.value.errno, exc.value.filename, exc.value.strerror) == (errno.ENOENT, named, os.strerror(errno.ENOENT))
    assert not isinstance(exc.value, UNSUPPORTED["rename_noreplace"]) and not (dst_path / "b").exists()


@pytest.mark.parametrize("which", MOVES)
def test_names_are_taken_as_is_and_non_ascii_names_work(two_dirs, which: str) -> None:
    src_path, src, dst_path, dst = two_dirs
    (src_path / "計画.md").write_bytes(b"P")
    MOVES[which](src, "計画.md", dst, "移した.md")
    assert (dst_path / "移した.md").read_bytes() == b"P"


# --- libc が返す errno の分け方 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("code", UNSUPPORTED_CODES)
def test_noreplace_unsupported_codes_raise_noreplace_unsupported(two_dirs, fake_libc, code: str) -> None:
    src_path, src, _, dst = two_dirs
    (src_path / "a").write_bytes(b"A")
    calls = fake_libc(getattr(errno, code))
    with pytest.raises(issues_migrate_moves.NoReplaceUnsupported) as exc:
        issues_migrate_moves.rename_noreplace(src, "a", dst, "b")
    assert isinstance(exc.value, OSError)
    assert (exc.value.errno, exc.value.filename, exc.value.strerror) == (getattr(errno, code), "a", os.strerror(getattr(errno, code)))
    assert calls == [(src.fd, b"a", dst.fd, b"b", 0x1)]  # RENAME_NOREPLACE を 1 回だけ。ほかの手段へ切り替えない
    assert (src_path / "a").read_bytes() == b"A"


@pytest.mark.parametrize("code", UNSUPPORTED_CODES)
def test_without_overwrite_unsupported_codes_raise_no_atomic_rename(two_dirs, fake_libc, code: str) -> None:
    src_path, src, _, dst = two_dirs
    (src_path / "a").write_bytes(b"A")
    calls = fake_libc(getattr(errno, code))
    with pytest.raises(requirements_stash.NoAtomicRename) as exc:
        requirements_stash.rename_without_overwrite(src, "a", dst, "b")
    assert not isinstance(exc.value, OSError) and exc.value.args == ()
    assert calls == [(src.fd, b"a", dst.fd, b"b", 0x1)]
    assert (src_path / "a").read_bytes() == b"A"


def test_a_libc_without_renameat2_is_unsupported_in_both(two_dirs, fake_libc) -> None:
    src_path, src, _, dst = two_dirs
    (src_path / "a").write_bytes(b"A")
    fake_libc(None)
    with pytest.raises(issues_migrate_moves.NoReplaceUnsupported) as exc:
        issues_migrate_moves.rename_noreplace(src, "a", dst, "b")
    assert (exc.value.errno, exc.value.filename) == (errno.ENOSYS, "a")
    with pytest.raises(requirements_stash.NoAtomicRename):
        requirements_stash.rename_without_overwrite(src, "a", dst, "b")
    assert (src_path / "a").read_bytes() == b"A"


@pytest.mark.parametrize("which", MOVES)
def test_eexist_from_libc_is_file_exists_error_naming_the_target(two_dirs, fake_libc, which: str) -> None:
    _, src, _, dst = two_dirs
    fake_libc(errno.EEXIST)
    with pytest.raises(FileExistsError) as exc:
        MOVES[which](src, "a", dst, "b")
    assert (exc.value.errno, exc.value.filename) == (errno.EEXIST, "b")  # EEXIST はどちらも移し先の名前を添える


@pytest.mark.parametrize("code", ["EXDEV", "EPERM", "EACCES", "ENOSPC", "EBUSY"])
@pytest.mark.parametrize(("which", "named"), [("rename_noreplace", "a"), ("rename_without_overwrite", "b")])
def test_other_codes_are_os_errors_with_that_errno(two_dirs, fake_libc, which: str, named: str, code: str) -> None:
    """別のファイルシステム（EXDEV）などはコピーへ切り替えず、その errno の `OSError` で返す。未対応の例外にはしない。"""
    src_path, src, _, dst = two_dirs
    (src_path / "a").write_bytes(b"A")
    fake_libc(getattr(errno, code))
    with pytest.raises(OSError) as exc:
        MOVES[which](src, "a", dst, "b")
    assert (exc.value.errno, exc.value.filename, exc.value.strerror) == (getattr(errno, code), named, os.strerror(getattr(errno, code)))
    assert not isinstance(exc.value, (FileExistsError, issues_migrate_moves.NoReplaceUnsupported))
    assert (src_path / "a").read_bytes() == b"A"
