"""`ndf run` の進み具合の行から、計画が読む Issue ごとの状態を決める。

動いている `ndf run` の記録が `queue.stall` の秒より長く変わっていなければ、止まり（`shape.STALLED`）とする（#5892）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from ndf.contracts import limits
from ndf.domains.queue.judge_materials import unmet_text
from ndf.domains.queue.shape import NEWER_VERSION, STALLED
from ndf.domains.run import flow

# 動いている `ndf run` を止まりとして扱う、記録が変わらない秒
STALL = "queue.stall"
# 状態の語・工程・理由
State = tuple[Optional[str], Optional[str], Optional[str]]


def stalled_reason(row: Mapping[str, Any], now: datetime) -> Optional[str]:
    """進み具合の 1 行（`report.status_row`）が、動いているのに記録が `queue.stall` の秒より長く変わっていなければ、その理由。ほかは None。"""
    if row["result"] != flow.RUNNING or not row.get("updated_at"):
        return None
    idle = (now - datetime.fromisoformat(row["updated_at"])).total_seconds()
    limit = limits.seconds(STALL)
    if idle < limit:
        return None
    return f"工程 {row['step']} が {idle / 60:.0f} 分進んでいない（上限 {limit / 60:.0f} 分。最後に変わった時刻 {row['updated_at']}）"


def read_states(rows: Sequence[Mapping[str, Any]], numbers: Sequence[int], alive: Callable[[int], bool]) -> dict[int, State]:
    """Issue ごとの `ndf run` の状態。`rows` は進み具合の行（`report.progress_rows`）。

    `alive`（このプロセスが起動した `ndf run` が動いているか）が真なら、止まりのほかは記録に関わらず流している。"""
    found = {int(r["name"][1:]): r for r in rows}
    now = datetime.now(timezone.utc)
    return {number: _progress_state(found.get(number), alive(number), now) for number in numbers}


def _progress_state(row: Optional[Mapping[str, Any]], alive: bool, now: datetime) -> State:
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
    return row["result"], row["step"], row["reason"]
