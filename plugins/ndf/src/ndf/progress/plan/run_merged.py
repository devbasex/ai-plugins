"""計画を進める耐久ワークフロー（`ndf.progress.plan.run`）が読む、実行中の作業と PR のマージの記録の読み方（#3097・#4304）。

`run` から切り出した読み口で、実行中の作業の並び（`_live`）・最後に動いた時刻（`last_moved`）・マージの記録の数え方
（`merge_recorded`・`merge_counted`）・触る場所を外す・比較へ戻す作業の選び方（`merged_rows`。#4304 の I6）を持つ。
計画とレーンのステートマシンを読む（DB を読む）ので判断のモジュールではない。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ndf.contracts import result
from ndf.core.plan import steps as plan_steps
from ndf.progress import lane, model, stages, store
from ndf.progress.lane import launch, liveness

# PR のマージの記録として数えるステップ（工程「Pull Request」の `pr-merge`、デプロイの `release`）とマージの語（#4304 の I6）
MERGE_STEPS = ("pr-merge", "release")
MERGE_COUNTED = (plan_steps.MERGED, plan_steps.ALREADY)
# スプリントのステートマシンのステップの記録と、工程の開き直しの事象の種類
STEP_EVENT = model.rules()[("sprint", "step_recorded")].kind
REOPENED = stages.REOPENED_EVENT


def _live(view: lane.PlanView, rows: dict[str, list[lane.LaneRow]]) -> list[tuple[str, lane.LaneRow]]:
    """実行中の作業を、計画のレーンの順・レーンの中の順に `(レーン名, 作業)` で並べる。"""
    return [(name, r) for name in view.lanes for r in rows[name] if r.active]


def last_moved(conn: Any, view: lane.PlanView, rows: dict[str, list[lane.LaneRow]]) -> dict[str, str]:
    """実行中の行を持つレーンの、最後に動いた時刻（その行の事象とスプリントのステートマシンの事象の最後の時刻。#2585）。"""
    out = {}
    for name in view.lanes:
        row = liveness.running_row(rows[name])
        if row is None or row.sprint_id is None:
            continue
        lane_at = [e.at for e in store.read_events(conn, view.lanes[name].machine_id) if e.draft.row_key == row.key]
        times = lane_at + [e.at for e in store.read_events(conn, row.sprint_id)]
        if times:
            out[name] = max(times).isoformat()
    return out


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


def merged_rows(conn: Any, view: lane.PlanView, rows: dict[str, list[lane.LaneRow]]) -> list[tuple[str, str, str, bool]]:
    """触る場所を外す・比較へ戻す実行中の作業の（レーン, 作業, スプリントの ID, 戻すか）。開発ループの作業は返さない（#4304 の I6）。

    外すのは、数えるマージの記録があり、まだ外していない作業。戻すのは、外してあるのに数えるマージの記録が無い（工程が
    開き直された）作業。"""
    out = []
    for name, row in _live(view, rows):
        if row.sprint_id is None or launch.loop_of(name, row) is not None:
            continue
        counted, held = merge_counted(store.read_events(conn, row.sprint_id)), (name, row.key) in view.released
        if counted != held:
            out.append((name, row.key, row.sprint_id, held))
    return out
