"""健全さの見張りの見るもの `pr-ci-time`（#7202）: PR の CI が始まってからすべて終わるまでの時間（分）。

成功した直近の数回の中央値で測る。1 回の値は実行機の混み具合で揺れるためである。目標は既定を持たず、設定に書いたリポジトリだけで起票する。
ジョブの時間切れの近さは別の見張り（`ci_time`）が見る。
"""

from __future__ import annotations

import statistics

from ndf.domains.queue import pr_ci
from ndf.domains.queue.health import MOST_PARTS, Asked, Reading


def measure_health(asked: Asked) -> Reading:
    """全体の時間の中央値と、時間の長いジョブ・手順・遅いテストを測る。"""
    seen = pr_ci.read_pr_ci(asked.main)
    if not seen.passes:
        return Reading(None, (seen.why,))
    each = "・".join(f"`{one.commit[:8]}` {one.minutes:.1f} 分" for one in seen.passes)
    steps = pr_ci.longest_medians([one.steps for one in seen.passes], MOST_PARTS)
    slow = pr_ci.largest(seen.tests, MOST_PARTS)
    return Reading(
        statistics.median(one.minutes for one in seen.passes),
        (
            f"PR の CI が成功した直近 {len(seen.passes)} 回: {each}",
            *(f"手順 {name}: {minutes:.1f} 分" for name, minutes in steps.items()),
            *(f"遅いテスト `{name}`: {seconds:.1f} 秒" for name, seconds in slow.items()),
            *([f"テストを測れない: {seen.why}"] if seen.why else []),
        ),
        parts={f"ジョブ {name}（分）": m for name, m in pr_ci.longest_medians([one.jobs for one in seen.passes], MOST_PARTS).items()},
    )
