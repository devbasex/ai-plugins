"""計画のレーンの行でスプリントを始めて終えるテストの共通部品（`ndf.progress.plan` のテストが使う）。"""

from __future__ import annotations

from typing import Any, Optional

from ndf.progress import lane, model, plan, store
from plan_decls import REPO


def run_sprint(st: Any, pid: str, lane_name: str, key: str, name: str, outcome: Optional[str] = "completed") -> str:
    """レーン `lane_name` の行 `key` でスプリント `name` を始め、`outcome` があれば終える。スプリントの ID を返す。"""
    with store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, pid)
        sid = store.create_machine(conn, ("sprint", REPO, name), view.lanes[lane_name].machine_id, None, [])
        lane.start_row(conn, pid, lane_name, key, sid)
        if outcome is not None:
            lane.end_row(conn, sid, outcome, "workflow")
    return sid


def reserve_phase(st: Any, pid: str, lane_name: str, act: str = "next:reserved:1") -> None:
    """レーン `lane_name` の実行中の行のフェーズの待ちを、待機を出る手の予約（`standby_left`）で覆う。待ちの解けた行が次のフェーズへ
    入るには、耐久ワークフローが書くこの予約が必要である（`lane._unreserved_release`。#5151）。"""
    with store.transaction(st) as conn:
        _view, rows = lane.read_view(conn, pid)
        row = next(r for r in rows[lane_name] if r.state == lane.RUNNING)
        covers = [{"reason": lane.PHASE_WAIT, "key": str(row.held_seq)}]
        body = {"lane": lane_name, "row": row.key, "act": act, "covers": covers, "child": None}
        plan._append(conn, pid, [model.EventDraft("standby_left", model.WORKFLOW_ACTOR, lane_name, payload=body)])
