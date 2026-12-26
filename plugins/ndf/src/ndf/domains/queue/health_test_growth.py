"""健全さの見張りの見るもの `test-growth`（#7202）: 約 30 日前と比べて、テストの件数が増えた割合（%）。

件数と遅いテストの秒は内訳に持ち、計画に残した前の記録の件数と比べる。約 30 日前の記録が無い間は、割合を決めずに件数だけを残す。
遅いテストは記録するだけで、しきい値と比べない。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from ndf.domains.queue import pr_ci
from ndf.domains.queue.health import Asked, Reading

COUNT = "テストの件数（件）"
# 計画に残す遅いテストの数。名前が長く、記録の日数だけ計画に重なるので少なくする
SLOW = 5
# 比べる記録の古さ。測りが止まっていて、この幅に記録が無ければ比べない
SPAN = timedelta(days=30)
SLACK = timedelta(days=7)


def month_ago(log: Sequence[Mapping[str, Any]], now: datetime) -> Optional[Mapping[str, Any]]:
    """件数のある記録のうち、`SPAN` 以上前で最も新しいもの。`SLACK` より余計に古ければ None。"""
    old = [seen for seen in log if COUNT in seen["parts"] and now - datetime.fromisoformat(seen["at"]) >= SPAN]
    return old[-1] if old and now - datetime.fromisoformat(old[-1]["at"]) <= SPAN + SLACK else None


def measure_health(asked: Asked) -> Reading:
    """テストの件数を数え、約 30 日前から増えた割合を測る。"""
    seen = pr_ci.read_pr_ci(asked.main)
    if not seen.tests:
        return Reading(None, (f"テストを測れない: {seen.why}",))
    count = len(seen.tests)
    slow = {f"遅いテスト `{name}`（秒）": seconds for name, seconds in pr_ci.largest(seen.tests, SLOW).items()}
    parts = {COUNT: count, **slow}
    before = month_ago(asked.log, datetime.now(timezone.utc))
    if before is None:
        said = f"テスト {count:,} 件。約 {SPAN.days} 日前の記録がたまるまで、増え方を決めない"
        return Reading(None, (said,), parts=parts)
    was = before["parts"][COUNT]
    return Reading((count - was) / was * 100, (f"テスト {count:,} 件。{before['at'][:10]} は {was:,} 件",), parts=parts)
