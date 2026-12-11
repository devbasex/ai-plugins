"""実装の待ちと開始を排他の中で決める `_begin_locked` の今の振る舞い（#4050 の決定 2・5・6）。

Git は打たず、排他の外で読んだ値（`_Fetched`）を直接渡す。DB は `opened`（SQLite と PostgreSQL の両方）で流す。
"""

from __future__ import annotations

from ndf.progress import definition, lane, plan, store
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc
from plan_rows import reserve_phase

_BASE = lane.BaseRef("origin", "main", "origin/main")


def _waiting_pair(st):
    """b の after が a を指し、touches が重なる計画で、a と b の行を始める。"""
    decls = [_decl("a", [[1]], touches=("src/a",)), _decl("b", [[2]], touches=("src/a",), after=("a",))]
    with store.transaction(st) as conn:
        pid = plan.create_plan(conn, REPO, _doc(*decls), True)
        view, _ = lane.read_plan(conn, pid)
    sids = {}
    for name in ("a", "b"):
        with store.transaction(st) as conn:
            sids[name] = store.create_machine(conn, ("sprint", REPO, f"s{name}"), view.lanes[name].machine_id, None, [])
        with store.transaction(st) as conn:
            lane.start_row(conn, pid, name, "r1", sids[name])
    return pid, sids["a"], sids["b"]


def _begin(st, sid, got, stage="実装"):
    with store.transaction(st) as conn:
        return lane._begin_locked(conn, sid, stage, got)


def _hold(st, sid, items):
    with store.transaction(st) as conn:
        return lane.hold_phases(conn, sid, items)


def _row(st, pid, name="b"):
    with store.transaction(st) as conn:
        return lane.read_view(conn, pid)[1][name][0]


def _kinds(st, pid, name="b"):
    with store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, pid)
        return [e.draft.kind for e in store.read_events(conn, view.lanes[name].machine_id)]


def _end(st, sid):
    with store.transaction(st) as conn:
        lane.end_row(conn, sid, "completed", "workflow")


IMPL = definition.implementation_phase()


def test_a_new_wait_returns_the_item_with_the_fetched_base_and_writes_nothing(opened):
    pid, _a, b = _waiting_pair(opened)
    before = _kinds(opened, pid)
    got = _begin(opened, b, lane._Fetched(_BASE, "sha1"))
    assert got == lane.HoldResult(held=lane.HoldItem("実装", IMPL, ("a",), None, base="main", ref="origin/main", base_sha="sha1"))
    assert _kinds(opened, pid) == before


def test_a_new_wait_without_the_fetched_base_retries(opened):
    pid, _a, b = _waiting_pair(opened)
    before = _kinds(opened, pid)
    assert _begin(opened, b, lane._Fetched()) is None
    assert _begin(opened, b, lane._Fetched(None, "sha1")) is None
    assert _begin(opened, b, lane._Fetched(_BASE, None)) is None
    assert _kinds(opened, pid) == before


def test_a_row_still_waiting_returns_the_first_base_of_the_hold_without_reading_git(opened):
    pid, _a, b = _waiting_pair(opened)
    first = _begin(opened, b, lane._Fetched(_BASE, "sha1")).held
    _hold(opened, b, [first])
    before = _kinds(opened, pid)
    # 待ち続ける行は排他の外で Git を読まず、記録した最初の待ちの値で同じ HoldItem を組む
    again = _begin(opened, b, lane._Fetched(), stage="実装2")
    assert again == lane.HoldResult(held=lane.HoldItem("実装2", IMPL, ("a",), None, base="main", ref="origin/main", base_sha="sha1"))
    # 排他の外で読んだ値があっても、待ち続ける行は記録の値を使う
    other = lane._Fetched(lane.BaseRef("up", "dev", "up/dev"), "sha9")
    assert _begin(opened, b, other).held == lane.HoldItem("実装", IMPL, ("a",), None, base="main", ref="origin/main", base_sha="sha1")
    assert _kinds(opened, pid) == before


def test_a_row_holding_without_a_recorded_base_returns_none_for_the_base_fields(opened):
    _pid, _a, b = _waiting_pair(opened)
    _hold(opened, b, [lane.HoldItem("実装", IMPL, ("a",))])
    assert _begin(opened, b, lane._Fetched()) == lane.HoldResult(held=lane.HoldItem("実装", IMPL, ("a",)))


def test_a_row_with_no_wait_and_no_hold_enters_without_drift(opened):
    pid, a, _b = _waiting_pair(opened)
    assert _begin(opened, a, lane._Fetched()) == lane.HoldResult(enter=True, drift=None)
    row = _row(opened, pid, "a")
    assert row.implementing and not row.awaiting_review
    assert _kinds(opened, pid, "a").count(lane.ROW_ENTERED) == 1


def test_a_row_with_no_wait_and_no_hold_but_a_fetched_sha_retries(opened):
    pid, a, _b = _waiting_pair(opened)
    before = _kinds(opened, pid, "a")
    assert _begin(opened, a, lane._Fetched(_BASE, "sha1")) is None
    assert _kinds(opened, pid, "a") == before


def test_a_cleared_wait_without_the_fetched_sha_retries(opened):
    pid, a, b = _waiting_pair(opened)
    _hold(opened, b, [_begin(opened, b, lane._Fetched(_BASE, "sha1")).held])
    _end(opened, a)
    reserve_phase(opened, pid, "b")
    before = _kinds(opened, pid)
    assert _begin(opened, b, lane._Fetched()) is None
    assert _kinds(opened, pid) == before


def test_a_cleared_wait_without_a_reservation_stays_held_and_writes_nothing(opened):
    # 待機を出る手の予約が無い行は、待ちが解けても入らず、書いてある待ちを返す（消えた待機レーンを起動し直した後に解けた場合。#5151）
    pid, a, b = _waiting_pair(opened)
    _hold(opened, b, [_begin(opened, b, lane._Fetched(_BASE, "sha1")).held])
    _end(opened, a)
    before = _kinds(opened, pid)
    got = _begin(opened, b, lane._Fetched(_BASE, "sha2", []))
    assert got is not None and got.record is not None and got.record["seq"] == _row(opened, pid).held_seq
    assert _kinds(opened, pid) == before and not _row(opened, pid).implementing


def test_a_cleared_wait_without_a_reservation_returns_the_hold_before_reading_git(opened):
    # 予約を待つ行の next は、Git（取得・参照・差分）を打たずに書いてある待ちを返す（#5151）
    pid, a, b = _waiting_pair(opened)
    _hold(opened, b, [_begin(opened, b, lane._Fetched(_BASE, "sha1")).held])
    _end(opened, a)

    def no_git():
        raise AssertionError("Git を読んだ")

    with store.transaction(opened) as conn:
        got = lane.begin_implementation(conn, b, "実装", lane.GitReader(no_git, no_git))
    assert got is not None and got.record is not None and got.record["seq"] == _row(opened, pid).held_seq


def test_a_cleared_wait_with_no_touched_change_enters_with_an_empty_drift(opened):
    pid, a, b = _waiting_pair(opened)
    _hold(opened, b, [_begin(opened, b, lane._Fetched(_BASE, "sha1")).held])
    _end(opened, a)
    reserve_phase(opened, pid, "b")
    got = _begin(opened, b, lane._Fetched(_BASE, "sha2", ["docs/y.md"]))
    assert got == lane.HoldResult(enter=True, drift=[])
    row = _row(opened, pid)
    assert row.implementing and not row.awaiting_review and row.drift == ()


def test_a_cleared_wait_with_a_touched_change_waits_for_the_review(opened):
    pid, a, b = _waiting_pair(opened)
    _hold(opened, b, [_begin(opened, b, lane._Fetched(_BASE, "sha1")).held])
    _end(opened, a)
    reserve_phase(opened, pid, "b")
    got = _begin(opened, b, lane._Fetched(_BASE, "sha2", ["src/a/x.py", "docs/y.md"]))
    assert got == lane.HoldResult(review=True, drift=["src/a/x.py"])
    row = _row(opened, pid)
    assert row.awaiting_review and row.drift == ("src/a/x.py",)
    # 開始を記録した行の打ち直しは書かずに確認待ちを返す
    assert _begin(opened, b, lane._Fetched()) == lane.HoldResult(review=True, drift=["src/a/x.py"])
    assert _kinds(opened, pid).count(lane.ROW_ENTERED) == 1


def test_a_cleared_wait_with_an_unreadable_diff_waits_for_the_review_with_null(opened):
    pid, a, b = _waiting_pair(opened)
    _hold(opened, b, [_begin(opened, b, lane._Fetched(_BASE, "sha1")).held])
    _end(opened, a)
    reserve_phase(opened, pid, "b")
    assert _begin(opened, b, lane._Fetched(_BASE, "sha2", None)) == lane.HoldResult(review=True, drift=None)
    assert _row(opened, pid).awaiting_review


def test_the_entered_record_carries_the_phase_stage_and_the_first_base(opened):
    pid, a, b = _waiting_pair(opened)
    _hold(opened, b, [_begin(opened, b, lane._Fetched(_BASE, "sha1")).held])
    _end(opened, a)
    reserve_phase(opened, pid, "b")
    _begin(opened, b, lane._Fetched(_BASE, "sha2", ["src/a/x.py"]), stage="実装")
    with store.transaction(opened) as conn:
        view, _ = lane.read_plan(conn, pid)
        entered = [e.draft.payload for e in store.read_events(conn, view.lanes["b"].machine_id) if e.draft.kind == lane.ROW_ENTERED]
    assert entered[-1] == {"phase": IMPL, "stage": "実装", "review": True, "drift": ["src/a/x.py"], "base_sha": "sha1"}
    # 終わった行は書かずに終わった状態を返す
    assert _begin(opened, a, lane._Fetched()) == lane.HoldResult(ended="completed")


def test_a_row_without_wait_records_only_phase_stage_and_review(opened):
    pid, a, _b = _waiting_pair(opened)
    _begin(opened, a, lane._Fetched(), stage="実装")
    with store.transaction(opened) as conn:
        view, _ = lane.read_plan(conn, pid)
        entered = [e.draft.payload for e in store.read_events(conn, view.lanes["a"].machine_id) if e.draft.kind == lane.ROW_ENTERED]
    assert entered == [{"phase": IMPL, "stage": "実装", "review": False}]
    # 開始を記録した行の打ち直しは書かずに入ったを返す
    assert _begin(opened, a, lane._Fetched()) == lane.HoldResult(enter=True, drift=None)
    assert _kinds(opened, pid, "a").count(lane.ROW_ENTERED) == 1
