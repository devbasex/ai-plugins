"""`ndf run` の進み具合の行から、計画が読む Issue ごとの状態を決める。

動いている `ndf run` の記録が `queue.stall` の秒より長く変わっていなければ、止まり（`shape.STALLED`）とする（#5892）。
マージの前で先の PR やデフォルトブランチの CI の直しを待っている（記録の `waiting`）間は、止まりとしない（#6271）。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from ndf.contracts import limits
from ndf.domains.queue.judge_materials import unmet_text
from ndf.domains.queue.shape import CHECK_MISSING, NEWER_VERSION, STALLED
from ndf.domains.run import flow, stops

# 動いている `ndf run` を止まりとして扱う、記録が変わらない秒
STALL = "queue.stall"
# 状態の語・工程・理由
State = tuple[Optional[str], Optional[str], Optional[str]]


def stalled_reason(row: Mapping[str, Any], now: datetime) -> Optional[str]:
    """進み具合の 1 行（`report.status_row`）が、動いているのに記録が `queue.stall` の秒より長く変わっていなければ、その理由。
    マージの順番を待っている行と、ほかは None。"""
    if row["result"] != flow.RUNNING or not row.get("updated_at") or row.get("waiting"):
        return None
    idle = (now - datetime.fromisoformat(row["updated_at"])).total_seconds()
    limit = limits.seconds(STALL)
    if idle < limit:
        return None
    return f"工程 {row['step']} が {idle / 60:.0f} 分進んでいない（上限 {limit / 60:.0f} 分。最後に変わった時刻 {row['updated_at']}）"


def confirmed_faults(rows: Sequence[Mapping[str, Any]], notes: Mapping[int, Mapping[str, Any]]) -> dict[int, Mapping[str, Any]]:
    """今の止まりの原因が NDF のコードにあると記録から確かめられる Issue と、その止まりの記録（`stops.NDF_FAULT`。#6075）。

    `rows` は進み具合の行、`notes` は止まりの記録（`stops.read`）。人の停止・新しいバージョンのための止まりと、
    今の停止理由と違う理由で書かれた前の止まりの記録は入らない。"""
    stopped = {int(r["name"][1:]): r["reason"] for r in rows if r["result"] == flow.STOPPED and NEWER_VERSION not in r}
    return {n: note for n, note in notes.items() if note["kind"] == stops.NDF_FAULT and n in stopped and stopped[n] == note["detail"]}


def read_states(
    rows: Sequence[Mapping[str, Any]], numbers: Sequence[int], alive: Callable[[int], bool], unseen: Collection[int] = ()
) -> dict[int, State]:
    """Issue ごとの `ndf run` の状態。`rows` は進み具合の行（`report.progress_rows`）、`unseen` は必須のチェックが現れずに止まった
    記録（`stops.CHECK_MISSING`）のある Issue。

    `alive`（このプロセスが起動した `ndf run` が動いているか）が真なら、止まりのほかは記録に関わらず流している。"""
    found = {int(r["name"][1:]): r for r in rows}
    now = datetime.now(timezone.utc)
    return {number: _progress_state(found.get(number), alive(number), now, number in unseen) for number in numbers}


def _progress_state(row: Optional[Mapping[str, Any]], alive: bool, now: datetime, unseen: bool) -> State:
    idle = None if row is None else stalled_reason(row, now)
    if row is not None and idle is not None:
        return STALLED, row.get("step"), idle
    if alive:
        return flow.RUNNING, None, None
    if row is None:
        return flow.STOPPED, None, "ndf run が記録を残さずに終わった"
    if row["result"] == flow.PARTIAL:
        return flow.PARTIAL, row.get("step"), unmet_text(row)
    if NEWER_VERSION in row:
        return NEWER_VERSION, row["step"], row["reason"]
    if row["result"] == flow.STOPPED and unseen:
        return CHECK_MISSING, row["step"], row["reason"]
    return row["result"], row["step"], row["reason"]
