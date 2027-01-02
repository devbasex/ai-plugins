"""順番を待つ検査の記述（#8176）。スロットの保存先に `check-wait-<pid>-<乱数>.json` を置き、隣のロック（`.lock`）を持つ間だけ待ちと数える。

待つプロセスが落ちればカーネルがロックを解くので、残った記述は待ちに数えない。`wait_marks` のマーカーは Issue ごとの保存先で
`ndf run` が自分の待ちを読むためのもので、こちらはマシンのすべての検査の順番を決めるために、スロットの保存先で共有する。
"""

from __future__ import annotations

import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from filelock import FileLock

from ndf import slot_pool
from ndf.values import is_int

PREFIX = "check-wait-"
# 待つ理由: CPU の割り当ての空きを待つ・外の負荷が下がるのを待つ・使えるメモリが下限に戻るのを待つ（スロットは取ってある）
CPU, OUTSIDE, MEMORY = "cpu", "outside", "memory"


class Waiter(NamedTuple):
    """待っている検査 1 本。`since` は待ち始めた時刻（UNIX 時刻）。"""

    since: float
    cpus: int
    is_big: bool
    reason: str


@dataclass
class Wait:
    """自分の待ちの記述。`place` で置き（2 度目からは理由だけを書き直す）、`remove` で消す。置いていなければ `path` は None。"""

    directory: Path
    cpus: int
    is_big: bool
    since: float
    path: Path | None = None
    _lock: FileLock | None = None
    _reason: str = ""

    def place(self, reason: str) -> None:
        """記述を置く。保存先へ書けなければ `OSError`。"""
        if self.path is None:
            path = self.directory / f"{PREFIX}{os.getpid()}-{secrets.token_hex(4)}.json"
            self._lock = slot_pool.try_lock(path.with_suffix(".lock"))
            self.path = path
        if reason != self._reason:
            slot_pool.write_json(self.path, {"since": self.since, "cpus": self.cpus, "is_big": self.is_big, "reason": reason})
            self._reason = reason

    def remove(self) -> None:
        """記述を消してロックを返す。消せなくても送らない（ロックを返せば待ちに数えない）。"""
        if self.path is None:
            return
        _drop(self.path)
        if self._lock is not None:
            self._lock.release()
        self.path = self._lock = None


def waiters(directory: Path, own: Path | None = None) -> list[Waiter]:
    """今まさに待っている検査。`own` は数えない自分の記述。読めない記述は待っていないとみなす。"""
    return [found for path in sorted(directory.glob(f"{PREFIX}*.json")) if path != own and (found := _read(path)) and _is_held(path)]


def longest_wait_seconds(directory: Path, now: float | None = None) -> float:
    """今まさに待っている検査のうち、いちばん長い待ちの秒。待つ検査が無いか、保存先を読めなければ 0。"""
    now = time.time() if now is None else now
    try:
        found = waiters(directory)
    except OSError:  # noqa: NDF401 ファイル: 待ちを読めないときは、待ちが無いとして呼び手を止めない
        return 0.0
    return max((now - one.since for one in found), default=0.0)


def _read(path: Path) -> Waiter | None:
    data = slot_pool.read_json(path)
    if data is None:
        return None
    since, cpus, is_big, reason = (data.get(key) for key in ("since", "cpus", "is_big", "reason"))
    if isinstance(since, bool) or not isinstance(since, (int, float)) or not is_int(cpus) or cpus < 1 or not isinstance(is_big, bool):
        return None
    return Waiter(float(since), cpus, is_big, str(reason))


def _is_held(path: Path) -> bool:
    """記述を置いたプロセスが待っているか。落ちていれば、残った記述を片付けて偽を返す。"""
    probe = slot_pool.try_lock(path.with_suffix(".lock"))
    if probe is None:
        return True
    _drop(path)
    probe.release()
    return False


def _drop(path: Path) -> None:
    """記述とロックのファイルを消す。名前は待ちごとに違うので、ロックのファイルを消しても別の待ちと取り違えない。"""
    try:
        path.unlink(missing_ok=True)
        path.with_suffix(".lock").unlink(missing_ok=True)
    except OSError:  # noqa: NDF401 ファイル: 消せない記述は、ロックが解けていれば待ちに数えない
        return
