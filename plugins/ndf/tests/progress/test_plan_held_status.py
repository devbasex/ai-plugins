"""待ちの行の表示と行の終わりの知らせ（#4050 の Task 8）。"""

from __future__ import annotations

from datetime import UTC, datetime

from ndf.contracts.lane_wait import TURN_END
from ndf.progress import lane, model, plan, run_view, store
from plan_decls import REPO, doc
from plan_decls import decl as _decl
from plan_rows import run_sprint as _run_sprint


def _doc(*lanes, **extra):
    return doc(*lanes, rules=["develop へ出す"], **extra)


def _two(st):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, _doc(_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",))), True)


def _held_pair(st):
    """a の行が実行中で、`after: [a]` の b の行が実装の待ちに入った計画（計画の ID, a のスプリント, b のスプリント）。"""
    with store.transaction(st) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[1]]), _decl("b", [[2]], after=("a",))), True)
    a = _run_sprint(st, pid, "a", "r1", "sa", outcome=None)
    b = _run_sprint(st, pid, "b", "r1", "sb", outcome=None)
    with store.transaction(st) as conn:
        lane.hold_phases(conn, b, [lane.HoldItem("実装", "implement", ("a",))])
    return pid, a, b


def _status_lanes(st, pid):
    with store.transaction(st) as conn:
        out = plan.status(conn, pid, datetime.now(UTC))
    return {i["lane"]: i for i in out["items"]}


def test_status_shows_touches_and_the_wait_of_a_held_row_until_it_enters_the_implementation(opened):
    pid, a, b = _held_pair(opened)
    lanes = _status_lanes(opened, pid)
    assert lanes["a"]["touches"] == ["src/a"] and lanes["b"]["touches"] == ["src/a"]
    held = lanes["b"]["rows"][0]["held"]
    assert held["phase"] == ["implement"] and held["waiting"] == {"implement": ["a"]} and held["stage"] == ["実装"]
    assert datetime.fromisoformat(held["since"]) <= datetime.now(UTC)
    assert "held" not in lanes["a"]["rows"][0] and lanes["b"]["rows"][0]["phase"] is None
    # 実装を始める前に conductor が落ちて next を打ち直した行も待ちのまま
    with store.transaction(opened) as conn:
        lane.record_resumed(conn, b, "conductor")
    assert _status_lanes(opened, pid)["b"]["rows"][0]["held"]["since"] == held["since"]
    # 待つ先は読むときの最新の計画で求め直す
    with store.transaction(opened) as conn:
        lane.end_row(conn, a, "completed", "workflow")
    assert _status_lanes(opened, pid)["b"]["rows"][0]["held"]["waiting"] == {"implement": []}
    with store.transaction(opened) as conn:
        draft = model.EventDraft(lane.ROW_ENTERED, "conductor", "r1", payload={"phase": "implement", "stage": "実装", "review": False})
        lane.checked_write(conn, pid, "b", [draft])
    row = _status_lanes(opened, pid)["b"]["rows"][0]
    assert "held" not in row and row["phase"] == "implement"


def test_end_row_writes_one_lane_row_ended_to_the_plan(opened):
    pid = _two(opened)
    sid = _run_sprint(opened, pid, "a", "r1", "sa")
    with store.transaction(opened) as conn:
        lane.end_row(conn, sid, "completed", "conductor")  # 終わった行の打ち直しは書かない
        view, events = lane.read_plan(conn, pid)
    ended = [e.draft for e in events if e.draft.kind == "lane_row_ended"]
    assert [(d.row_key, d.actor, d.payload) for d in ended] == [("a", "workflow", {"lane": "a", "row": "r1", "outcome": "completed"})]


def test_5350_the_summary_of_a_phase_wait_ends_with_the_turn_end_signal():
    """条件 1: フェーズの待ちの要約の末尾は、`/goal` の終わりの条件と同じターンを終える合図（定数）である。"""
    held = {"stage": ["実装"], "waiting": {"implement": ["a"]}}
    got = run_view.phase_report("progress", {}, run_view.PhaseChoice(held=held))
    assert got["summary"].endswith(TURN_END) and got["metrics"]["held"] == held and "next" not in got
