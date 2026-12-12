"""用語集のファイルのアクセス権と、リンクをたどらない読み込み（#2884）。

OS ごとの違い（Linux・macOS の ACL、Windows の DACL、ディレクトリの開き方）を知るのはこのモジュールだけである。どの関数も、
そろえられない・確かめられないときは `OSError` で止まる。
"""

from __future__ import annotations

import errno
import os
import re
import secrets
import stat
import struct
import sys
from pathlib import Path
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Optional

from ndf.contracts.worker_paths import ACL_ACCESS, has_acl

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
    out: list[bytes] = []
    read_dir_beneath(root, "/".join(parents), [name], out.append)
    return out[0]


def read_dir_beneath(root: Path, rel_dir: str, names: Sequence[str], sink: Callable[[bytes], None]) -> None:
    """`root` の下のディレクトリ `rel_dir` の中の通常ファイル `names` を、この順に 1 つずつ読んで `sink` へ渡す。

    途中のディレクトリもファイルもリンクなら、中身を読まずに `OSError`（`ELOOP` か `ENOTDIR`）。パスを調べてから開き直すと、
    その間に差し替えられたリンクをたどるので、開いた実体そのものを確かめて、そこから読む。親のディレクトリは、同じ
    ディレクトリのファイルの間で 1 度だけ開く。本文は 1 つずつ渡すので、一度に持つのは 1 ファイル分である。
    """
    parts = [p for p in Path(rel_dir).parts if p not in ("", ".")]
    if sys.platform == "win32":
        _read_dir_beneath_windows(root, parts, names, sink)
        return
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        for name in names:
            sink(_read_at(fd, name))
    finally:
        os.close(fd)


def _read_at(dfd: int, name: str) -> bytes:
    # O_NONBLOCK: 名前付きパイプに差し替わっていても、書き手を待って止まらない
    opened = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY, dir_fd=dfd)
    with os.fdopen(opened, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise OSError(errno.ELOOP, "通常ファイルでない", name)
        return f.read()


def _read_dir_beneath_windows(root: Path, parts: Sequence[str], names: Sequence[str], sink: Callable[[bytes], None]) -> None:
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
        for name in names:
            handle = _win_checked(k32, os.path.join(current, name), _GENERIC_READ, directory=False)
            with os.fdopen(_fd_from_handle(handle), "rb") as f:
                sink(f.read())
    finally:
        for handle in handles:
            k32.CloseHandle(handle)


def _win_checked(k32: Any, path: str, desired: int, directory: bool) -> int:
    """Windows: リンクをたどらずに開き、名前を置き換える再解析ポイントでなく、ディレクトリかどうかが `directory` と合うハンドル。"""
    handle = _win_open(k32, path, desired)
    try:
        attrs, tag = _win_attrs(k32, handle)
        if tag & _NAME_SURROGATE or bool(attrs & _ATTR_DIRECTORY) is not directory:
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
# 番号（ファイル ID）を再利用しても別の実体と見分けられるファイルシステム。NTFS の 64 ビットの ID は上位 16 ビットに
# 再利用の回数（シーケンス番号）を含み、ReFS の 128 ビットの ID（FILE_ID_INFO）は一意である。FAT 系はディレクトリの
# エントリの位置を ID にして再利用し、作成時刻もファイルトンネリングで前のファイルから引き継ぐので、見分けられない
_STABLE_ID_FS = ("NTFS", "ReFS")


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
    k32.GetVolumeInformationByHandleW.argtypes = [ptr, ptr, ulong, ptr, ptr, ptr, ctypes.c_wchar_p, ulong]
    return k32


def _win_open(k32: Any, path: str, desired: int) -> int:
    """Windows: リンクをたどらずに開く（`FILE_FLAG_OPEN_REPARSE_POINT`）。ほかには読み書きの共有だけを許す。開けなければ `OSError`。"""
    import ctypes

    # 読み書きの共有・OPEN_EXISTING・FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS（ディレクトリも開ける）
    handle = k32.CreateFileW(path, desired, 0x1 | 0x2, None, 3, 0x00200000 | 0x02000000, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    return int(handle)


def _win_attrs(k32: Any, handle: int) -> tuple[int, int]:
    """Windows: ハンドルの属性と再解析ポイントのタグ（`FILE_ATTRIBUTE_TAG_INFO` の 1 回の呼び出しで得る）。"""
    import ctypes

    tags = (ctypes.c_ulong * 2)()
    if not k32.GetFileInformationByHandleEx(handle, 9, tags, ctypes.sizeof(tags)):
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    return tags[0], tags[1] if tags[0] & _ATTR_REPARSE_POINT else 0


def _win_identity(k32: Any, handle: int) -> Optional[dict[str, Any]]:
    """Windows: 片付けの前に同じ実体かを確かめる値（ファイルシステム・ボリューム・ファイル ID）。

    番号の再利用と見分けられないファイルシステム（`_STABLE_ID_FS` の外）では `None`。作成時刻は、ファイルトンネリングで
    前のファイルから引き継がれるので、見分ける根拠にしない。
    """
    import ctypes

    fs = ctypes.create_unicode_buffer(64)
    if not k32.GetVolumeInformationByHandleW(handle, None, 0, None, None, None, fs, len(fs)) or fs.value not in _STABLE_ID_FS:
        return None
    if fs.value == "ReFS":
        wide = (ctypes.c_ubyte * 24)()  # FILE_ID_INFO（ボリュームのシリアル番号 8 バイトと、ファイル ID 16 バイト）
        if not k32.GetFileInformationByHandleEx(handle, 18, wide, ctypes.sizeof(wide)):
            return None
        volume, file_id = int.from_bytes(bytes(wide[:8]), "little"), int.from_bytes(bytes(wide[8:]), "little")
    else:
        info = (ctypes.c_ulong * 13)()  # BY_HANDLE_FILE_INFORMATION（DWORD 13 個）
        if not k32.GetFileInformationByHandle(handle, info):
            return None
        volume, file_id = info[7], (info[11] << 32) | info[12]
    return {"fs": fs.value, "dev": volume, "ino": file_id, "birth": None, "uid": None}


def _fd_from_handle(handle: int) -> int:
    import msvcrt

    return msvcrt.open_osfhandle(handle, os.O_RDONLY)  # type: ignore[attr-defined]


def _handle_of(fd: int) -> int:
    import msvcrt

    return msvcrt.get_osfhandle(fd)  # type: ignore[attr-defined]


def entry_identity(fd: int) -> Optional[dict[str, Any]]:
    """開いた実体を見分ける値。片付けの前に、同じ実体かをこれで確かめる。見分けられない実体では `None`。

    POSIX はボリューム・番号・作成時刻（`birth`）・所有者で、作成時刻は番号が再利用された別の実体と見分けるための値である
    （得られなければ `None` で、片付けの根拠にしない）。Windows は `_win_identity`。
    """
    if sys.platform == "win32":
        return _win_identity(_win_kernel32(), _handle_of(fd))
    st = os.fstat(fd)
    return {"dev": st.st_dev, "ino": st.st_ino, "birth": _birth(st, fd, "", _AT_EMPTY_PATH), "uid": st.st_uid}


def temp_identity_at(dfd: int, name: str) -> Optional[dict[str, Any]]:
    """POSIX: `dfd` の中の `name` を、リンクをたどらず、開かずに調べた値（`entry_identity` と同じ形）と、種類。無ければ `None`。

    開かないので、読む権限の無い一時ファイルも調べられる。そのほかの理由で調べられなければ `OSError`。
    """
    try:
        st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無いことを `None` で表す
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

    リンクをたどらずに開き、ファイルシステム・ボリューム・ファイル ID が `ident` と一致すれば `ours`。`delete` なら、確かめた
    ハンドルのまま消す（消せなければ `unknown`）。`ident` が無い・旧い形（`fs` が無い）・番号の再利用と見分けられない
    ファイルシステムのものは `unknown` で、消さない。
    """
    import ctypes

    k32 = _win_kernel32()
    try:
        handle = _win_open(k32, str(path), (_DELETE if delete else 0) | _FILE_READ_ATTRIBUTES)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無いことを `gone` で表す
        return "gone"
    except OSError:  # noqa: NDF401 ファイル: 開けないものは確かめられないので消さない
        return "unknown"
    try:
        attrs, _ = _win_attrs(k32, handle)
        if attrs & (_ATTR_DIRECTORY | _ATTR_REPARSE_POINT):
            return "gone"
        now = _win_identity(k32, handle)
        if ident is None or now is None or "fs" not in ident:
            return "unknown"
        if (now["fs"], now["dev"], now["ino"]) != (ident["fs"], ident["dev"], ident["ino"]):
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
    return sys.platform == "darwin" and has_acl(dfd)


def make_private_dir(path: Path) -> None:
    """作成者だけが書けるディレクトリ `path` を、ほかの利用者が開けない状態で用意する。既にあれば何もしない。

    macOS は、引き継いだ ACL をモードビットで抑えられず、`mkdir` と ACL を外す操作が別になる。そこで、隣に乱数の名前で作って
    ACL を外してから `path` へ名前を変える。ほかの書き込みが、ACL を外す前の `path` を使い始めないためである。
    """
    if os.path.lexists(path):
        return
    if sys.platform == "win32":
        _mkdir_private_windows(path)
    elif sys.platform != "darwin":
        os.mkdir(path, 0o700)
    else:
        staging = path.with_name(f".{path.name}-{secrets.token_hex(16)}")
        os.mkdir(staging, 0o700)
        try:
            set_acl_darwin(staging, None)
            os.rename(staging, path)  # 既に中身のある `path` があれば失敗し、それを使う
        finally:
            _remove_empty_dir(staging)


def _remove_empty_dir(path: Path) -> None:
    try:
        os.rmdir(path)
    except OSError as exc:  # 名前を変え終えた（無い）か、空でない。どちらも残す
        if exc.errno not in (errno.ENOENT, errno.ENOTEMPTY, errno.EEXIST):
            raise


class PrivateDir:
    """作成者だけが書けると確かめたディレクトリ。確かめた実体を持ち続け、中の操作をすべてその実体に対して行う。

    POSIX は記述子を持ち、`dir_fd` で操作する。Windows は `FILE_SHARE_DELETE` を許さないハンドルを持つので、持っている間は
    誰もこのディレクトリと親の名前を変えられず、パスはいつも確かめた実体を指す。`close` で放す。
    """

    def __init__(self, path: Path, handle: int) -> None:
        self.path = path
        self._handle = handle

    def listdir(self) -> list[str]:
        return os.listdir(self.path if sys.platform == "win32" else self._handle)

    def open(self, name: str, flags: int, mode: int = 0o600) -> int:
        """中のファイルを、リンクをたどらずに開く。`O_CREAT` で作るときは、作った時点から作成者だけが開ける。"""
        if sys.platform == "win32":
            if flags & os.O_EXCL:  # 作成者だけの DACL を渡して作る（引き継ぐ DACL に頼らない）
                return _open_restricted_windows(self.path / name)
            return os.open(self.path / name, flags, mode)
        return os.open(name, flags | os.O_NOFOLLOW, mode, dir_fd=self._handle)

    def unlink(self, name: str) -> None:
        if sys.platform == "win32":
            os.unlink(self.path / name)
        else:
            os.unlink(name, dir_fd=self._handle)

    def close(self) -> None:
        if sys.platform == "win32":
            _win_kernel32().CloseHandle(self._handle)
        else:
            os.close(self._handle)


def open_private_dir(path: Path) -> Optional[PrivateDir]:
    """`path` のディレクトリをリンクをたどらずに開き、作成者だけが書けると確かめた `PrivateDir` を返す。確かめられなければ `None`。"""
    try:
        if sys.platform == "win32":
            return _open_private_dir_windows(path)
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:  # noqa: NDF401 ファイル: 開けないディレクトリは確かめられないので使わない
        return None
    if _is_private_fd(fd):
        return PrivateDir(path, fd)
    os.close(fd)
    return None


def _is_private_fd(fd: int) -> bool:
    st = os.fstat(fd)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) & 0o077:
        return False
    # Linux の ACL は、グループのビットが 0 なら mask も 0 で、ほかの利用者の許可が効かない
    return not (sys.platform == "darwin" and has_acl(fd))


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


def _open_private_dir_windows(path: Path) -> Optional[PrivateDir]:
    """Windows: リンクをたどらずに、名前の変更と削除の共有を許さずに開き、再解析ポイントでないディレクトリで、所有者が
    作成者（か Administrators）、DACL が作成者だけのもの（継承を止め、中へ引き継ぐ）なら、そのハンドルを持つ `PrivateDir`。"""

    k32 = _win_kernel32()
    handle = _win_open(k32, str(path), _FILE_READ_ATTRIBUTES | 0x20000)  # READ_CONTROL
    try:
        attrs, _ = _win_attrs(k32, handle)
        if attrs & _ATTR_REPARSE_POINT or not attrs & _ATTR_DIRECTORY or not _is_private_handle(handle):
            k32.CloseHandle(handle)
            return None
    except BaseException:
        k32.CloseHandle(handle)
        raise
    return PrivateDir(path, handle)


def _is_private_handle(handle: int) -> bool:
    """Windows: 開いたハンドルの所有者と DACL を読み、作成者だけのものか。"""
    import ctypes

    adv = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    adv.GetSecurityInfo.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ulong] + [ctypes.c_void_p] * 5
    sid = _current_sid(adv, k32)
    owner, dacl, sd = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    _win_check(
        adv.GetSecurityInfo(handle, _SE_FILE_OBJECT, 0x1 | 0x4, ctypes.byref(owner), None, ctypes.byref(dacl), None, ctypes.byref(sd)),
        "アクセス権を読めない",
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
