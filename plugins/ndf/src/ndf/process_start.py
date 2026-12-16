"""プロセスの開始時刻を読み、記録した pid が今も同じプロセスかを判定する（#6006）。

pid は使い回されるので、記録には pid と開始時刻を残し、両方が同じときだけ同じプロセスとみなす。psutil の `create_time` は
Linux で `/proc/stat` の `btime` を足した値で、時計が補正されると動いているプロセスの値も変わる。そこで `/proc` があれば、
補正で変わらない起動からの clock tick を使う。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Union

import psutil

_PROC = Path("/proc")
# 先頭の起動時刻を照会できなかった（アクセス拒否など）。プロセスが無い（None）とは分ける
UNREADABLE = "start-not-readable"
# 時刻の形の開始時刻（12.2 までの記録と、`/proc` の無い OS の記録）の違いを、時計の補正とみなしうる秒数。超えれば pid の使い回しとみなす
# （使い回しまで生きているとみなすと、落ちた `ndf supervisor` をいつまでも起動し直せない）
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
