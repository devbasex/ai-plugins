"""棚卸しの AI が操作だけと回答した Issue に、運用の Issue のラベル（`operation.LABEL`）を付ける（#7176）。

見分けるのは AI、付けるのはスクリプトである。棚卸しが見てよい Issue（本人の担当か担当者のいない、範囲の中の開いた Issue）の外の番号には、
AI が回答しても付けない。
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any, NamedTuple, Optional

from ndf.domains.backlog import actions
from ndf.domains.queue import authors
from ndf.domains.queue.scope import is_issue, parse_scope
from ndf.domains.run import operation
from ndf.domains.run.trackers import Tracker, scope_covers


class Labeled(NamedTuple):
    """ラベルを付けた Issue の番号と、知らせる文（付けられなかった理由。無ければ None）。"""

    numbers: list[int]
    note: Optional[str] = None


def visible_rows(tracker: Tracker, numbers: Collection[int], scope: Optional[str]) -> list[dict[str, Any]]:
    """`numbers` のうち、棚卸しが見てよい Issue の一覧の行。`scope` は棚卸しが見てよい範囲（`sub_scope.stocktake_scope`）。"""
    me, limit = tracker.my_id(), None if scope is None else parse_scope(scope)

    def visible(row: dict[str, Any]) -> bool:
        held = authors.holders(row)
        return (me is None or not held or me in held) and (limit is None or scope_covers(limit, row))

    return [r for r in tracker.open_rows() if is_issue(r) and r["number"] in numbers and visible(r)]


def label_operations(tracker: Tracker, numbers: Collection[int], scope: Optional[str]) -> Labeled:
    """`numbers` のうち、棚卸しが見てよい、ラベルの無い Issue にラベルを付ける。`scope` は棚卸しが見てよい範囲（`sub_scope.stocktake_scope`）。"""
    if not numbers:
        return Labeled([])

    def put(row: dict[str, Any]) -> None:
        tracker.add_label(row["number"], operation.LABEL)

    rows = [r for r in visible_rows(tracker, numbers, scope) if operation.LABEL not in {label["name"] for label in r["labels"]}]
    done, failed = actions.each_number(rows, put)
    why = "・".join(f"{tracker.ref(f['number'])}（{f['error']}）" for f in failed)
    return Labeled(done, f"運用の Issue のラベルを付けられなかった Issue: {why}" if failed else None)
