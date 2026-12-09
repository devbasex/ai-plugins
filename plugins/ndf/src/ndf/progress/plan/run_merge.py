"""PR のマージの記録の読み方（#4304 の I6）。スプリントのステートマシンの事象から、触る場所を外す作業を決める材料を数える。

DB は読まない。事象の並びと 1 件の記録を受けて真偽を返す。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ndf.contracts import result
from ndf.core.plan import steps as plan_steps
from ndf.progress import model, stages

# PR のマージの記録として数えるステップ（工程「Pull Request」の `pr-merge`、デプロイの `release`）とマージの語（#4304 の I6）
MERGE_STEPS = ("pr-merge", "release")
MERGE_COUNTED = (plan_steps.MERGED, plan_steps.ALREADY)
# スプリントのステートマシンのステップの記録と、工程の開き直しの事象の種類
STEP_EVENT = model.rules()[("sprint", "step_recorded")].kind
REOPENED = stages.REOPENED_EVENT


def merge_recorded(payload: Mapping[str, Any]) -> bool:
    """ステップの記録 1 件が PR のマージの記録か: 数えるステップの結果が ok で、`metrics.merge` がマージ済みの語。

    回答の待ちの記録は結果を持たず、止まったステップの結果は ok でないので数えない。"""
    report = payload.get("report")
    if payload.get("step") not in MERGE_STEPS or not isinstance(report, dict):
        return False
    metrics = report.get("metrics")
    return report.get("status") == result.OK and isinstance(metrics, dict) and metrics.get("merge") in MERGE_COUNTED


def merge_counted(events: Sequence[model.Event]) -> bool:
    """スプリントの事象に、数える PR のマージの記録があるか。直近の工程の開き直し（どの工程のものでも）より前の記録は数えない。

    開き直しは過去の事象を消さないので、事象を番号の順に読み、開き直しで数え直す。マージを先送りした記録（`deferred`）と
    値の無い記録は数えない（外すのが遅れるだけで、重なる触る場所を見落とす側には倒れない）。"""
    counted = False
    for ev in events:
        if ev.draft.kind == REOPENED:
            counted = False
        elif ev.draft.kind == STEP_EVENT and ev.draft.payload is not None and merge_recorded(ev.draft.payload):
            counted = True
    return counted
