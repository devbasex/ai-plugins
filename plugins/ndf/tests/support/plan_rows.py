"""計画のレーンの行でスプリントを始めて終えるテストの共通部品（`ndf.progress.plan` のテストが使う）。"""

from __future__ import annotations

from typing import Any, Optional

from ndf.progress import lane, store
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
