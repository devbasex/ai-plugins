"""用語集のファイルのアクセス権と、リンクをたどらない読み込み（#2884）。

OS ごとの違い（Linux・macOS の ACL、Windows の DACL、ディレクトリの開き方）を知るのはこのモジュールだけである。どの関数も、
そろえられない・確かめられないときは `OSError` で止まる。
"""

from __future__ import annotations

import contextlib
import errno
import os
import re
import secrets
import stat
import struct
import sys
from pathlib import Path
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.contracts.worker_paths import ACL_ACCESS

CREATE_FLAGS = os.O_CREAT | os.O_EXCL | os.O_WRONLY


def open_restricted(path: Path) -> int:
    """作った時点から作成者だけが開ける新しいファイルを開く。macOS では ACL を外したディレクトリの中で呼ぶ。"""
    if sys.platform == "win32":
        return _open_restricted_windows(path)
    # Linux は既定の ACL を引き継いでも、0600 のグループのビットが mask になり、ほかの利用者の許可が効かない
    return os.open(path, CREATE_FLAGS, 0o600)


def read_beneath(root: Path, rel: str) -> bytes:
    """`root` の下の通常ファイルを 1 つ読む。`read_dir_beneath` に 1 つの名前を渡すのと同じ。"""
    *parents, name = Path(rel).parts
    return read_dir_beneath(root, "/".join(parents), [name])[0]


def read_dir_beneath(root: Path, rel_dir: str, names: Sequence[str]) -> list[bytes]:
    """`root` の下のディレクトリ `rel_dir` の中の通常ファイル `names` を、この順に読む。

    途中のディレクトリもファイルもリンクなら、中身を読まずに `OSError`（`ELOOP` か `ENOTDIR`）。パスを調べてから開き直すと、
    その間に差し替えられたリンクをたどるので、開いた実体そのものを確かめて、そこから読む。親のディレクトリは、同じ
    ディレクトリのファイルの間で 1 度だけ開く。
    """
    parts = [p for p in Path(rel_dir).parts if p not in ("", ".")]
    if sys.platform == "win32":
        return _read_dir_beneath_windows(root, parts, names)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return [_read_at(fd, name) for name in names]
    finally:
        os.close(fd)


def _read_at(dfd: int, name: str) -> bytes:
    # O_NONBLOCK: 名前付きパイプに差し替わっていても、書き手を待って止まらない
    opened = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY, dir_fd=dfd)
    with os.fdopen(opened, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise OSError(errno.ELOOP, "通常ファイルでない", name)
        return f.read()


def _read_dir_beneath_windows(root: Path, parts: Sequence[str], names: Sequence[str]) -> list[bytes]:
    """Windows: 親から順に、リンクをたどらずに開いて名前を置き換える再解析ポイントでないと確かめ、確かめたハンドルから読む。

    開いたハンドルは `FILE_SHARE_DELETE` を許さないので、持っている間は誰も途中の名前を消したり変えたりできない。
    親のハンドルは、`names` をすべて読み終えるまで持ち続ける。
    """
    k32 = _win_kernel32()
    handles: list[int] = []
    try:
        current = str(root)
        for part in parts:
            current = os.path.join(current, part)
            handles.append(_win_checked(k32, current, _FILE_READ_ATTRIBUTES, directory=True))
        out = []
        for name in names:
            handle = _win_checked(k32, os.path.join(current, name), _GENERIC_READ, directory=False)
            with os.fdopen(_fd_from_handle(handle), "rb") as f:
                out.append(f.read())
        return out
    finally:
        for handle in handles:
            k32.CloseHandle(handle)


def _win_checked(k32: Any, path: str, desired: int, directory: bool) -> int:
    """Windows: リンクをたどらずに開き、名前を置き換える再解析ポイントでなく、ディレクトリかどうかが `directory` と合うハンドル。"""
    handle = _win_open(k32, path, desired)
    try:
        info = _win_info(k32, handle)
        if info.tag & _NAME_SURROGATE or bool(info.attrs & _ATTR_DIRECTORY) is not directory:
            raise OSError(errno.ELOOP, "リンクか、種類の違うもの", path)
    except BaseException:
        k32.CloseHandle(handle)
        raise
    return handle


_GENERIC_READ = 0x80000000
_FILE_READ_ATTRIBUTES = 0x80
_DELETE = 0x10000
_ATTR_DIRECTORY = 0x10
_ATTR_REPARSE_POINT = 0x400
_NAME_SURROGATE = 0x20000000  # 再解析ポイントのタグの IsReparseTagNameSurrogate（リンク・ジャンクション）


def _win_kernel32() -> Any:
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    ptr, ulong = ctypes.c_void_p, ctypes.c_ulong
    k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ulong, ulong, ptr, ulong, ulong, ptr]
    k32.CreateFileW.restype = ptr
    k32.CloseHandle.argtypes = [ptr]
    k32.GetFileInformationByHandle.argtypes = [ptr, ptr]
    k32.GetFileInformationByHandleEx.argtypes = [ptr, ctypes.c_int, ptr, ulong]
    k32.SetFileInformationByHandle.argtypes = [ptr, ctypes.c_int, ptr, ulong]
    return k32


def _win_open(k32: Any, path: str, desired: int) -> int:
    """Windows: リンクをたどらずに開く（`FILE_FLAG_OPEN_REPARSE_POINT`）。ほかには読み書きの共有だけを許す。開けなければ `OSError`。"""
    import ctypes

    # 読み書きの共有・OPEN_EXISTING・FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS（ディレクトリも開ける）
    handle = k32.CreateFileW(path, desired, 0x1 | 0x2, None, 3, 0x00200000 | 0x02000000, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    return int(handle)


class WinInfo(NamedTuple):
    """Windows のハンドルの属性と、実体を見分ける値。"""

    attrs: int
    volume: int
    file_id: int
    created: int
    tag: int


def _win_info(k32: Any, handle: int) -> WinInfo:
    """Windows: ハンドルの属性と、実体を見分ける値（ボリューム・ファイル ID・作成時刻）、再解析ポイントのタグ。

    ファイル ID は、ReFS でも一意な 128 ビットの値（`FILE_ID_INFO`）を使い、取れなければ 64 ビットの値を使う。FAT 系は
    ファイル ID を再利用するので、作成時刻も合わせて比べる。
    """
    import ctypes

    info = (ctypes.c_ulong * 13)()  # BY_HANDLE_FILE_INFORMATION（DWORD 13 個）
    if not k32.GetFileInformationByHandle(handle, info):
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    volume, file_id = info[7], (info[11] << 32) | info[12]
    wide = (ctypes.c_ubyte * 24)()  # FILE_ID_INFO（ボリュームのシリアル番号 8 バイトと、ファイル ID 16 バイト）
    if k32.GetFileInformationByHandleEx(handle, 18, wide, ctypes.sizeof(wide)):
        volume, file_id = int.from_bytes(bytes(wide[:8]), "little"), int.from_bytes(bytes(wide[8:]), "little")
    attrs, tag = info[0], 0
    if attrs & _ATTR_REPARSE_POINT:
        tags = (ctypes.c_ulong * 2)()  # FILE_ATTRIBUTE_TAG_INFO
        if not k32.GetFileInformationByHandleEx(handle, 9, tags, ctypes.sizeof(tags)):
            raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
        tag = tags[1]
    return WinInfo(attrs, volume, file_id, (info[2] << 32) | info[1], tag)


def _fd_from_handle(handle: int) -> int:
    import msvcrt

    return msvcrt.open_osfhandle(handle, os.O_RDONLY)  # type: ignore[attr-defined]


def _handle_of(fd: int) -> int:
    import msvcrt

    return msvcrt.get_osfhandle(fd)  # type: ignore[attr-defined]


def entry_identity(fd: int) -> dict[str, Any]:
    """開いた実体を見分ける値（ボリューム・番号・作成時刻・所有者）。片付けの前に、同じ実体かをこれで確かめる。

    作成時刻（`birth`）は、番号が再利用された別の実体と見分けるための値で、得られなければ `None` になる。
    """
    if sys.platform == "win32":
        info = _win_info(_win_kernel32(), _handle_of(fd))
        return {"dev": info.volume, "ino": info.file_id, "birth": info.created, "uid": None}
    st = os.fstat(fd)
    return {"dev": st.st_dev, "ino": st.st_ino, "birth": _birth(st, fd, "", _AT_EMPTY_PATH), "uid": st.st_uid}


def identity_at(dfd: int, name: str) -> Optional[dict[str, Any]]:
    """POSIX: `dfd` の中の `name` を、リンクをたどらず、開かずに調べた値（`entry_identity` と同じ形）と、種類。無ければ `None`。

    開かないので、読む権限の無い一時ファイルも調べられる。そのほかの理由で調べられなければ `OSError`。
    """
    try:
        st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    return {
        "dev": st.st_dev,
        "ino": st.st_ino,
        "birth": _birth(st, dfd, name, _AT_SYMLINK_NOFOLLOW),
        "uid": st.st_uid,
        "mode": st.st_mode,
    }


_AT_EMPTY_PATH = 0x1000
_AT_SYMLINK_NOFOLLOW = 0x100


def _birth(st: os.stat_result, dfd: int, name: str, flags: int) -> Optional[int]:
    """作成時刻（ナノ秒）。macOS は `st_birthtime`、Linux は `statx` の `stx_btime`。持たないファイルシステムでは `None`。"""
    if sys.platform == "darwin":
        birth = getattr(st, "st_birthtime", None)
        return None if birth is None else round(birth * 1_000_000_000)
    if not sys.platform.startswith("linux"):
        return None
    return _statx_btime(dfd, name, flags)


def _statx_btime(dfd: int, name: str, flags: int) -> Optional[int]:
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    statx = getattr(libc, "statx", None)
    if statx is None:
        return None
    buf = ctypes.create_string_buffer(256)  # struct statx
    if statx(ctypes.c_int(dfd), ctypes.c_char_p(os.fsencode(name)), ctypes.c_int(flags), ctypes.c_uint(0x800), buf) != 0:
        return None  # STATX_BTIME を求めて失敗した
    mask, sec, nsec = struct.unpack_from("I", buf.raw, 0)[0], *struct.unpack_from("qI", buf.raw, 80)
    return sec * 1_000_000_000 + nsec if mask & 0x800 else None


def check_windows(path: Path, ident: Optional[Mapping[str, Any]], delete: bool) -> str:
    """Windows: `path` を調べ、`gone`（無い・記録と違う実体）・`ours`（記録した実体）・`unknown`（確かめられない）を返す。

    リンクをたどらずに開き、ボリューム・ファイル ID・作成時刻が `ident` と一致すれば `ours`。`delete` なら、確かめた
    ハンドルのまま消す（消せなければ `unknown`）。`ident` が `None`（作成を記録できなかった）なら `unknown` で、消さない。
    """
    import ctypes

    k32 = _win_kernel32()
    try:
        handle = _win_open(k32, str(path), (_DELETE if delete else 0) | _FILE_READ_ATTRIBUTES)
    except FileNotFoundError:
        return "gone"
    except OSError:  # noqa: NDF401 ファイル: 開けないものは確かめられないので消さない
        return "unknown"
    try:
        info = _win_info(k32, handle)
        if info.attrs & (_ATTR_DIRECTORY | _ATTR_REPARSE_POINT):
            return "gone"
        if ident is None:
            return "unknown"
        if (info.volume, info.file_id, info.created) != (ident["dev"], ident["ino"], ident["birth"]):
            return "gone"
        if not delete:
            return "ours"
        flag = ctypes.c_ubyte(1)  # FILE_DISPOSITION_INFO.DeleteFile
        return "gone" if k32.SetFileInformationByHandle(handle, 4, ctypes.byref(flag), 1) else "unknown"
    finally:
        k32.CloseHandle(handle)


def others_can_rename(dfd: int) -> bool:
    """POSIX: 実行中の利用者と root のほかに、ディレクトリ `dfd` の中の名前を変えたり消したりできる人がいうるか。

    所有者が自分か root で、グループとその他に書き込みのビットが無い（Linux の ACL の mask も書き込みを許さない）か、
    sticky ビットが立っていれば、ほかの利用者は自分のファイルの名前を差し替えられない。macOS は ACL があれば、いうるとみなす。
    """
    st = os.fstat(dfd)
    if st.st_uid not in (os.getuid(), 0):
        return True
    if stat.S_IMODE(st.st_mode) & 0o022 and not st.st_mode & stat.S_ISVTX:
        return True
    return sys.platform == "darwin" and _has_acl_darwin(dfd)


def make_private_dir(path: Path) -> None:
    """作成者だけが書けるディレクトリ `path` を、ほかの利用者が開けない状態で用意する。既にあれば何もしない。

    macOS は、引き継いだ ACL をモードビットで抑えられず、`mkdir` と ACL を外す操作が別になる。そこで、隣に乱数の名前で作って
    ACL を外してから `path` へ名前を変える。ほかの書き込みが、ACL を外す前の `path` を使い始めないためである。
    """
    if sys.platform == "win32":
        with contextlib.suppress(FileExistsError):
            _mkdir_private_windows(path)
        return
    if sys.platform != "darwin":
        with contextlib.suppress(FileExistsError):
            os.mkdir(path, 0o700)
        return
    if os.path.lexists(path):
        return
    staging = path.with_name(f".{path.name}-{secrets.token_hex(16)}")
    os.mkdir(staging, 0o700)
    try:
        set_acl_darwin(staging, None)
        os.rename(staging, path)  # 既に中身のある `path` があれば失敗し、それを使う
    except OSError:
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 自分が作った空のディレクトリだけを消す
            os.rmdir(staging)
        if not os.path.isdir(path):
            raise


def open_private_dir(path: Path) -> Optional[int]:
    """`path` のディレクトリをリンクをたどらずに開き、作成者だけが書けると確かめた記述子を返す。確かめられなければ `None`。

    確かめた記述子の中にファイルを作れば、確かめた後に名前を差し替えられても、ほかの利用者の書けるディレクトリには作らない。
    Windows は記述子でディレクトリを開けないので、パスで確かめて `None` でない値（-1）を返す。
    """
    if sys.platform == "win32":
        return -1 if is_private_dir(path) else None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:  # noqa: NDF401 ファイル: 開けないディレクトリは確かめられない
        return None
    try:
        if _is_private_fd(fd):
            return fd
    except OSError:  # noqa: NDF401 ファイル: 確かめられないディレクトリは作成者だけのものとみなさない
        pass
    os.close(fd)
    return None


def is_private_dir(path: Path) -> bool:
    """`path` が作成者だけが書けるディレクトリか。確かめられなければ False（中のファイルを、ほかの利用者が書き換えられた恐れがある）。"""
    try:
        if sys.platform == "win32":
            return _is_private_windows(path)
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            return _is_private_fd(fd)
        finally:
            os.close(fd)
    except OSError:  # noqa: NDF401 ファイル: 確かめられないディレクトリは作成者だけのものとみなさない
        return False


def _is_private_fd(fd: int) -> bool:
    st = os.fstat(fd)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) & 0o077:
        return False
    # Linux の ACL は、グループのビットが 0 なら mask も 0 で、ほかの利用者の許可が効かない
    return not (sys.platform == "darwin" and _has_acl_darwin(fd))


def _has_acl_darwin(fd: int) -> bool:
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    libc.acl_get_fd_np.restype = ctypes.c_void_p
    acl = libc.acl_get_fd_np(fd, 0x100)  # ACL_TYPE_EXTENDED
    if not acl:
        if ctypes.get_errno() == errno.ENOENT:
            return False
        raise OSError(ctypes.get_errno(), "ACL を読めない")
    try:
        entry = ctypes.c_void_p()
        libc.acl_get_entry.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
        return bool(libc.acl_get_entry(ctypes.c_void_p(acl), 0, ctypes.byref(entry)) == 0)  # ACL_FIRST_ENTRY
    finally:
        libc.acl_free.argtypes = [ctypes.c_void_p]
        libc.acl_free(ctypes.c_void_p(acl))


def match_access(src: Path, dst: Path, old: os.stat_result) -> None:
    """元のファイルの所有者・グループ・ACL・モードビットを一時ファイルへそろえる。そろえられなければ `OSError`。"""
    if hasattr(os, "chown") and (old.st_uid, old.st_gid) != (os.stat(dst).st_uid, os.stat(dst).st_gid):
        os.chown(dst, old.st_uid, old.st_gid)
    copy_access(src, dst)
    os.chmod(dst, stat.S_IMODE(old.st_mode))


def copy_access(src: Path, dst: Path) -> None:
    """元のファイルの ACL（Windows は所有者とグループも）を一時ファイルへ写す。元に ACL が無ければ引き継いだ ACL を外す。"""
    if sys.platform == "win32":
        _copy_access_windows(src, dst)
    elif sys.platform == "darwin":
        set_acl_darwin(dst, src)
    else:
        _copy_access_linux(src, dst)


def _acl_linux(path: Path) -> Optional[bytes]:
    try:
        return os.getxattr(path, ACL_ACCESS)
    except OSError as exc:
        if exc.errno in (errno.ENODATA, errno.ENOTSUP):
            return None
        raise


def _copy_access_linux(src: Path, dst: Path) -> None:
    want = _acl_linux(src)
    if want is not None:
        os.setxattr(dst, ACL_ACCESS, want)
    elif _acl_linux(dst) is not None:
        os.removexattr(dst, ACL_ACCESS)
    if _acl_linux(dst) != want:
        raise OSError(errno.EIO, f"ACL を写せなかった: {dst}")


def set_acl_darwin(dst: Path, src: Optional[Path]) -> None:
    """macOS: `src` の ACL を `dst` へ設定する。`src` が `None`、または ACL が無ければ空の ACL にする。"""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    for fn in (libc.acl_get_file, libc.acl_init):
        fn.restype = ctypes.c_void_p
    acl = None
    if src is not None:
        acl = libc.acl_get_file(os.fsencode(src), 0x100)  # ACL_TYPE_EXTENDED
        if not acl and ctypes.get_errno() != errno.ENOENT:
            raise OSError(ctypes.get_errno(), f"ACL を読めない: {src}")
    if not acl:
        acl = libc.acl_init(0)
    try:
        libc.acl_set_file.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]
        if libc.acl_set_file(os.fsencode(dst), 0x100, acl) != 0:
            raise OSError(ctypes.get_errno(), f"ACL を設定できない: {dst}")
    finally:
        libc.acl_free.argtypes = [ctypes.c_void_p]
        libc.acl_free(acl)


_SE_FILE_OBJECT = 1
_OWNER_GROUP_DACL = 0x1 | 0x2 | 0x4
_PROTECTED_DACL = 0x80000000
_UNPROTECTED_DACL = 0x20000000
_SE_DACL_PROTECTED = 0x1000


def _win_check(rc: int, what: str) -> None:
    if rc:
        raise OSError(None, what, None, rc)


def _access_sddl(adv: Any, k32: Any, sd: Any, parts: int = _OWNER_GROUP_DACL) -> str:
    """セキュリティ記述子の所有者・グループ・DACL を、比べられる文字列にする。"""
    import ctypes

    text = ctypes.c_wchar_p()
    if not adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, parts, ctypes.byref(text), None):
        raise OSError(errno.EIO, "アクセス権を文字列にできない")
    try:
        if not text.value:
            raise OSError(errno.EIO, "アクセス権を文字列にできない")
        return _comparable_sddl(text.value)
    finally:
        k32.LocalFree(text)


def _comparable_sddl(sddl: str) -> str:
    """DACL のフラグから、継承の計算の経緯だけを表す AR・AI を除く。継承を止める P と、各エントリの継承のフラグは残す。"""
    return re.sub(r"D:([A-Z_]*)", lambda m: "D:" + m.group(1).replace("AR", "").replace("AI", ""), sddl, count=1)


def _copy_access_windows(src: Path, dst: Path) -> None:
    """Windows: 元のファイルの DACL・継承を止めているか・所有者・グループを一時ファイルへ写し、読み戻して確かめる。

    継承を止めていない DACL は、設定すると今の親から継承し直される。元と違う結果になれば `OSError` で止まる。
    """
    import ctypes

    adv = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    owner, group, dacl, sd = (ctypes.c_void_p() for _ in range(4))

    def load(path: Path) -> None:
        refs = [ctypes.byref(v) for v in (owner, group, dacl)]
        _win_check(
            adv.GetNamedSecurityInfoW(str(path), _SE_FILE_OBJECT, _OWNER_GROUP_DACL, *refs, None, ctypes.byref(sd)),
            f"アクセス権を読めない: {path}",
        )

    load(src)
    try:
        want = _access_sddl(adv, k32, sd)
        control, revision = ctypes.c_ushort(), ctypes.c_ulong()
        if not adv.GetSecurityDescriptorControl(sd, ctypes.byref(control), ctypes.byref(revision)):
            raise OSError(errno.EIO, f"継承を止めているかを読めない: {src}")
        flag = _PROTECTED_DACL if control.value & _SE_DACL_PROTECTED else _UNPROTECTED_DACL
        _win_check(
            adv.SetNamedSecurityInfoW(str(dst), _SE_FILE_OBJECT, _OWNER_GROUP_DACL | flag, owner, group, dacl, None),
            f"アクセス権を設定できない: {dst}",
        )
    finally:
        k32.LocalFree(sd)
    load(dst)
    try:
        if _access_sddl(adv, k32, sd) != want:
            raise OSError(errno.EIO, f"アクセス権が元のファイルと同じにならない: {src}")
    finally:
        k32.LocalFree(sd)


def _owner_only_sddl(sid: str, inherit: str = "") -> str:
    """作成者だけに読み書きを許し、継承を止める DACL。ディレクトリでは `inherit="OICI"` で中に作るものへ引き継がせる。"""
    return f"D:P(A;{inherit};FA;;;{sid})"


def _owner_only_descriptor(adv: Any, k32: Any, inherit: str = "") -> Any:
    """Windows: 作成者（今のプロセスのトークンの利用者）だけに読み書きを許し、継承を止めるセキュリティ記述子。`LocalFree` で放す。"""
    import ctypes

    sd = ctypes.c_void_p()
    if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        _owner_only_sddl(_current_sid(adv, k32), inherit), 1, ctypes.byref(sd), None
    ):
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    return sd


def _current_sid(adv: Any, k32: Any) -> str:
    """Windows: 今のプロセスのトークンの利用者の SID の文字列。"""
    import ctypes

    k32.GetCurrentProcess.restype = ctypes.c_void_p
    adv.OpenProcessToken.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p)]
    adv.GetTokenInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    token = ctypes.c_void_p()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x8, ctypes.byref(token)):  # TOKEN_QUERY
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    try:
        size = ctypes.c_ulong()
        adv.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser。必要な大きさを得る
        buf = ctypes.create_string_buffer(size.value)
        if not adv.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
        sid_text = ctypes.c_wchar_p()
        if not adv.ConvertSidToStringSidW(ctypes.c_void_p.from_buffer_copy(buf), ctypes.byref(sid_text)):
            raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
        try:
            return str(sid_text.value)
        finally:
            k32.LocalFree(sid_text)
    finally:
        k32.CloseHandle(token)


def _mkdir_private_windows(path: Path) -> None:
    """Windows: 作成者だけの DACL（中に作るものへ引き継ぐ）を渡して、ディレクトリを作る時から作成者だけにする。"""
    import ctypes

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("descriptor", ctypes.c_void_p), ("inherit", ctypes.c_int)]

    adv = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    sd = _owner_only_descriptor(adv, k32, "OICI")
    try:
        attrs = SecurityAttributes(ctypes.sizeof(SecurityAttributes), sd.value, 0)
        if not k32.CreateDirectoryW(str(path), ctypes.byref(attrs)):
            error = ctypes.get_last_error()  # type: ignore[attr-defined]
            if error == 183:  # ERROR_ALREADY_EXISTS
                raise FileExistsError(errno.EEXIST, "既にある", str(path))
            raise ctypes.WinError(error)  # type: ignore[attr-defined]
    finally:
        k32.LocalFree(sd)


def _is_private_windows(path: Path) -> bool:
    """Windows: 所有者が作成者（か Administrators）で、DACL が作成者だけのもの（継承を止め、中へ引き継ぐ）か。"""
    import ctypes

    adv = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    sid = _current_sid(adv, k32)
    owner, dacl, sd = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    _win_check(
        adv.GetNamedSecurityInfoW(
            str(path), _SE_FILE_OBJECT, 0x1 | 0x4, ctypes.byref(owner), None, ctypes.byref(dacl), None, ctypes.byref(sd)
        ),
        f"アクセス権を読めない: {path}",
    )
    try:
        text = _access_sddl(adv, k32, sd, 0x1 | 0x4)
    finally:
        k32.LocalFree(sd)
    return text in (f"O:{sid}{_owner_only_sddl(sid, 'OICI')}", f"O:BA{_owner_only_sddl(sid, 'OICI')}")


def _descriptor_dacl(adv: Any, sd: Any) -> Any:
    """記述子の DACL。取り出せなければ `OSError`（NULL の DACL を設定すると全員に許すことになる）。"""
    import ctypes

    dacl, present, defaulted = ctypes.c_void_p(), ctypes.c_int(), ctypes.c_int()
    ok = adv.GetSecurityDescriptorDacl(sd, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted))
    if not ok or not present.value or not dacl.value:
        raise OSError(errno.EIO, "作成者だけの DACL を取り出せない")
    return dacl


def _make_private_windows(path: Path) -> None:
    """Windows: DACL を作成者だけに読み書きを許すものに替え、継承を止める。"""
    import ctypes

    adv = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    sd = _owner_only_descriptor(adv, k32)
    try:
        _win_check(
            adv.SetNamedSecurityInfoW(str(path), _SE_FILE_OBJECT, 0x4 | _PROTECTED_DACL, None, None, _descriptor_dacl(adv, sd), None),
            f"アクセス権を設定できない: {path}",
        )
    finally:
        k32.LocalFree(sd)


def _open_restricted_windows(tmp: Path) -> int:
    """Windows: 作成者だけの DACL を付けて新しいファイルを作る（`os.open` は親の DACL を引き継ぐ）。"""
    import ctypes
    import msvcrt

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("descriptor", ctypes.c_void_p), ("inherit", ctypes.c_int)]

    adv = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    ulong, ptr = ctypes.c_ulong, ctypes.c_void_p
    k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ulong, ulong, ctypes.POINTER(SecurityAttributes), ulong, ulong, ptr]
    k32.CreateFileW.restype = ptr
    k32.CloseHandle.argtypes = [ptr]
    sd = _owner_only_descriptor(adv, k32)
    try:
        _descriptor_dacl(adv, sd)
        attrs = SecurityAttributes(ctypes.sizeof(SecurityAttributes), sd.value, 0)
        # GENERIC_WRITE・読み書きの共有（`os.open` と同じ）・CREATE_NEW・FILE_ATTRIBUTE_NORMAL
        handle = k32.CreateFileW(str(tmp), 0x40000000, 0x1 | 0x2, ctypes.byref(attrs), 1, 0x80, None)
        if handle is None or handle == ptr(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    finally:
        k32.LocalFree(sd)
    try:
        return msvcrt.open_osfhandle(handle, os.O_WRONLY)  # type: ignore[attr-defined]
    except BaseException:
        k32.CloseHandle(handle)
        raise


def make_private(path: Path) -> None:
    """作ったばかりのファイルを、本文を書く前に作成者だけが読み書きできる状態にする。できなければ `OSError`。"""
    if sys.platform == "win32":
        _make_private_windows(path)
        return
    if sys.platform == "darwin":
        set_acl_darwin(path, None)
    elif _acl_linux(path) is not None:
        os.removexattr(path, ACL_ACCESS)
    os.chmod(path, 0o600)
    if stat.S_IMODE(os.stat(path).st_mode) & 0o077:
        raise OSError(errno.EIO, f"作成者だけにできなかった: {path}")


def confirm_mode(tmp: Path, mode: int) -> None:
    """本文を書いた後のモードを確かめる。特権の無い書き込みは set-ID ビットを落とすので 1 度だけ付け直し、戻らなければ `OSError`。"""
    if sys.platform == "win32":  # モードは読み取り専用の属性と拡張子から作った値で、アクセス権は DACL が持つ
        return
    if stat.S_IMODE(os.stat(tmp).st_mode) != mode:
        os.chmod(tmp, mode)
        if stat.S_IMODE(os.stat(tmp).st_mode) != mode:
            raise OSError(errno.EPERM, f"モード {mode:04o} をそろえられない: {tmp}")
