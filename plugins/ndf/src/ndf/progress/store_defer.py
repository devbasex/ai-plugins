"""待ちの中の DB の読みで、待ちの上限の秒の中に受けた混雑（`StoreBusy`）を次の読み直しへ回す（#5550 の決定 2）。

呼び手は `ndf lanes wait`（`ndf.progress.plan.wait`）と `ndf progress wait`（`ndf.progress.run`）の待ちである。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

from ndf.contracts import limits
from ndf.progress import store

T = TypeVar("T")


class Deferred:
    """混雑でこの回は読めなかったことを表す型（値は `DEFERRED` の 1 つだけ）。`None` は読めた結果として使われるので分ける。"""

    __slots__ = ()


DEFERRED = Deferred()


def read_or_defer(call: Callable[[float], T], deadline: float, clock: Callable[[], float]) -> T | Deferred:
    """待ちの中の読み `call(読みの期限)` を打つ。受けた時点が待ちの期限 `deadline` より前の `StoreBusy` は `DEFERRED` にする。

    読みの期限は今と `deadline` のそれぞれに `progress.busy-timeout` を足した早いほう。`clock` は差し替えられるので、
    `store.read` が比べる `time.monotonic()` の時刻へ直して渡す。期限を過ぎて受けた `StoreBusy` とほかの例外は
    そのまま外へ出す。`call` の戻り値は `None` を含めてそのまま返す。"""
    busy = limits.seconds(store.BUSY_TIMEOUT)
    try:
        return call(time.monotonic() + busy + min(0.0, deadline - clock()))
    except store.StoreBusy:
        if clock() < deadline:
            return DEFERRED
        raise


def absorbed(
    call: Callable[[float], T], *, deadline: float, clock: Callable[[], float], sleep: Callable[[float], None], interval: float
) -> T:
    """`read_or_defer` が `DEFERRED` を返す間だけ、期限までの残りを越えない間隔を置いて読み直す。"""
    while True:
        got = read_or_defer(call, deadline, clock)
        if not isinstance(got, Deferred):
            return got
        sleep(min(interval, max(0.0, deadline - clock())))
