"""判断 Adapter が返す 1 回の実行結果。"""

from __future__ import annotations

from typing import Any, NamedTuple

from ndf.adapters.claude import Failure


class Reply(NamedTuple):
    answer: Any = None
    raw: str = ""
    cost: float = 0.0
    error: str | None = None
    failure: Failure | None = None
    seconds: float | None = None
