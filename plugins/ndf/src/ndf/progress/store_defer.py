"""待ちの中の DB の読みで、待ちの上限の秒の中に受けた混雑（`StoreBusy`）を次の読み直しへ回す（#5550 の決定 2）。

呼び手は `ndf lanes wait`（`ndf.progress.plan.wait`）と `ndf progress wait`（`ndf.progress.run`）の待ちである。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

import tenacity

from ndf.contracts import limits
from ndf.progress import store

T = TypeVar("T")


def _read_deadline(deadline: float, clock: Callable[[], float]) -> float:
    """読みの期限。今と待ちの期限 `deadline` のそれぞれに `progress.busy-timeout` を足した早いほう。`clock` は差し替えられるので、
    `store.read` が比べる `time.monotonic()` の時刻へ直して渡す。"""
    return time.monotonic() + limits.seconds(store.BUSY_TIMEOUT) + min(0.0, deadline - clock())


def absorbed(
    call: Callable[[float], T], *, deadline: float, clock: Callable[[], float], sleep: Callable[[float], None], interval: float
) -> T:
    """待ちの中の読み `call(読みの期限)` を打ち、待ちの期限 `deadline` より前に受けた `StoreBusy` の間だけ読み直す。

    読み直す前は期限までの残りを越えない間隔で眠り、眠った後にも期限を確かめる。期限に達していれば新しい読みを始めず、
    最後に受けた `StoreBusy` を外へ出す。ほかの例外はそのまま外へ出し、`call` の戻り値は `None` を含めてそのまま返す。"""
    last: store.StoreBusy | None = None  # 期限で外へ出すのは最後の 1 件だけなので、前の例外とトレースバックは持たない

    def attempt() -> T:
        nonlocal last
        if last is not None and clock() >= deadline:  # 眠った後に期限へ達していれば、新しい読みを始めない
            raise last
        try:
            return call(_read_deadline(deadline, clock))
        except store.StoreBusy as exc:
            last = exc
            raise

    retrying = tenacity.Retrying(
        retry=tenacity.retry_if_exception_type(store.StoreBusy),
        stop=lambda _: clock() >= deadline,
        # 判定と眠る秒の間に期限をまたいでも負の秒を渡さない
        wait=lambda _: max(0.0, min(interval, deadline - clock())),
        sleep=sleep,
        reraise=True,
    )
    return retrying(attempt)
