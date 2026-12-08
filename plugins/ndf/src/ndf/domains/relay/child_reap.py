"""擬似端末の子を強制終了し、待つ間マスター側を読み捨てて終わりを確かめる手順（#5331 の決定 1・2。#5329）。

macOS では、終わりかけの子が端末を閉じるとき、端末に残った出力がマスター側で読まれるのを待つ。誰も読まないと SIGKILL の後も
子は終了の途中に残り、`isalive()` が真のままになる。そのため終わりを待つ間はマスター側を読み、読んだ分は捨てる（端末へも
画面の記録へも渡さない）。fd は閉じない（`Section.child.fd` が閉じた fd を指したまま残らないように）。

ラッパーの停止（`wrapper_stop._stop_child`）と起動の関所の停止（`launch_target._reaped`）が共に呼ぶ。relay のほかのモジュールを読まない。
"""

from __future__ import annotations

import os
import select
import time
from typing import Any, Callable, Optional

DRAIN_BYTES = 65536  # 1 回の読み捨ての上限


def reap_child(child: Any, deadline: float, clock: Callable[[], float], tick: float) -> bool:
    """子を `terminate(force=True)` で止め、終わりを確かめたら真。`deadline`（`clock` の時刻）を過ぎても `2 × tick` 秒の猶予の間は
    確かめを続け、猶予が尽きても子が生きていれば偽。

    待つ間はマスター側（`child.fd`）を `select` で最大 `tick` 秒待って読み捨てる。EOF・`EIO` の後と `fd` の無い子は、読まずに
    眠って待つ。期限を過ぎたと分かったら、偽を返す前に `2 × tick` 秒の猶予（時刻で区切る）の間、同じ確かめを続ける。
    """
    if not child.isalive():
        return True
    if _terminate_within(child, deadline - clock()):
        return True
    if not child.isalive():  # terminate の直後に終わっていれば読みを待たない
        return True
    fd: Optional[int] = getattr(child, "fd", None)
    until, graced = deadline, False
    while True:
        now = clock()
        if now >= until:
            if graced:
                return False  # 猶予が尽き、直前の isalive() も真だった
            until, graced = now + 2 * tick, True
        fd = _drain(fd, max(0.0, min(tick, until - now)))
        if not child.isalive():
            return True


def _terminate_within(child: Any, left: float) -> bool:
    """シグナル 4 つの後の待ち（`delayafterterminate`）を、呼ぶ間だけ残り時間の 4 等分までに縮めて `terminate(force=True)` を打つ。

    期限を過ぎていれば待たずに 4 つを送る（最後は SIGKILL）。待ちの属性の無い子（テストの子）はそのまま打つ。
    """
    delay = getattr(child, "delayafterterminate", None)
    if delay is None:
        return bool(child.terminate(force=True))
    child.delayafterterminate = min(delay, max(0.0, left) / 4)
    try:
        return bool(child.terminate(force=True))
    finally:
        child.delayafterterminate = delay


def _drain(fd: Optional[int], wait: float) -> Optional[int]:
    """`fd` を最大 `wait` 秒待ち、読めた分を捨てる。読み続けられない（EOF・`EIO`・閉じた fd）なら None を返す。

    `fd` が None なら `wait` 秒眠る（読み続けられなくなった回は眠らず、次の回から眠る）。
    """
    if fd is None:
        time.sleep(wait)
        return None
    try:
        if not select.select([fd], [], [], wait)[0]:
            return fd
        data = os.read(fd, DRAIN_BYTES)
    except (ValueError, OSError):  # noqa: NDF401 ファイル: fd が -1 か閉じている・EIO（子の側の端末が閉じた）。None を返して以後は眠って待つ
        return None
    return fd if data else None
