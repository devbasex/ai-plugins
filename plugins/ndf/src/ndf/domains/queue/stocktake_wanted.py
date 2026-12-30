"""棚卸しと確かめ待ちの Issue（承認の済んでいない内容がある Issue）の間に入る（#7674）。

棚卸しの AI は、確かめ待ちの Issue を題だけで見て、計画に入れたい番号を回答の `wanted` で返す。選ばれただけでは計画に入れず、進め方
（`run.issue_admission`）へ渡して、確かめと、必要なら本人の承認へ回す。選ばれなかった Issue では、確かめの AI を起動しない。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.domains.queue.stocktake_operations import visible_rows
from ndf.domains.run import issue_admission, issue_approval
from ndf.domains.run.spend import Spend
from ndf.domains.run.trackers import Tracker

# Issue ごとの確かめの覚え（`issue_admission.admit` の `kept`）を次の棚卸しへ残すファイル
KEPT = "stocktake-checked.json"


class Admitted(NamedTuple):
    """選ばれた Issue ごとの結果の行（`issue`・`admitted`・流さない理由 `why`）と、確かめの AI の使用量と、知らせる文（無ければ None）。"""

    rows: list[dict[str, Any]]
    spent: Spend = Spend()
    note: Optional[str] = None


def waiting_among(tracker: Tracker, numbers: Collection[int]) -> set[int]:
    """`numbers` のうち、確かめ待ちの Issue。`ndf issues` と同じ検証で見分け、検証できないものも確かめ待ちとする。"""
    now = datetime.now(UTC)
    return {n for n in set(numbers) if issue_approval.look_at(tracker, n, now).state is not issue_approval.State.OK}


def admit_wanted(desk: issue_admission.Desk, wanted: Collection[int], scope: Optional[str], folder: Path) -> Admitted:
    """確かめ待ちの番号 `wanted` のうち、棚卸しが見てよい開いた Issue を進め方へ渡す。`folder` は確かめの覚えを残すディレクトリ。"""
    if not wanted:
        return Admitted([])
    path = folder / KEPT
    kept: dict[str, Any] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    rows, spent = [], Spend()
    for number in sorted(r["number"] for r in visible_rows(desk.issues, wanted, scope)):
        got = issue_admission.admit(desk, number, kept.setdefault(str(number), {}))
        path.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
        spent = sum((used for used, _account in got.calls), spent)
        rows.append({"issue": number, "admitted": got.base is not None, "why": got.why})
    return Admitted(rows, spent)


def checked_text(rows: Collection[dict[str, Any]], shown: Callable[[int], str]) -> Optional[str]:
    """選ばれた確かめ待ちの Issue の、確かめの結果の文。無ければ None。"""
    said = "・".join(f"{shown(r['issue'])} {'流してよい' if r['admitted'] else r['why']}" for r in rows)
    return f"確かめへ回した {len(rows)} 件: {said}" if rows else None
