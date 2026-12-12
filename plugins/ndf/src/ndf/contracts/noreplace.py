"""上書きしない名前の変更（Linux の `renameat2(RENAME_NOREPLACE)`、macOS の `renameatx_np(RENAME_EXCL)`）の呼び出しと errno の分け方。

Issue の記録の移行（`issues_migrate_moves` が名前のまま使う）と要求仕様書の移送の退避（`requirements_stash.rename_without_overwrite`）が
同じ関数（`rename_noreplace`）を使う（I-001）。使えない環境でも `link` と `unlink` やコピーには切り替えない。どの失敗でも元は動いていない。
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import functools
import os
import secrets
import sys
from collections.abc import Callable
from typing import Optional

from ndf.contracts import worker_paths

_CALLS = {"linux": ("renameat2", 1), "darwin": ("renameatx_np", 0x4)}  # RENAME_NOREPLACE・RENAME_EXCL
_EXCHANGE = 2  # Linux の RENAME_EXCHANGE と macOS の RENAME_SWAP（同じ値）
_UNSUPPORTED = (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP)


class NoReplaceUnsupported(OSError):
    """OS かファイルシステムが、上書きしない名前の変更（`RENAME_NOREPLACE`）を使えない。元は動いていない。"""


@functools.cache
def _rename_call() -> Optional[Callable[..., int]]:
    """上書きしない名前の変更の libc の関数（Linux の `renameat2`、macOS の `renameatx_np`）。無ければ None。"""
    known = _CALLS.get(sys.platform)
    if known is None:
        return None
    try:
        call = getattr(ctypes.CDLL(None, use_errno=True), known[0])
    except (OSError, AttributeError):  # noqa: NDF401 ファイル: 古い libc は関数を持たないので、未対応として扱い移す前に止まる
        return None
    call.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    call.restype = ctypes.c_int
    return call


def renameat(src_fd: int, name: str, dst_fd: int, new: str, flag: Optional[int] = None) -> int:
    """上書きしない名前の変更（`flag` を渡せばその種類）を 1 回打ち、成功なら 0、失敗なら errno を返す。関数を持たない環境は `ENOSYS`。"""
    call = _rename_call()
    if call is None:
        return errno.ENOSYS
    if call(src_fd, os.fsencode(name), dst_fd, os.fsencode(new), _CALLS[sys.platform][1] if flag is None else flag) == 0:
        return 0
    return ctypes.get_errno()


def rename_noreplace(src: worker_paths.WorkDir, name: str, dst: worker_paths.WorkDir, new: str, *, named: Optional[str] = None) -> None:
    """`src` の `name` を `dst` の `new` へ、既にある名前を上書きせずに原子的に移す。

    移し先があれば `FileExistsError`（`new` を添える）、上書きしない名前の変更を使えなければ `NoReplaceUnsupported`、
    ほかの errno（別のファイルシステムの `EXDEV` など）はその errno の `OSError`。後の 2 つには `named`（無ければ移す元の `name`）を添える。"""
    code = renameat(src.fd, name, dst.fd, new)
    if code == 0:
        return
    if code == errno.EEXIST:
        raise FileExistsError(code, os.strerror(code), new)
    if code in _UNSUPPORTED:
        raise NoReplaceUnsupported(code, os.strerror(code), name if named is None else named)
    raise OSError(code, os.strerror(code), name if named is None else named)


def swap_names(wd: worker_paths.WorkDir, name: str, other: str) -> None:
    """`wd` の直下の 2 つの名前の中身を原子的に入れ替える。どちらの名前も空かず、どちらの中身も失わない。

    使えない環境は `NoReplaceUnsupported`、ほかの失敗はその `OSError`。どの失敗でも入れ替わっていない。"""
    code = renameat(wd.fd, name, wd.fd, other, _EXCHANGE)
    if code in _UNSUPPORTED:
        raise NoReplaceUnsupported(code, "このファイルシステムでは名前を入れ替えられないので、新しいパスへ書く", other)
    if code:
        raise OSError(code, os.strerror(code), other)


def probe_file_rename(wd: worker_paths.WorkDir, prefix: str) -> bool:
    """`wd` の直下に試験専用のディレクトリ（`<prefix>-<乱数>`、所有者だけが書けるモード 0o700）を作り、その中で上書きしない
    名前の変更を試して使えるかを返す。

    使えなければ偽。移し先があれば `FileExistsError`、ほかの errno はその `OSError` で返す。消すのは、この呼び出しが作った
    試験のファイルと、空になった試験専用のディレクトリ自身（作ったときと同じ inode のときだけ）に限る。`wd` に利用者が置いた
    ファイルは、名前が重なっても消さない。試験専用のディレクトリに別の名前が残っていれば（移し先の衝突など）、ディレクトリごと
    残す。作った後に所有者だけのディレクトリだと確かめられなければ、消さずに `worker_paths.EntryUnsafe` を上げる。"""
    box = f"{prefix}-{secrets.token_hex(8)}"
    os.mkdir(box, 0o700, dir_fd=wd.fd)
    fd = os.open(box, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=wd.fd)
    try:
        owned = worker_paths._tmp_owned(box, fd)
        try:
            return _probe_inside(worker_paths.WorkDir(wd.path / box, fd))
        finally:
            _remove_empty_box(wd, fd, box, owned)
    finally:
        os.close(fd)


def _remove_empty_box(wd: worker_paths.WorkDir, fd: int, box: str, owned: os.stat_result) -> None:
    """開いた試験専用のディレクトリが空なら消す。作っていない名前が中にあれば、消さずに残す（元の例外を覆わない）。"""
    try:
        worker_paths._remove_opened_dir(wd, fd, box, owned)
    except OSError as exc:
        if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
            raise


def _probe_inside(box: worker_paths.WorkDir) -> bool:
    """試験専用のディレクトリの中で、空のファイル `a` を `b` へ上書きせずに移せるかを試す。

    終えたら、この呼び出しが作った名前だけを消す（移せたら `b`、移せなければ `a`）。移し先に元からあった `b` は消さない。"""
    os.close(os.open("a", os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=box.fd))
    ours = "a"
    try:
        rename_noreplace(box, "a", box, "b")
        ours = "b"
    except NoReplaceUnsupported:  # noqa: NDF401 ファイル: 使えないことを偽で返し、呼び手が移す前に止まる
        return False
    finally:
        with contextlib.suppress(FileNotFoundError):  # noqa: NDF402 ファイル: 消す対象が既に無ければ目的は済んでいる
            os.unlink(ours, dir_fd=box.fd)
    return True
