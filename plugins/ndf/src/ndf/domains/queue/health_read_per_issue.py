"""健全さの見張りの見るもの `read-per-issue`（#7204）: Issue 1 件あたりの、AI に新しく読ませた量（千トークン）。

値は、直近の期間にマージした Issue の中央値（大きい 1 件に引かれない）。内訳は、工程が動いた Issue の、工程ごとの中央値。
"""

from __future__ import annotations

import statistics
from typing import Optional

from ndf.domains.queue import merged_runs
from ndf.domains.queue.health import Asked, Reading
from ndf.domains.run import report


def measure_health(asked: Asked) -> Optional[Reading]:
    """1 件あたりの読ませた量と、工程ごとの内訳を測る。"""
    records = merged_runs.merged_records(asked.main)
    if not records:
        return None
    reads = {data["issue"]: merged_runs.kilo_read(data) for data in records}
    used = [{"name": data["issue"], "step_usage": report.step_usage(data["times"])} for data in records]
    return Reading(
        statistics.median(reads.values()),
        (merged_runs.counted_line(len(records)), merged_runs.most_line("読ませた量の多い Issue（千トークン）", reads)),
        parts={f"工程 {row['step']} の中央値（千トークン）": row["new_read_median"] / 1000 for row in report.per_step(used, ("step",))},
    )
