"""健全さの見張りの見るもの `idle-steps`（#7204）: ほとんど動かない AI の工程の数。

直近の期間にマージした Issue のうち、工程が動いた件数の割合が `ratio` 以下の工程を数える。数えるのは、Issue のモードの工程の定義に並ぶ、
AI を呼ぶ工程だけである。

- 直す工程（`fix`・`resolve` など。定義の `repair`）は、失敗が無ければ動かないのが正しいので数えない
- AI を呼ばない工程（承認・検証・デプロイの待ちなど）は、設定の無いリポジトリでは動かないのが正しいので数えない
- することが無くて省いた回（`skipped`）は、動いたと数えない

工程の定義は NDF が持ち、使う側のリポジトリでは直せないので、設定で有効にしたリポジトリだけで見る。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any, Optional

from ndf.contracts import limits
from ndf.domains.queue import merged_runs
from ndf.domains.queue.health import Asked, Reading
from ndf.domains.run import flow


def _count_steps(records: Iterable[Mapping[str, Any]]) -> tuple[Counter[str], Counter[str]]:
    """AI を呼ぶ工程ごとの、工程の定義に並ぶ件数と、そのうち動いた件数。"""
    planned: Counter[str] = Counter()
    ran: Counter[str] = Counter()
    for data in records:
        steps = {step["id"] for step in flow.load(data["mode"])["steps"] if "prompt" in step}
        planned.update(steps)
        ran.update(steps & {t["step"] for t in data["times"] if t["end"] and not t.get("skipped")})
    return planned, ran


def measure_health(asked: Asked) -> Optional[Reading]:
    """AI の工程ごとの動いた件数の割合を測り、ほとんど動かないものを数える。"""
    records = [data for data in merged_runs.merged_records(asked.main) if data.get("mode")]
    planned, ran = _count_steps(records)
    # 件数の少ない（まれなモードだけが持つ）工程は、割合が 1 件で大きく動くので数えない
    shares = {step: ran[step] / count for step, count in sorted(planned.items()) if count >= limits.value(merged_runs.POLICY, "count")}
    if not shares:
        return None
    idle = [step for step, share in shares.items() if asked.ratio is not None and share <= asked.ratio]
    return Reading(
        len(idle),
        (
            merged_runs.counted_line(len(records)),
            *(f"ほとんど動かない工程 {step}: {planned[step]} 件のうち {ran[step]} 件" for step in idle),
        ),
        parts={f"工程 {step} が動いた割合（%）": share * 100 for step, share in shares.items()},
    )
