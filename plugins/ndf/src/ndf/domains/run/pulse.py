"""工程の中の動きを、`ndf run` の記録の最後に変わった時刻へ映す（#6211）。

記録は工程の境目でしか変わらないので、`ndf supervisor` は長い工程（build・merge）と固まった工程を見分けられなかった。
工程の間は `watch_step` が見張りを置き、待つ口（子の AI・検査のコマンド・CI・merge queue の待ち）が読んだ状態の値を `seen` へ渡す。
値が前と変われば動いたとみなし、前に映してから上限の設定 `run.pulse` の `seconds` が経っていれば `on_move` を打つ
（記録の時刻を進め、ロックを延ばす。毎回は書かない）。見張りの外（`ndf supervisor` の判断の AI など）では何もしない。
"""

from __future__ import annotations

import time
from collections.abc import Hashable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, Optional

from ndf.contracts import limits

LIMIT = "run.pulse"
# まだ値を読んでいない（最初の値は比べる元にするだけで、動きに数えない）
_UNSEEN = object()
# 経過を測る時計（テストが差し替える）
clock: Callable[[], float] = time.monotonic


class _Watch:
    """1 つの工程の見張り。`moved` は前に映してから値が変わったか。"""

    def __init__(self, on_move: Callable[[], None]) -> None:
        self.on_move, self.last, self.moved, self.at = on_move, _UNSEEN, False, clock()

    def seen(self, sign: Hashable) -> None:
        if self.last is _UNSEEN:
            self.last = sign
            return
        if sign != self.last:
            self.last, self.moved = sign, True
        if self.moved and clock() - self.at >= limits.seconds(LIMIT):
            self.moved, self.at = False, clock()
            self.on_move()


# 今の工程の見張り（Issue ごとのスレッドで別々に持つ）
_current: ContextVar[Optional[_Watch]] = ContextVar("ndf_run_pulse", default=None)


@contextmanager
def watch_step(on_move: Callable[[], None]) -> Iterator[None]:
    """この間に `seen` へ渡る値の変化を、`run.pulse` の秒に 1 回まで `on_move` で知らせる。"""
    token = _current.set(_Watch(on_move))
    try:
        yield
    finally:
        _current.reset(token)


def seen(sign: Hashable) -> None:
    """待つ口が読んだ状態の値 `sign`。見張りの外では何もしない。"""
    found = _current.get()
    if found is not None:
        found.seen(sign)


def watched() -> bool:
    """今の工程に見張りがあるか（見張りの外では、待つ口が状態を読まなくてよい）。"""
    return _current.get() is not None
