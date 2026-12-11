"""待ちの行の表示と行の終わりの知らせ（#4050 の Task 8）。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from ndf.contracts import limits
from ndf.core.actors import TURN_END
from ndf.progress import lane, model, plan, run_view, store
from ndf.progress.lane import launch, liveness, machine, waits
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


# --- 待機レーンの見え方（#5151 の Task 8。受け入れ条件 11） ---------------------------------------------------


def _with_standby(monkeypatch):
    """`machine.lanes_of` が `waits.standby_of` で待機レーンを載せる形（除外を有効にするタスクの形）に差し替える。"""
    real = machine.lanes_of
    calls = []

    def lanes_of(view, rows):
        calls.append(view.name)
        got = real(view, rows)
        found = {launch.view_wrapper(view, n): waits.standby_of(view, rows, n).waits for n in view.lanes}
        found = {w: ws for w, ws in found.items() if ws}
        held = tuple((w, tuple((x.reason, x.key) for x in ws)) for w, ws in found.items())
        return machine.PlanLanes(got.key, got.lanes, got.readable, held)

    monkeypatch.setattr(machine, "lanes_of", lanes_of)
    return calls


def _held_three(st, end_a=False):
    """a の行が実行中、`after: [a]` の b の行が実装の待ち、c が起動できる計画。`end_a` なら a の行を終える（b は待機のまま）。"""
    with store.transaction(st) as conn:
        decls = [_decl("a", [[1]]), _decl("b", [[2]], after=("a",)), _decl("c", [[3]], touches=("src/c",))]
        pid = plan.create_plan(conn, REPO, _doc(*decls), True)
    a = _run_sprint(st, pid, "a", "r1", "sa", outcome=None)
    b = _run_sprint(st, pid, "b", "r1", "sb", outcome=None)
    with store.transaction(st) as conn:
        lane.hold_phases(conn, b, [lane.HoldItem("実装", "implement", ("a",))])
        if end_a:
            lane.end_row(conn, a, "completed", "workflow")
    return pid


def _probed(st, pid):
    found = liveness.Probes(wrapper_name=lambda name: f"w-{name}", wrappers=lambda: {}, sprint=lambda sid: None)
    with store.transaction(st) as conn:
        return plan.status(conn, pid, datetime.now(UTC), found)


def test_5151_status_shows_the_standby_reason_and_leaves_the_standby_lane_out_of_the_machine_lanes(opened, monkeypatch):
    """待機レーン b の行に待機の理由とキーが載り、マシンの数（lanes）は待機レーンを除き、standby・total が載る。
    自分の計画の待機の判定（`lanes_of`）は 1 回だけで、集計と行の表示が同じ結果を使う。"""
    calls = _with_standby(monkeypatch)
    pid = _held_three(opened)
    out = _probed(opened, pid)
    assert len(calls) == 1
    lanes = {i["lane"]: i for i in out["items"]}
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, pid)
    key = str(next(r for r in rows["b"] if r.holding).held_seq)
    assert lanes["b"]["standby"] == [{"reason": "phase", "key": key}]
    assert "standby" not in lanes["a"] and "standby" not in lanes["c"]
    got = out["metrics"]["machine"]
    assert (got["lanes"], got["standby"], got["total"]) == (1, 1, 2)


def test_5151_status_leaves_a_released_phase_wait_in_the_standby_until_the_lane_enters_the_phase(opened):
    """受け入れ条件 11: `lanes_of` が待機を載せるので、既定のままでも待機レーン b は数から外れる。待ちが解けても（a が終わっても）
    b の行が `row_entered` を書くまでは待機のままである。"""
    pid = _held_three(opened, end_a=True)
    out = _probed(opened, pid)
    lanes = {i["lane"]: i for i in out["items"]}
    assert [w["reason"] for w in lanes["b"]["standby"]] == ["phase"]
    got = out["metrics"]["machine"]
    assert (got["lanes"], got["standby"], got["total"]) == (0, 1, 1)


@pytest.mark.parametrize(("total_cap", "wait"), [(None, None), (1, "machine-total")])
def test_5151_machine_waits_applies_the_total_cap_to_a_lane_that_starts_a_row(opened, monkeypatch, total_cap, wait):
    """上限 1・倍率 2 で稼働 0・待機 1 なら、残りうる数 + 1 が 2 ちょうどで c は待たない。残りうる数の上限が 1 なら machine-total で待つ。"""
    _with_standby(monkeypatch)
    pid = _held_three(opened, end_a=True)
    monkeypatch.setattr(machine, "cap", lambda *a, **k: 1)
    if total_cap is not None:
        monkeypatch.setattr(machine, "total_cap", lambda limit: total_cap)
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, pid)
    got, summary = plan.machine_waits(view, rows, {}, True)
    assert (summary["lanes"], summary["standby"], summary["total"]) == (0, 1, 1)
    if wait is None:
        assert "c" not in got
    else:
        assert got["c"] == {"reason": "machine-total", "machine_lanes": 0, "cap": 1, "unreadable": [], "standby": 1, "total": 1}


def test_5151_machine_waits_with_a_broken_factor_reports_the_error_without_waits(opened, monkeypatch):
    pid = _held_three(opened)

    def broken(limit):
        raise limits.LimitsError("倍率が壊れている")

    monkeypatch.setattr(machine, "total_cap", broken)
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, pid)
    got, summary = plan.machine_waits(view, rows, {}, True)
    assert got == {} and "倍率が壊れている" in summary["error"]


def test_5350_the_summary_of_a_phase_wait_ends_with_the_turn_end_signal():
    """条件 1: フェーズの待ちの要約の末尾は、`/goal` の終わりの条件と同じターンを終える文（定数）である。"""
    held = {"stage": ["実装"], "waiting": {"implement": ["a"]}}
    got = run_view.phase_report("progress", {}, run_view.PhaseChoice(held=held))
    assert got["summary"].endswith(TURN_END) and got["metrics"]["held"] == held and "next" not in got
