"""計画のレーンの行でスプリントを始めて終えるテストの共通部品（`ndf.progress.plan` のテストが使う）。"""

from __future__ import annotations

from typing import Any, Optional

from ndf.progress import lane, model, plan, store
from plan_decls import REPO


def row_sprint(conn: Any, pid: str, lane_name: str, key: str, repo: str = REPO) -> str:
    """行 `<レーン>/<行>` のスプリント（正規の名前とレーンの親を持つステートマシン）を作り、ID を返す。あれば作らずに返す。"""
    view, _ = lane.read_plan(conn, pid)
    name = lane.sprint_name(view.name, lane_name, key)
    sid = model.machine_id("sprint", repo, name)
    if store.read_machine(conn, sid) is None:
        store.create_machine(conn, ("sprint", repo, name), view.lanes[lane_name].machine_id, None, [])
    return sid


def start_row_sprint(conn: Any, pid: str, lane_name: str, key: str, repo: str = REPO) -> str:
    """行のスプリントを作り（`row_sprint`）、行を実行中にする。スプリントの ID を返す。"""
    sid = row_sprint(conn, pid, lane_name, key, repo)
    lane.start_row(conn, pid, lane_name, key, sid)
    return sid


def record_start(conn: Any, pid: str, lane_name: str, key: str, sprint_id: str) -> None:
    """行へ確かめずに ID を記録して実行中にする（`start_row` が断る前の NDF が残した、行のスプリントを指さない記録を模す）。"""
    payload = {"sprint_id": sprint_id, "gated": True}
    lane.checked_write(conn, pid, lane_name, [model.EventDraft("row_started", "conductor", key, payload=payload)])


def answer_without_row(conn: Any, pid: str, key: str, result: str, reason: str, by: str) -> None:
    """作業を持たない回答を計画にだけ記録する（`answer_request` が断る前の NDF が残した記録を模す）。"""
    payload = {"result": result, "reason": reason, "by": by, "row": None, "sprint_id": None}
    plan._append(conn, pid, [model.EventDraft("request_answered", "organizer", key, reason=reason, payload=payload)])


def run_sprint(st: Any, pid: str, lane_name: str, key: str, outcome: Optional[str] = "completed") -> str:
    """レーン `lane_name` の行 `key` を始め、`outcome` があれば終える。行のスプリントの ID を返す。"""
    with store.transaction(st) as conn:
        sid = start_row_sprint(conn, pid, lane_name, key)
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
