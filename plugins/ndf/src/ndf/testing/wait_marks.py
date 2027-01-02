"""テストのスロットを待った時間のマーカー（#6374）。別のプロセスのテストの待ちを、呼び手（`ndf run`）が読めるようにする。

`ndf run` は AI と検査のコマンドへ、Issue ごとのマーカーの保存先を環境変数 `NDF_TEST_SLOT_WAITS` で渡す。スロットを待つ実行は、待ち始めに
マーカー（`wait-<pid>-<乱数>.json` の `start`）を置き、待ち終わりに `end` を書く。待つ間はマーカーの隣のカーネルのロック（`.lock`）を持つので、
待っているプロセスが落ちればロックが解け、読み手はその待ちを数えない（マーカーが残っても待ちを数え続けない）。
ロックは待ち終わった後も実行が終わるまで持つので、`end` のあるマーカーのロックが持たれていれば、その実行は流れている（#8087）。

- `marking`: 待ちの間のマーカーを置く（書く側。置けなくても実行は止めない）
- `paused_seconds`: 保存先の待ちの秒の合計（AI の呼び出しの時間の上限に数えない分）
- `waiting_since`: 今まさに待っている実行の、いちばん早い待ち始め（`ndf run --status` の「テストのスロットの待機」）
- `has_reason`: 今まさに待っている実行に、ある理由で待つものがあるか
- `has_running`: 待ち終わってスロットの下で流れている実行があるか（`ndf run` が AI の動きに数える）
"""

from __future__ import annotations

import logging
import os
import secrets
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from filelock import FileLock

from ndf import slot_pool

log = logging.getLogger(__name__)

ENV = "NDF_TEST_SLOT_WAITS"
PREFIX = "wait-"


@dataclass
class Mark:
    """置いたマーカー 1 つ。`done(waited)` で待ち終わりを書く。保存先を使えなければ `path` が None で、何もしない。"""

    path: Path | None = None
    start: float = 0.0
    lock: FileLock | None = None
    ended: bool = False

    def because(self, reason: str) -> None:
        """待つ理由（`check_waits` の語）を書く。理由が変わるたびに呼ぶ。"""
        if self.path is not None and not self.ended:
            _write(self.path, {"start": self.start, "reason": reason})

    def done(self, waited: float) -> None:
        """待ち終わり（待ち始めから `waited` 秒の後）を書く。"""
        if self.path is None or self.ended:
            return
        self.ended = True
        _write(self.path, {"start": self.start, "end": self.start + max(0.0, waited)})


def _write(path: Path, data: Mapping[str, object]) -> None:
    try:
        slot_pool.write_json(path, data)
    except OSError as exc:
        log.warning("テストの待ちのマーカーを書けない", extra={"error": str(exc), "path": str(path)})


@contextmanager
def marking(environ: Mapping[str, str] | None = None) -> Iterator[Mark]:
    """保存先（`NDF_TEST_SLOT_WAITS`）があれば待ちのマーカーを置き、抜けるときに待ち終わりを書いてロックを返す。

    `done` を打たずに抜けた（待ちを諦めた・中断した）ら、抜けた時刻を待ち終わりにする。保存先が無い・使えなければ何もしない。
    """
    env = os.environ if environ is None else environ
    mark = _place(env.get(ENV))
    try:
        yield mark
    finally:
        if mark.path is not None and not mark.ended:
            mark.done(time.time() - mark.start)
        if mark.lock is not None:
            mark.lock.release()


def _place(folder: str | None) -> Mark:
    """マーカーを置いてロックを持つ。置けなければ何もしない形を返す（テストを止めない）。"""
    if not folder:
        return Mark()
    path = Path(folder) / f"{PREFIX}{os.getpid()}-{secrets.token_hex(4)}.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        held = slot_pool.try_lock(path.with_suffix(".lock"))
        if held is None:
            return Mark()
        start = time.time()
        slot_pool.write_json(path, {"start": start})
    except OSError as exc:
        log.warning("テストの待ちのマーカーを置けない", extra={"error": str(exc), "folder": folder})
        return Mark()
    return Mark(path, start, held)


def _rows(folder: Path) -> Iterator[tuple[Path, float, float | None]]:
    """保存先のマーカー（パス・待ち始め・待ち終わりか None）。読めないマーカーは飛ばす。"""
    for path in folder.glob(f"{PREFIX}*.json"):
        data = slot_pool.read_json(path)
        start = None if data is None else data.get("start")
        end = None if data is None else data.get("end")
        if isinstance(start, (int, float)):
            yield path, float(start), float(end) if isinstance(end, (int, float)) else None


def _held(path: Path) -> bool:
    """マーカーを置いたプロセスがロックを持っているか（待ちの途中か、待ち終わって流れているか）。"""
    probe = slot_pool.try_lock(path.with_suffix(".lock"))
    if probe is None:
        return True
    probe.release()
    return False


def paused_seconds(folder: Path, now: float | None = None) -> float:
    """保存先の待ちの秒の合計。終わった待ちはその長さ、待っている途中の待ちは今までの長さを数える。オーナーの落ちた途中のマーカーは数えない。"""
    at = time.time() if now is None else now
    total = 0.0
    for path, start, end in _rows(folder):
        if end is not None:
            total += max(0.0, end - start)
        elif _held(path):
            total += max(0.0, at - start)
    return total


def waiting_since(folder: Path) -> float | None:
    """保存先で今まさにスロットを待っている実行の、いちばん早い待ち始め（UNIX 時刻）。待っている実行が無ければ None。"""
    starts = [start for path, start, end in _rows(folder) if end is None and _held(path)]
    return min(starts, default=None)


def has_reason(folder: Path, reason: str) -> bool:
    """保存先で今まさにスロットを待っている実行に、`reason` を理由に待つものがあるか。"""
    return any(end is None and _held(path) and slot_pool.read_field(path, "reason") == reason for path, _start, end in _rows(folder))


def has_running(folder: Path) -> bool:
    """保存先に、待ち終わってスロットの下で流れている実行があるか。終わった・プロセスの落ちた実行は数えない。"""
    return any(end is not None and _held(path) for path, _start, end in _rows(folder))
