"""健全さの見張りの見るもののうち、`ndf run` の記録から数えるもの（#7204）の材料: 直近の期間にマージした Issue の記録。

記録はこのマシンの clone のものだけなので、ほかのマシンで流した Issue は数えない。即時修正（PR から始まる記録）も数えない。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ndf.contracts import limits
from ndf.core import places
from ndf.domains.run import lock, queue_slot, record, report, spend

POLICY = "queue.health-runs"
# 根拠に名前を並べる Issue の数の上限
TOP = 3


def period_start() -> datetime:
    """数える期間の始まり。"""
    return datetime.now(timezone.utc) - timedelta(seconds=limits.seconds(POLICY))


def _merged_after(data: dict[str, Any], start: datetime) -> bool:
    return any(t["step"] == queue_slot.FREEING and t["ok"] and datetime.fromisoformat(t["end"]) >= start for t in data["times"] if t["end"])


def merged_records(main: Path) -> list[dict[str, Any]]:
    """直近の期間にマージした Issue の記録（番号の順）。最少の件数に足りなければ空。"""
    start = period_start()
    found = [
        data
        for data in report.issue_records(places.resolve("ndf-run", main))
        if record.QUICK_FIX not in data and data[spend.TOKENS] is not None and _merged_after(data, start)
    ]
    return found if len(found) >= limits.value(POLICY, "count") else []


def counted_line(count: int) -> str:
    """根拠の、どの記録を何件数えたかの行。"""
    days = limits.seconds(POLICY) / timedelta(days=1).total_seconds()
    return f"マシン {lock.machine()} の記録で、直近 {days:g} 日にマージした Issue {count} 件"


def kilo_read(data: dict[str, Any]) -> float:
    """記録の Issue の、AI に新しく読ませた量（千トークン）。"""
    return spend.new_read(data) / 1000


def most_line(name: str, values: dict[int, float]) -> str:
    """根拠の、値の大きい Issue を並べた行。"""
    top = sorted(values.items(), key=lambda row: -row[1])[:TOP]
    return f"{name}: {'・'.join(f'#{number}（{value:,.1f}）' for number, value in top)}"
