"""プロセスの情報を読む（#5138）。Linux でも macOS でも同じ形で、親の pid・claude かどうか・親ごとの子の一覧・
起動引数・作業ディレクトリ・掃除に使う起動引数の一覧を返す。

親ごとの子の一覧と起動引数は、Linux では `/proc/<pid>/stat`・`/proc/<pid>/cmdline` を 1 回ずつ直に読み、macOS では psutil で読む。
psutil は Linux で、起動引数をテキストとして読んで CR を LF に変え（パスを突き合わせられなくなる）、親の pid を読むたびに生存の確認で `stat` を
読み直す（PID あたり初回 3 回・再取得 2 回）ため使わない。親の pid と名前・実行ファイル・作業ディレクトリは、どちらの OS も psutil で読む。

読めなかったプロセスは次の 4 つに分ける（設計書の「読めないプロセスの扱い」）。この分けはこのファイルだけが持ち、呼び手は返りの `None` と
`Sweep.blind_since` だけを見る。

| 読めなかったプロセス | シェルの数（`children_map`・`args`） | 掃除（`sweep_cmdlines`） |
| --- | --- | --- |
| 読む間に終わった | 子の一覧に載せない。起動引数は空 | 空とする |
| オーナーが別の UID | 親を読めなければ一覧に載せない。起動引数は `None` | macOS は一覧から外して開始時刻を `blind_since` へ。Linux は全体を `None` |
| オーナーが自分の UID | 起動引数は `None` | 全体を `None` |
| UID 不明 | 起動引数は `None` | 全体を `None` |
"""

from __future__ import annotations

import ctypes
import errno
import os
import platform
import re
import stat
import struct
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NamedTuple, Optional, TypeVar

import psutil

from ndf import process_start

_T = TypeVar("_T")

DELETED_SUFFIX = " (deleted)"
NATIVE_EXE = re.compile(r"(^|/)claude/versions/[^/]+$")  # ネイティブインストールの実行ファイル（親が versions でその親が claude）
PROC = Path("/proc")
ANCESTOR_LIMIT = 64  # 親のたどりの上限の世代
_ENDED_ERRNOS = (errno.ENOENT, errno.ESRCH)
# macOS の libc で `settings` を別の UID が辿れないことを確かめる（設計書の決定 3）。シンボルはアーキテクチャごとに `struct statfs` が
# 64 ビット inode の形になる組を選ぶ（ctypes ではヘッダーの `$INODE64` への切り替えが働かない）
DARWIN_SYMBOLS = {"arm64": ("fstatfs", "fstatx_np"), "x86_64": ("fstatfs$INODE64", "fstatx_np$INODE64")}
FILESEC_ACL = 5
MNT_IGNORE_OWNERSHIP = 0x00200000
STATFS_FLAGS_OFFSET = 64  # 64 ビット inode の形の `struct statfs` の `f_flags`（uint32_t）
STATFS_SIZE = 2168  # 64 ビット inode の形の `struct statfs` の大きさ
STAT_BUFFER = 512  # `fstatx_np` の `struct stat` は読まないので、64 ビット inode の形（144 バイト）より大きく取る


class Sweep(NamedTuple):
    """掃除が使う起動引数の一覧と、外した別の UID のプロセスの最も遅い開始時刻（外したものが無ければ None）。"""

    cmdlines: list[list[str]]
    blind_since: Optional[float]


class _Unreadable(Exception):
    """起動引数を読めなかった（終わったプロセスは含まない）。"""


def _reads_proc() -> bool:
    """`/proc` を直に読む OS（Linux）か。"""
    return sys.platform.startswith("linux")


def is_claude_name(name: str, exe: str) -> bool:
    """名前が `claude` か、実行ファイルのパスの親が `versions` でその親が `claude` なら真（ネイティブインストールの名前はバージョン）。"""
    if name == "claude":
        return True
    return NATIVE_EXE.search(exe) is not None


def parent_and_claude(pid: int) -> Optional[tuple[int, bool]]:
    """`pid` の親の pid と、`pid` のプロセスが claude かどうか。親か名前を読めなければ None。

    名前で claude と決まれば実行ファイルを読まない。実行ファイルを読めないときは、実行ファイルが無いものとして名前だけで判定する。
    キャッシュしない（名前と起動引数は変わりうる）。
    """
    try:
        p = psutil.Process(pid)
        ppid, name = p.ppid(), p.name()
        if is_claude_name(name, ""):
            return ppid, True
        try:
            exe = p.exe()
        except (psutil.AccessDenied, psutil.ZombieProcess):  # 実行ファイルだけは読めなくても名前で判定する
            exe = ""
    except psutil.Error:  # noqa: NDF401 外部コマンド: プロセスが消えた・読めないなら親をたどれない
        return None
    return ppid, is_claude_name(name, exe)


def first_claude(start_pid: int, info: Callable[[int], Optional[tuple[int, bool]]] = parent_and_claude) -> Optional[tuple[int, int]]:
    """`start_pid` から親をたどって最初に当たる claude の (pid, 親の pid)。当たらなければ None。"""
    pid = start_pid
    for _ in range(ANCESTOR_LIMIT):
        if pid <= 1:
            return None
        got = info(pid)
        if got is None:
            return None
        ppid, is_claude = got
        if is_claude:
            return pid, ppid
        pid = ppid
    return None


def is_claude(pid: int) -> bool:
    """`pid` のプロセスが claude か。読めなければ偽。"""
    got = parent_and_claude(pid)
    return got is not None and got[1]


def children_map() -> Optional[dict[int, list[int]]]:
    """親の pid ごとの子の pid（小さい順）。列挙できなければ None。

    レーンの判定の読み直しごとに 1 度だけ組み、各レーンの `live_shells` で共有する。親を読めないプロセス（他の UID のもの・読む間に終わったもの）は
    載せない。どちらの OS も pid の小さい順に返るので、並べ直さない。
    """
    children: dict[int, list[int]] = {}
    try:
        for pid, ppid in _proc_parents() if _reads_proc() else _psutil_parents():
            if ppid is not None:
                children.setdefault(ppid, []).append(pid)
    except (OSError, psutil.Error):  # noqa: NDF401 外部コマンド: 列挙できなければシェルの生死を確かめられない（呼び手が一覧のシェルを数える）
        return None
    return children


def _proc_pids() -> list[int]:
    """`/proc` の pid（`/proc` の列挙の順。並べない）。"""
    return [int(name) for name in os.listdir(PROC) if name.isdigit()]


def _proc_parents() -> Iterator[tuple[int, Optional[int]]]:
    """Linux の pid（小さい順）と親の pid（`/proc/<pid>/stat` を 1 回だけ読む）。`stat` を読めないプロセスの親は None。"""
    pids = _proc_pids()
    pids.sort()  # 子の一覧の小さい順は返りの形の決まりなので、ここでだけ並べる。受け取ったリストをその場で並べ、コピーを作らない
    for pid in pids:
        try:
            stat = (PROC / str(pid) / "stat").read_bytes()
        except OSError:  # 終わった・他のユーザーのプロセス（hidepid）は数えない
            yield pid, None
            continue
        fields = stat.rpartition(b")")[2].split()  # `pid (comm) state ppid …`。comm は括弧や空白を含み得る
        yield pid, int(fields[1]) if len(fields) >= 2 and fields[1].isdigit() else None


def _psutil_parents() -> Iterator[tuple[int, Optional[int]]]:
    """macOS の pid と親の pid（`process_iter` は pid の小さい順に返す）。読めなかった親は None。"""
    for p in psutil.process_iter(["ppid"]):
        yield p.pid, p.info["ppid"]


def _proc_cmdline(pid: int) -> list[str]:
    """Linux の起動引数（`/proc/<pid>/cmdline` をバイトで読み、CR などを変えずにパスの文字列へ戻す）。終わったプロセスは空、読めなければ `_Unreadable`。"""
    try:
        raw = (PROC / str(pid) / "cmdline").read_bytes()
    except (FileNotFoundError, ProcessLookupError):  # 読む前か読む間に終わったプロセス（ENOENT・ESRCH）は何も持たない
        return []
    except OSError as e:
        raise _Unreadable from e
    if not raw:  # ゾンビは起動引数を持たない
        return []
    return [os.fsdecode(word) for word in raw.removesuffix(b"\0").split(b"\0")]


def _read_cmdline(p: psutil.Process) -> list[str]:
    """psutil で読む起動引数。読む前か読む間に終わったプロセスは空、読めなければ `_Unreadable`。"""
    try:
        return list(p.cmdline())
    except psutil.NoSuchProcess:  # ZombieProcess を含む。子を数える間に終わったプロセスは何も持たない
        return []
    except psutil.Error as e:
        raise _Unreadable from e
    except OSError as e:
        if e.errno in _ENDED_ERRNOS:
            return []
        raise _Unreadable from e


def args(pid: int) -> Optional[list[str]]:
    """起動引数。読む間に終わったプロセスは空、権限や ID の不明で読めなければ None。"""
    try:
        if _reads_proc():
            return _proc_cmdline(pid)
        return _read_cmdline(psutil.Process(pid))
    except psutil.NoSuchProcess:  # 読む前に終わったプロセスは何も持たない
        return []
    except (_Unreadable, psutil.Error):  # noqa: NDF401 外部コマンド: 読めなければシェルの生死を確かめられない（呼び手が一覧のシェルを数える）
        return None


def cwd_label() -> Optional[str]:
    """自分の作業ディレクトリのパス（末尾の ` (deleted)` を外す）。読めなければ None。"""
    try:
        label = psutil.Process().cwd().removesuffix(DELETED_SUFFIX)
    except (psutil.Error, OSError):  # noqa: NDF401 外部コマンド: 表示だけなので呼び手が PWD か（不明）へ落ちる
        return None
    if not label:
        return None
    return label


def _started(p: psutil.Process) -> Optional[float]:
    """開始時刻（時刻の形。`process_start` と同じ丸め）。読めなければ `_Unreadable`、終わっていれば None。"""
    return _probe(lambda: process_start.wall_start(p))


def _still_same(p: psutil.Process) -> Optional[bool]:
    """`p` の pid が、`p` を作った時と同じプロセスを指すか（psutil の pid と開始時刻での同一性）。終わっていれば None。"""
    return _probe(lambda: psutil.Process(p.pid) == p)


def _probe(read: Callable[[], _T]) -> Optional[_T]:
    """プロセスの値を読む。終わっていれば None、ほかの psutil.Error と OSError は `_Unreadable`。"""
    try:
        return read()
    except psutil.NoSuchProcess:  # noqa: NDF401 外部コマンド: 読む間に終わったプロセスは何も参照しえない
        return None
    except (psutil.Error, OSError) as e:
        raise _Unreadable from e


def _blind_start(p: psutil.Process) -> Optional[float]:
    """読めなかった起動引数を持つプロセスの扱い。外すなら開始時刻、終わっていれば None、外せなければ `_Unreadable`。

    外せるのは macOS の別の UID のプロセスだけ（自分の UID・UID 不明・Linux の別の UID は一覧の全体を諦める）。外してよい条件と根拠は
    設計書の決定 3 にある。ファイルの権限は実効 UID で決まり、保存 UID へは戻れるので、実 UID・実効 UID・保存 UID のどれかが自分なら外さない。
    UID と開始時刻を読んだ後に pid が別のプロセスへ移っていれば、両方が同じプロセスのものと確かめられないので外さない。
    """
    uids = _probe(p.uids)
    if uids is None:
        return None
    if os.getuid() in (uids.real, uids.effective, uids.saved) or sys.platform != "darwin":
        raise _Unreadable
    started = _started(p)
    if started is None:
        return None
    same = _still_same(p)
    if same is None:
        return None
    if not same:
        raise _Unreadable
    return started


def _collect(p: psutil.Process, cmdlines: list[list[str]], blind: list[float]) -> None:
    """1 つのプロセスの起動引数を `cmdlines` へ、外したプロセスの開始時刻を `blind` へ足す。外せなければ `_Unreadable`。"""
    try:
        cmdlines.append(_read_cmdline(p))
    except _Unreadable:
        started = _blind_start(p)
        if started is not None:
            blind.append(started)


def _psutil_sweep() -> Sweep:
    """psutil で全プロセスの起動引数を集める。掃除ごとにプロセスを作り直す（前回の `Process` の開始時刻を使い回さない）。"""
    cmdlines: list[list[str]] = []
    blind: list[float] = []
    for pid in psutil.pids():
        try:
            p = psutil.Process(pid)
        except psutil.NoSuchProcess:  # 列挙の後に終わったプロセスは何も持たない
            cmdlines.append([])
            continue
        _collect(p, cmdlines, blind)
    return Sweep(cmdlines, max(blind) if blind else None)


def sweep_cmdlines() -> Optional[Sweep]:
    """全プロセスの起動引数（順は決めない）。読めないプロセスの扱いは上の表のとおり。一覧の全体を作れなければ None（掃除は何も消さない）。"""
    try:
        if _reads_proc():
            return Sweep([_proc_cmdline(pid) for pid in _proc_pids()], None)
        return _psutil_sweep()
    except (_Unreadable, OSError, psutil.Error):  # noqa: NDF401 外部コマンド: 読めないプロセスがあれば残骸を消さない
        return None


def _libc() -> ctypes.CDLL:
    """自分のプロセスに読み込まれた libc（macOS は libSystem）。errno を `ctypes.get_errno` で読めるように開く。"""
    return ctypes.CDLL(None, use_errno=True)


def shuts_out_others(fd: int) -> bool:
    """開いたディレクトリ `fd` を別の UID が辿れないと確かめられたら真。macOS でなければ確かめずに真（設計書の決定 3）。

    確かめるのは、オーナーが自分でグループと他人のビットが無いこと・拡張 ACL を持たないこと・置かれたボリュームが所有権を無視しないことの
    3 つ。どれか 1 つでも読み取りに失敗するか、アーキテクチャの組が無ければ偽（確かめられない）。パスを開き直さない。
    """
    return sys.platform != "darwin" or owner_only(fd)


def owner_only(fd: int) -> bool:
    """開いたディレクトリ `fd` が自分だけの場所と確かめられたら真（`shuts_out_others` と macOS の保留の保存先が共有する）。

    オーナーとモードはどの OS でも確かめ、拡張 ACL とボリュームの所有権は macOS でだけ確かめる。"""
    try:
        st = os.fstat(fd)
    except OSError:  # noqa: NDF401 ファイル: オーナーと権限を読めなければ確かめられない
        return False
    if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) & 0o077:
        return False
    if sys.platform != "darwin":
        return True
    names = DARWIN_SYMBOLS.get(platform.machine())
    if names is None:
        return False
    try:
        lib = _libc()
        return _has_no_acl(lib, names[1], fd) and _keeps_ownership(lib, names[0], fd)
    except (OSError, AttributeError):  # noqa: NDF401 外部コマンド: libc やシンボルを引けなければ確かめられない
        return False


def _has_no_acl(lib: ctypes.CDLL, fstatx_np: str, fd: int) -> bool:
    """`fd` が拡張 ACL を持たないと確かめられたら真。属性の取得（`fstatx_np`）と ACL の有無（`filesec_get_property`）を別々に見る。

    `acl_get_fd_np` は ACL が無いときも属性の読み取りに失敗したときも NULL と ENOENT を返しうるので使わない。
    """
    init, free = getattr(lib, "filesec_init"), getattr(lib, "filesec_free")
    get_property, acl_free, statx = getattr(lib, "filesec_get_property"), getattr(lib, "acl_free"), getattr(lib, fstatx_np)
    init.restype = ctypes.c_void_p
    free.argtypes = [ctypes.c_void_p]
    get_property.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    acl_free.argtypes = [ctypes.c_void_p]
    statx.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
    fsec = init()
    if not fsec:
        return False
    try:
        if statx(fd, ctypes.create_string_buffer(STAT_BUFFER), fsec) != 0:
            return False
        acl = ctypes.c_void_p()
        if get_property(fsec, FILESEC_ACL, ctypes.byref(acl)) == 0:  # 項目が 0 件の ACL も有るとみなす
            acl_free(acl)
            return False
        return ctypes.get_errno() == errno.ENOENT
    finally:
        free(fsec)


def _keeps_ownership(lib: ctypes.CDLL, fstatfs: str, fd: int) -> bool:
    """`fd` の置かれたボリュームが所有権を無視しない（`f_flags` に `MNT_IGNORE_OWNERSHIP` が無い）と確かめられたら真。"""
    call = getattr(lib, fstatfs)
    call.argtypes = [ctypes.c_int, ctypes.c_void_p]
    buf = ctypes.create_string_buffer(STATFS_SIZE)
    if call(fd, buf) != 0:
        return False
    return not struct.unpack_from("=I", buf, STATFS_FLAGS_OFFSET)[0] & MNT_IGNORE_OWNERSHIP
