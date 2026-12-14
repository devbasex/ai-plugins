"""プロセスの開始時刻を読み、記録した pid が今も同じプロセスかを判定する（#6006）。

pid は使い回されるので、記録には pid と開始時刻を残し、両方が同じときだけ同じプロセスとみなす。psutil の `create_time` は
Linux で `/proc/stat` の `btime` を足した値で、時計が補正されると動いているプロセスの値も変わる。そこで `/proc` があれば、
補正で変わらない起動からの clock tick を使う。
"""

from __future__ import annotations

import os
import socket
from pathlib import Path
from typing import Any, Optional, Union

import psutil

# 識別値の種類。`ticks` は時計の補正で変わらない値（Linux の boot_id と `/proc/<pid>/stat` の起動からの clock tick）で、
# 違えば別のものと決められる。`wall` は時計の補正で変わりうる値（psutil の boot_time と create_time。macOS など）で、
# 同じなら同じものと見るが、違っても別のものとは決めない
EXACT, WALL = "ticks", "wall"
_PROC = Path("/proc")
# 先頭の起動時刻を照会できなかった（アクセス拒否など）。プロセスが無い（None）とは分ける
UNREADABLE = "start-not-readable"
# 時刻の形の開始時刻（12.2 までの記録と、`/proc` の無い OS の記録）の違いを、時計の補正とみなしうる秒数。超えれば pid の使い回しとみなす
# （使い回しまで生きているとみなすと、落ちた `ndf queue` をいつまでも起動し直せない）
CLOCK_SHIFT = 3600.0


def _linux() -> bool:
    """`/proc` で自分を見られる OS（Linux）か。`machine_identity` と `leader_start` が同じ見分け方を使う。"""
    return (_PROC / "self").exists()


def _proc_line(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:  # noqa: NDF401 ファイル: 読めなければ、その値で確かめない
        return None


def _boot_id() -> Optional[str]:
    return _proc_line(_PROC / "sys/kernel/random/boot_id")


def _linux_start(pid: int) -> Optional[str]:
    """`/proc/<pid>/stat` の 22 番目の欄（起動からの clock tick）。プロセスが無ければ None、読めないか形が違えば `UNREADABLE`。"""
    try:
        stat = (_PROC / str(pid) / "stat").read_text(encoding="utf-8").strip()
    except (FileNotFoundError, ProcessLookupError):  # noqa: NDF401 ファイル: プロセスが無い
        return None
    except OSError:  # 照会できない（アクセス拒否など）。無いとは決めない
        return UNREADABLE
    fields = stat.rsplit(")", 1)[1].split() if ")" in stat else []
    return fields[19] if len(fields) > 19 else UNREADABLE


def machine_identity() -> Optional[dict[str, str]]:
    """組の番号が意味を持つ範囲: ホスト名・OS の起動の識別値・PID の名前空間・識別値の種類（`clock`）。読めなければ None。

    Linux は boot_id と PID の名前空間（`ticks`）。`/proc` の無い OS（macOS）は psutil の boot_time と名前空間 `-`（`wall`）。
    Linux で boot_id か名前空間を読めなければ None（名前空間を調べずに `-` と比べると、別の名前空間の組を止めうる）。
    """
    host = socket.gethostname()
    if _linux():
        boot_id = _boot_id()
        try:
            namespace = os.readlink(_PROC / "self/ns/pid")
        except OSError:  # noqa: NDF401 ファイル: 名前空間を読めなければ範囲を決められない
            return None
        return {"host": host, "boot": boot_id, "pid_ns": namespace, "clock": EXACT} if boot_id else None
    try:
        return {"host": host, "boot": f"{psutil.boot_time():.0f}", "pid_ns": "-", "clock": WALL}
    except (OSError, psutil.Error):  # noqa: NDF401 外部コマンド: OS の起動時刻を読めなければ確かめられない
        return None


def leader_start(pid: int) -> Optional[str]:
    """プロセス `pid` の起動時刻。`/proc` があれば clock tick、無ければ psutil の create_time。

    プロセスが無ければ None、照会できなければ（アクセス拒否など）`UNREADABLE`。
    """
    if _linux():
        return _linux_start(pid)
    try:
        return f"{psutil.Process(pid).create_time():.3f}"
    except psutil.NoSuchProcess:  # noqa: NDF401 外部コマンド: プロセスが無い
        return None
    except (psutil.Error, OSError):  # 照会できない。無いとは決めない
        return UNREADABLE


def wall_start(p: psutil.Process) -> float:
    """時刻の形の開始時刻（小数 2 桁）。時計の補正で変わりうる。"""
    return round(p.create_time(), 2)


def _exact_start(pid: int) -> Optional[str]:
    """時計の補正で変わらない開始時刻（`<boot_id>.<clock tick>`）。`/proc` が無いか、読めなければ None。"""
    if not _linux():
        return None
    boot_id, ticks = _boot_id(), _linux_start(pid)
    return f"{boot_id}.{ticks}" if boot_id and ticks not in (None, UNREADABLE) else None


def recorded_start(pid: int) -> Union[str, float, None]:
    """pid と一緒に記録する開始時刻。`/proc` があれば時計の補正で変わらない文字列、無ければ時刻。無い・終わったプロセスは None。"""
    try:
        p = psutil.Process(pid)
        if p.status() == psutil.STATUS_ZOMBIE:
            return None
        return _exact_start(pid) or wall_start(p)
    except psutil.Error:  # noqa: NDF401 外部コマンド: 無いプロセスは開始の時刻を持たない
        return None


def still_running(pid: int, start: Any) -> Optional[bool]:
    """`recorded_start` で記録した `pid` と `start` のプロセスが、今も動いているか。記録と生存を比べる所はすべてこれを使う。

    消えた・終わった・pid が使い回されたと確かめられたら偽、確かめられなければ None（動いているかもしれない）。開始時刻の無い記録は偽。
    時刻の形の記録は、違いが `CLOCK_SHIFT` 以内なら時計の補正かもしれないので None にする。
    """
    if not isinstance(start, (str, int, float)):
        return False
    try:
        p = psutil.Process(pid)
        if p.status() == psutil.STATUS_ZOMBIE:
            return False
        if isinstance(start, str):
            now = _exact_start(pid)
            return None if now is None else now == start
        shift = abs(wall_start(p) - start)
    except psutil.NoSuchProcess:  # noqa: NDF401 外部コマンド: 消えたプロセス（ZombieProcess を含む）は動いていない
        return False
    except psutil.Error:  # noqa: NDF401 外部コマンド: 確かめられないプロセスは動いているかもしれない
        return None
    if shift == 0:
        return True
    return None if shift <= CLOCK_SHIFT else False
