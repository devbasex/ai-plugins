"""耐久の層（`ndf.core.durable`）のリトライと失敗の読みの部品のうち、DBOS を import せずに書けるもの（#5550）。

失敗した実行の要約の型 `Failure`、記録した例外の要約、ステップの記録の末尾の探し方、DBOS のログから例外の本文を落とすフィルターを持つ。
DBOS を呼ぶのは `ndf.core.durable` だけである。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any
from dataclasses import dataclass

# DBOS がリトライの上限を超えたときに記録する例外の型の名前（中の例外の並びを `errors` に持つ）
EXCEEDED = "DBOSMaxStepRetriesExceeded"


@dataclass(frozen=True)
class Failure:
    """`ERROR` で終わった実行の記録の要約。

    `function_id` は fork の起点（失敗したステップの番号。ステップの外の例外なら最後の番号 + 1、ステップが無ければ None）、
    `step` は失敗したステップの名前（ステップの外なら空）。`error_type` は例外の型の名前、`kind` は例外の止まりの種類、
    `retried` はリトライの上限を超えたか。例外の本文は持たない（資格情報が入りうる）。
    """

    workflow_id: str
    function_id: int | None
    step: str
    error_type: str
    kind: str | None
    retried: bool


def error_summary(error: BaseException | None) -> tuple[str, str | None, bool]:
    """例外の型の名前・止まりの種類・上限を超えたリトライか。読めない例外は `unknown`。"""
    if error is None:
        return "unknown", None, False
    inner = getattr(error, "errors", None)
    if type(error).__name__ == EXCEEDED and isinstance(inner, list) and inner:
        kinds = {getattr(e, "kind", None) for e in inner}
        return type(inner[-1]).__name__, kinds.pop() if len(kinds) == 1 else None, True
    return type(error).__name__, getattr(error, "kind", None), False


def summarize_failure(workflow_id: str, last: Mapping[str, Any] | None, run_error: BaseException | None) -> Failure:
    """`ERROR` の実行の要約。`last` は最後のステップの記録（無ければ None）、`run_error` は実行の状態に記録した例外。

    最後のステップが例外を持てば、そのステップを起点にする。持たなければステップの外の例外として最後の番号 + 1 を、
    ステップが無ければ None を起点にし、例外は実行の状態から読む。
    """
    if last is not None and last["error"] is not None:
        return Failure(workflow_id, int(last["function_id"]), str(last["function_name"]), *error_summary(last["error"]))
    start = None if last is None else int(last["function_id"]) + 1
    return Failure(workflow_id, start, "", *error_summary(run_error))


def last_offset(has: Callable[[int], bool]) -> int:
    """行がある最後のオフセット（`has(0)` が真であること）。1・3・7…と広げ、行のある所と無い所の間を二分探索する。"""
    found, probe = 0, 1
    while has(probe):
        found, probe = probe, probe * 2 + 1
    while probe - found > 1:
        middle = (found + probe) // 2
        if has(middle):
            found = middle
        else:
            probe = middle
    return found


class QuietExceptions(logging.Filter):
    """DBOS のログの例外の本文とトレースを落とし、例外の連鎖のクラスの名前だけを本文の後ろに足す。

    DBOS のリトライの警告は `exc_info` を付けて出る。`StoreBusy` の元の例外の本文には SQL とバインド値が入りうる。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if record.exc_info and record.exc_info[1] is not None:
            names: list[str] = []
            seen: set[int] = set()  # 循環する連鎖でも止める
            error: BaseException | None = record.exc_info[1]
            while error is not None and id(error) not in seen:
                seen.add(id(error))
                names.append(type(error).__name__)
                error = error.__cause__ or error.__context__
            record.msg = f"{record.getMessage()}（{' ← '.join(names)}）"
            record.args = None
        record.exc_info = None
        record.exc_text = None
        return True
