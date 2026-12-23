"""外へ書く直前の確かめ（#7019）: `git push` と、GitHub・Redmine への書き込みを送る直前に、呼び手が置いた確かめを打つ。

確かめが例外を上げれば、その書き込みは送らない。何を確かめるかは呼び手（`ndf run` の工程）が決め、置いていなければ何もしない。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Optional

# 今の文脈の確かめ（Issue ごとのスレッドで別々に持つ）
_check: ContextVar[Optional[Callable[[], None]]] = ContextVar("ndf_outward_check", default=None)


@contextmanager
def checked_by(check: Optional[Callable[[], None]]) -> Iterator[None]:
    """この間に外へ書く直前ごとに `check` を打つ。None なら打たない（確かめそのものの書き込み）。"""
    token = _check.set(check)
    try:
        yield
    finally:
        _check.reset(token)


def before_write() -> None:
    """外へ書く直前に呼ぶ。確かめが上げた例外はそのまま抜ける。"""
    check = _check.get()
    if check is not None:
        check()
