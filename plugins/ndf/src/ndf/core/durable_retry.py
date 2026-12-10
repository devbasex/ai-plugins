"""耐久の層（`ndf.core.durable`）のリトライと失敗の読みの部品のうち、DBOS を import せずに書けるもの（#5550）。

失敗した実行の要約の型 `Failure`、記録した例外の要約、ステップの記録の末尾の探し方、DBOS のログから例外の本文を落とすフィルターを持つ。
DBOS を呼ぶのは `ndf.core.durable` だけである。
"""

from __future__ import annotations

import base64
import copy
import io
import logging
import pickle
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


class RetriedError(Exception):
    """リトライの履歴（`DBOSMaxStepRetriesExceeded.errors`）に記録する、試行の例外の代わり。

    失敗の要約に使う型の名前と止まりの種類だけを持ち、本文を持たない（途中の試行の本文に資格情報や利用者のデータが入りうる）。
    """

    def __init__(self, type_name: str, kind: str | None) -> None:
        super().__init__(type_name, kind)
        self.type_name = type_name
        self.kind = kind


def _type_name(error: BaseException) -> str:
    return error.type_name if isinstance(error, RetriedError) else type(error).__name__


def _is_exceeded(error: BaseException) -> bool:
    return type(error).__name__ == EXCEEDED and isinstance(getattr(error, "errors", None), list)


def _keep(text: str) -> str:
    return text


def strip_retry_history(value: Any) -> Any:
    """上限を超えたリトライの例外なら、`errors` の各例外を型の名前と止まりの種類だけの `RetriedError` にした写しを返す。

    DBOS は試行のすべての例外を `errors` に入れて記録する。秘密の伏せ字の規則に当たらない本文も残さないため、記録へ書く前に落とす。
    ほかの値はそのまま返す。伏せ字は、書き出すすべての `RetriedError` に `encode` が掛ける。
    """
    if not isinstance(value, BaseException) or not _is_exceeded(value):
        return value
    stripped = copy.copy(value)
    stripped.errors = [  # type: ignore[attr-defined]
        e if isinstance(e, RetriedError) else RetriedError(_type_name(e), getattr(e, "kind", None))
        for e in value.errors  # type: ignore[attr-defined]
    ]
    return stripped


class _StrippingPickler(pickle.Pickler):
    """pickle が書くすべてのオブジェクト（辞書のキー・集合の要素・任意の属性の中も）で、上限超えの例外の試行の履歴を落とし、
    残す `RetriedError` の型の名前と止まりの種類に伏せ字を掛ける。

    `RetriedError` は、いま作ったものも、前の記録から読み直したものも、書き出すたびに伏せ字を通す。
    """

    def __init__(self, file: io.BytesIO, mask: Callable[[str], str]) -> None:
        super().__init__(file)
        self.mask = mask

    def reducer_override(self, obj: Any) -> Any:
        if isinstance(obj, RetriedError):
            kind = None if obj.kind is None else self.mask(str(obj.kind))
            return RetriedError, (self.mask(str(obj.type_name)), kind)
        if isinstance(obj, BaseException) and _is_exceeded(obj) and not all(isinstance(e, RetriedError) for e in obj.errors):  # type: ignore[attr-defined]
            return strip_retry_history(obj).__reduce_ex__(pickle.HIGHEST_PROTOCOL)
        return NotImplemented


def encode(data: Any, mask: Callable[[str], str] = _keep) -> str:
    """DBOS の既定の serializer と同じ形（pickle の base64）で書く。上限超えの例外は、どこに入っていても試行の履歴を落とす。

    `mask` は、書き出すすべての `RetriedError` の型の名前と止まりの種類に掛ける伏せ字。

    入れ物の型ごとにたどると、たどらない入れ物（辞書のキー・集合など）で履歴が残るため、pickle の書き出しの 1 か所で落とす。
    """
    buffer = io.BytesIO()
    _StrippingPickler(buffer, mask).dump(data)
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


def error_summary(error: BaseException | None) -> tuple[str, str | None, bool]:
    """例外の型の名前・止まりの種類・上限を超えたリトライか。読めない例外は `unknown`。"""
    if error is None:
        return "unknown", None, False
    inner = getattr(error, "errors", None)
    if _is_exceeded(error) and inner:
        kinds = {getattr(e, "kind", None) for e in inner}
        return _type_name(inner[-1]), kinds.pop() if len(kinds) == 1 else None, True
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
