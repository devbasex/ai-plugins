"""待ちの解けた行がフェーズへ入る境（`lane.enter_phase`。#4050・#5151）。

待ちの行は待機レーンとして稼働中の数から外れるので、待ちが解けても、待機を出る手の予約（`standby_left`）に覆われるまで入らず、
書いてある待ちを返す。予約は耐久ワークフローが起動の許可を通して書く。テストでは `plan_rows.reserve_phase` が代わりに書く。
DB は `opened`（SQLite と PostgreSQL の両方）で流す。
"""

from __future__ import annotations

from ndf.progress import lane, plan, store
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc
from plan_rows import reserve_phase, run_sprint


def _two_running(st):
    """同じリポジトリの 2 本のレーン a・b の 1 行目を始めた計画（触る場所と Issue は重ならない）。"""
    with store.transaction(st) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[1]]), _decl("b", [[2]], touches=("src/b",))), True)
    return pid, run_sprint(st, pid, "a", "r1", "sa", None), run_sprint(st, pid, "b", "r1", "sb", None)


def _enter(st, sid, phase, stage="工程", paths=None):
    with store.transaction(st) as conn:
        return lane.enter_phase(conn, sid, stage, phase, paths)


def _hold(st, sid, items):
    with store.transaction(st) as conn:
        return lane.hold_phases(conn, sid, items)


def _row_b(st, pid):
    with store.transaction(st) as conn:
        return lane.read_view(conn, pid)[1]["b"][0]


def test_a_held_row_stops_holding_when_it_enters_and_an_ended_row_is_reported(opened):
    pid, a, b = _two_running(opened)
    _enter(opened, a, "spec", paths=["docs/*.md"])
    _hold(opened, b, [_enter(opened, b, "spec", "確定仕様化", ["docs/a.md"]).held])
    _enter(opened, a, "verify")
    reserve_phase(opened, pid, "b")
    assert _enter(opened, b, "spec", "確定仕様化", ["docs/a.md"]) == lane.HoldResult(enter=True)
    row = _row_b(opened, pid)
    assert not row.holding and lane.phase_of(row) == "spec"
    with store.transaction(opened) as conn:
        lane.end_row(conn, b, "cancelled", "workflow")
    assert _enter(opened, b, "verify") == lane.HoldResult(ended="cancelled")


def test_a_row_registering_the_same_path_waits_until_the_first_leaves_the_spec(opened):
    pid, a, b = _two_running(opened)
    _enter(opened, a, "spec", paths=["docs/a.md"])
    got = _enter(opened, b, "spec", "確定仕様化", ["docs/a.md"])
    assert got == lane.HoldResult(held=lane.HoldItem("確定仕様化", "spec", ("a/r1",), ("docs/a.md",)))
    held = _hold(opened, b, [got.held]).record
    _enter(opened, a, "verify")
    # 登録を変えずに競合相手がフェーズを出て待ちが解けても、予約が無ければ登録を持たない next は入らず、元の待ちを返す（#5151）
    before = _row_b(opened, pid)
    unreserved = _enter(opened, b, "spec", "確定仕様化")
    assert not unreserved.enter and unreserved.record is not None and unreserved.record["seq"] == held["seq"]
    after = _row_b(opened, pid)
    assert after.holding and after.entered_seq == before.entered_seq and lane.phase_of(after) is None
    reserve_phase(opened, pid, "b")
    # 待ちから起動し直した next（登録を持たない）は、保存済みの登録で入る
    assert _enter(opened, b, "spec", "確定仕様化") == lane.HoldResult(enter=True)
    assert _row_b(opened, pid).spec_paths == ("docs/a.md",)


def test_a_cleared_wait_without_a_reservation_stays_held_and_writes_nothing(opened):
    """消えた待機レーンを `/goal` で起動し直した後に待ちが解けても、予約が無ければ入らず、書いてある待ちを返す。

    予約を待つ行が競合しないパスで登録し直すと、新しい登録で待ちを書き直す。耐久ワークフローの待機の判定は、書き直した登録で
    待ちが解けたと読み、待機を出る手を作れる（前の登録の競合相手が終わるのを待たない。#5151）。"""
    pid, a, b = _two_running(opened)
    _enter(opened, a, "spec", paths=["docs/a.md"])
    held = _hold(opened, b, [_enter(opened, b, "spec", "確定仕様化", ["docs/a.md"]).held]).record
    before = _row_b(opened, pid)
    got = _enter(opened, b, "spec", "確定仕様化", ["docs/b.md"])
    assert not got.enter and got.record is not None and got.record["seq"] > held["seq"]
    row = _row_b(opened, pid)
    assert row.held_paths == ("docs/b.md",) and lane.phase_of(row) is None
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, pid)
    standby = lane.waits.standby_of(view, rows, "b")
    assert standby.waits and set(standby.released) == set(standby.waits)
    # 同じ登録でもう一度入ろうとしても書き直さない
    again = _enter(opened, b, "spec", "確定仕様化", ["docs/b.md"])
    assert again.record is not None and again.record["seq"] == got.record["seq"]
    # 登録し直した後に競合相手がフェーズを出ても、予約が無ければ登録を持たない next は入らない
    _enter(opened, a, "verify")
    last = _enter(opened, b, "spec", "確定仕様化")
    assert not last.enter and last.record is not None and last.record["seq"] == got.record["seq"]
    after = _row_b(opened, pid)
    assert after.holding and after.entered_seq == before.entered_seq and lane.phase_of(after) is None
