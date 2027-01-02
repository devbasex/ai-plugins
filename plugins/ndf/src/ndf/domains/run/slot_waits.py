"""`ndf run` の工程の子（AI が打つテストと検査のコマンド）がテストのスロットを待った時間を、Issue ごとに読む（#6374）。

待つ実行はマーカーを置き（`ndf.testing.wait_marks`）、保存先は記録の保存先の `test-waits/<Issue の番号>/` である。

- `call_marks`: AI の呼び出しの間だけ保存先を子へ渡し、待った秒を返す関数を渡す（AI の時間の上限に数えない）
- `marks_env`: 検査のコマンドが同じ保存先へマーカーを置くための環境
- `is_testing`: 今の工程の子のテストがスロットの下で流れているか（AI の動きに数える。#8087）
- `waiting`: 今まさに待っていれば、記録の `waiting` と同じ形の待ち（`ndf run --status` の「テストのスロットの待機」）。外の負荷が高くて
  待つなら、理由に書く（#8210）
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ndf import slot_pool
from ndf.domains.run import children
from ndf.testing import check_waits, slots, wait_marks

FOLDER = "test-waits"
# 記録の `waiting` の種類（`order.waiting_text` が読む。記録には書かず、`ndf run --status` がマーカーから読む）
KIND = "test_slot"
OUTSIDE_TEXT = "外の負荷（検査のほかの作業が使う CPU）が高いので、下がるのを待っている"


def marks_folder(folder: Path, number: int) -> Path:
    """記録の保存先 `folder` の Issue `number` のマーカーの保存先。"""
    return folder / FOLDER / str(number)


def marks_env() -> dict[str, str]:
    """今の工程の子がマーカーを置く保存先の環境。Issue の工程の外なら空。"""
    place = children.issue_place()
    return {} if place is None else {wait_marks.ENV: str(marks_folder(*place))}


@contextmanager
def call_marks() -> Iterator[tuple[dict[str, str], Optional[Callable[[], float]]]]:
    """AI の呼び出し 1 回の間、子へ渡す環境と、子が待った秒の合計を返す関数を渡す。前の呼び出しのマーカーは数えないよう、入る前と出た後に消す。

    Issue の工程の外なら、空の環境と None を渡す。"""
    place = children.issue_place()
    if place is None:
        yield {}, None
        return
    path = marks_folder(*place)
    shutil.rmtree(path, ignore_errors=True)
    try:
        yield {wait_marks.ENV: str(path)}, lambda: wait_marks.paused_seconds(path)
    finally:
        shutil.rmtree(path, ignore_errors=True)


def is_testing() -> bool:
    """今の工程の子のテストが、スロットの下で流れているか。Issue の工程の外なら偽。"""
    place = children.issue_place()
    return place is not None and wait_marks.has_running(marks_folder(*place))


def waiting(folder: Path, number: int) -> Optional[dict[str, Any]]:
    """Issue `number` の子が今まさにテストのスロットを待っていれば、待ち（種類 `test_slot`・待ち始めた時刻・待つ理由とスロットを使っている実行の文）。待っていなければ None。"""
    path = marks_folder(folder, number)
    since = wait_marks.waiting_since(path) if path.is_dir() else None
    if since is None:
        return None
    holders = slot_pool.holders_text(slots.slots_location())
    reasons = [OUTSIDE_TEXT] if wait_marks.has_reason(path, check_waits.OUTSIDE) else []
    reasons += [f"使っている実行: {holders}"] if holders else []
    return {
        "kind": KIND,
        "issues": [],
        "since": datetime.fromtimestamp(since, timezone.utc).isoformat(timespec="seconds"),
        "reason": "。".join(reasons),
    }
