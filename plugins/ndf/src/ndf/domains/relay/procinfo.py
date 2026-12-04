"""プロセスの情報を psutil で読む（#5138）。Linux でも macOS でも同じ形で、親の pid・claude かどうか・親ごとの子の一覧・
起動引数・作業ディレクトリ・掃除に使う起動引数の一覧を返す。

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

import errno
import os
import re
import sys
from typing import NamedTuple, Optional

import psutil

DELETED_SUFFIX = " (deleted)"
NATIVE_EXE = re.compile(r"(^|/)claude/versions/[^/]+$")  # ネイティブインストールの実行ファイル（親が versions でその親が claude）
_ENDED_ERRNOS = (errno.ENOENT, errno.ESRCH)


class Sweep(NamedTuple):
    """掃除が使う起動引数の一覧と、外した別の UID のプロセスの最も遅い開始時刻（外したものが無ければ None）。"""

    cmdlines: list[list[str]]
    blind_since: Optional[float]


def is_claude_name(name: str, exe: str) -> bool:
    """名前が `claude` か、実行ファイルのパスの親が `versions` でその親が `claude` なら真（ネイティブインストールの名前はバージョン）。"""
    if name == "claude":
        return True
    return NATIVE_EXE.search(exe) is not None


def parent_and_claude(pid: int) -> Optional[tuple[int, bool]]:
    """`pid` の親の pid と、`pid` のプロセスが claude かどうか。親か名前を読めなければ None。

    実行ファイルを読めないときは、実行ファイルが無いものとして名前だけで判定する。キャッシュしない（名前と起動引数は変わりうる）。
    """
    try:
        p = psutil.Process(pid)
        ppid, name = p.ppid(), p.name()
        try:
            exe = p.exe()
        except (psutil.AccessDenied, psutil.ZombieProcess):  # 実行ファイルだけは読めなくても名前で判定する
            exe = ""
    except psutil.Error:  # noqa: NDF401 外部コマンド: プロセスが消えた・読めないなら親をたどれない
        return None
    return ppid, is_claude_name(name, exe)


def is_claude(pid: int) -> bool:
    """`pid` のプロセスが claude か。読めなければ偽。"""
    got = parent_and_claude(pid)
    return got is not None and got[1]


def children_map() -> Optional[dict[int, list[int]]]:
    """親の pid ごとの子の pid（小さい順）。列挙できなければ None。

    レーンの判定の読み直しごとに 1 度だけ組み、各レーンの `live_shells` で共有する。親を読めないプロセス（他の UID のもの・読む間に終わったもの）は
    載せない。
    """
    try:
        pairs = [(p.pid, p.info["ppid"]) for p in psutil.process_iter(["ppid"])]
    except (OSError, psutil.Error):  # noqa: NDF401 外部コマンド: 列挙できなければシェルの生死を確かめられない（呼び手が一覧のシェルを数える）
        return None
    children: dict[int, list[int]] = {}
    for pid, ppid in sorted(pairs):
        if ppid is not None:
            children.setdefault(ppid, []).append(pid)
    return children


class _Unreadable(Exception):
    """起動引数を読めなかった（終わったプロセスは含まない）。"""


def _read_cmdline(p: psutil.Process) -> list[str]:
    """起動引数。読む前か読む間に終わったプロセスは空、読めなければ `_Unreadable`。"""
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
    """開始時刻（`reg.proc_start` と同じ丸め）。読めなければ `_Unreadable`、終わっていれば None。"""
    try:
        return round(p.create_time(), 2)
    except psutil.NoSuchProcess:  # noqa: NDF401 外部コマンド: 外す前に終わったプロセスは何も参照しえない
        return None
    except (psutil.Error, OSError) as e:
        raise _Unreadable from e


def _blind_start(p: psutil.Process) -> Optional[float]:
    """読めなかった起動引数を持つプロセスの扱い。外すなら開始時刻、終わっていれば None、外せなければ `_Unreadable`。

    外せるのは macOS の別の UID のプロセスだけ（自分の UID・UID 不明・Linux の別の UID は一覧の全体を諦める）。
    """
    try:
        uid = p.uids().real
    except psutil.NoSuchProcess:  # noqa: NDF401 外部コマンド: オーナーを引く間に終わったプロセスは何も参照しえない
        return None
    except (psutil.Error, OSError) as e:
        raise _Unreadable from e
    if uid == os.getuid() or sys.platform != "darwin":
        raise _Unreadable
    return _started(p)


def _collect(p: psutil.Process, cmdlines: list[list[str]], blind: list[float]) -> None:
    """1 つのプロセスの起動引数を `cmdlines` へ、外したプロセスの開始時刻を `blind` へ足す。外せなければ `_Unreadable`。"""
    try:
        cmdlines.append(_read_cmdline(p))
    except _Unreadable:
        started = _blind_start(p)
        if started is not None:
            blind.append(started)


def sweep_cmdlines() -> Optional[Sweep]:
    """全プロセスの起動引数。読めないプロセスの扱いは上の表のとおり。一覧の全体を作れなければ None（掃除は何も消さない）。"""
    cmdlines: list[list[str]] = []
    blind: list[float] = []
    try:
        for p in psutil.process_iter():
            _collect(p, cmdlines, blind)
    except (_Unreadable, OSError, psutil.Error):  # noqa: NDF401 外部コマンド: 読めないプロセスがあれば残骸を消さない
        return None
    return Sweep(cmdlines, max(blind) if blind else None)
