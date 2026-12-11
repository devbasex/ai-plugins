"""判断が待機を出る手を先に並べる（#5151 の Task 14。受け入れ条件 3・5・6・9・10）。

判断（`run_decide`）は DB を使わずに確かめる。写しの `standby`・`waiting` を直接与える。
"""

from __future__ import annotations

import dataclasses

import pytest

from ndf.progress.plan import run_decide
from ndf.progress.plan.run_decide import Done, Launch, Observe, Policy, RunState, Sleep

POLICY = Policy(poll=30.0, attempts=2)


def _step(state, done):
    nxt = run_decide.decide(POLICY, state, done)
    return nxt.act, nxt.state


def _item(lane_name="b", sid="sb", seq=7, covers=(("approval", "q1"),), requests=("q1",), reserved=None, route="launch"):
    return {
        "lane": lane_name,
        "row": "r1",
        "sid": sid,
        "seq": seq,
        "covers": [list(c) for c in covers],
        "requests": list(requests),
        "reserved": reserved,
        "spent": [],
        "vanished": False,
        "route": route,
    }


def _leave_snap(standby=(), waiting=(), wakeable=(), idle=(), state="running", running=(("a", "r1", "sa"),)):
    snap = run_decide.snapshot(state, False, list(wakeable), [list(r) for r in running])
    snap = run_decide.with_halts(run_decide.with_stalls(snap, []), [])
    snap = run_decide.with_idle(snap, list(idle), 1, 4)
    return run_decide.with_standby(snap, list(standby), list(waiting))


def _leave_of(item, **extra):
    return run_decide.Leave(
        lane=item["lane"],
        row=item["row"],
        sprint=item["sid"],
        seq=item["seq"],
        covers=tuple(tuple(c) for c in item["covers"]),
        requests=tuple(item["requests"]),
        reserved=item["reserved"],
        route=item["route"],
        **extra,
    )


def test_5151_a_leave_is_ordered_before_starting_a_row_and_assigning_from_the_idle_list():
    """受け入れ条件 3・6: 同じ周に待機を出る手・行を始める手・割り当てがあれば、待機を出る手が先で、行を始める手がその次になる。"""
    snap = _leave_snap([_item()], wakeable=[["c", "r1"]], idle=[(9, 1)])
    act, state = _step(RunState(), Done(Observe(), snap))
    assert act == _leave_of(_item(), left=POLICY.attempts)
    assert act.key == run_decide._next_key("sb", 7)
    act, state = _step(state, Done(act, {"ok": True, "sent": True, "launched": True, "tried": 5, "detail": "起動した"}))
    assert act == Launch("c", "r1")


def test_5151_a_leave_waiting_for_the_cap_stops_starting_rows_and_assigning_in_that_cycle_only():
    """受け入れ条件 5・6: 稼働上限の待ちで返った周は、失敗に数えず、行を始める手と割り当てを打たない。次の読み直しでもう一度待機を出る手から始める。"""
    snap = _leave_snap([_item()], wakeable=[["c", "r1"]], idle=[(9, 1)])
    act, state = _step(RunState(), Done(Observe(), snap))
    waited = {"ok": False, "sent": False, "waiting": {"reason": "machine-lanes"}, "detail": "上限"}
    act, state = _step(state, Done(act, waited))
    assert act == Sleep(30.0) and state.standby_waited and state.failed == () and state.attempts == ()
    act, state = _step(state, Done(act, None))
    act, state = _step(state, Done(Observe(), snap))
    assert not state.standby_waited and isinstance(act, run_decide.Leave)


@pytest.mark.parametrize("cause", ["vanished", "partial"])
def test_5151_a_returned_reservation_reads_the_plan_again_before_starting_a_row(cause):
    """予約を戻した周は、古い写しから行を始める手を選ばず、計画を読み直す（戻した待ちの回復を先に並べる。#5151 の r8-1）。"""
    snap = _leave_snap([_item(reserved="next:sb:3")], wakeable=[["c", "r1"]], idle=[(9, 1)])
    act, state = _step(RunState(), Done(Observe(), snap))
    act, state = _step(state, Done(act, {"ok": True, "sent": False, cause: True, "detail": "予約を戻した"}))
    assert isinstance(act, Observe) and state.failed == ()


@pytest.mark.parametrize("reason", ["lock", "in-flight"])
def test_5151_a_leave_waiting_for_the_lock_or_the_check_does_not_stop_the_other_acts(reason):
    """排他の待ち `lock` と確認の待ち `in-flight` の周は、行を始める手を止めない。"""
    snap = _leave_snap([_item()], wakeable=[["c", "r1"]])
    act, state = _step(RunState(), Done(Observe(), snap))
    act, state = _step(state, Done(act, {"ok": False, "sent": False, "waiting": {"reason": reason}, "detail": "待つ"}))
    assert act == Launch("c", "r1") and not state.standby_waited and state.failed == ()


def test_5151_a_cap_wait_stops_starting_and_assigning_but_keeps_the_goal_relaunch():
    """受け入れ条件 10: 稼働上限で待った周でも、`/goal` の入れ直しは残る（行を始める手と割り当てだけが止まる）。"""
    snap = _leave_snap([_item()], wakeable=[["c", "r1"]], idle=[(9, 1)])
    snap = run_decide.with_stalls(snap, [], relaunch=[("d", "r1", "sd")])
    act, state = _step(RunState(), Done(Observe(), snap))
    waited = {"ok": False, "sent": False, "waiting": {"reason": "machine-total"}, "detail": "上限"}
    act, state = _step(state, Done(act, waited))
    assert act == Launch("d", "r1", goal="sd")
    act, state = _step(state, Done(act, {"ok": True, "detail": "起動した"}))
    assert act == Sleep(30.0)


def test_5151_a_cancelled_plan_makes_no_leave_and_still_cancels_the_running_sprint():
    """受け入れ条件 10: 止めた（中止の）計画では待機を出る手を作らず、実行中のスプリントを中止させる手を打つ。"""
    snap = _leave_snap([_item()], state="cancelled")
    act, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Launch("a", "r1", cancel="sa")


def test_5151_the_same_answer_launches_once_and_a_reserved_leave_is_checked_once_per_cycle():
    """受け入れ条件 9: 打った周の同じ手は 1 回だけ。予約の記録が残る次の周は、同じキーの手で確認する（受領を確かめるため）。"""
    first = _leave_snap([_item()])
    act, state = _step(RunState(), Done(Observe(), first))
    key = act.key
    act, state = _step(state, Done(act, {"ok": True, "sent": True, "launched": True, "tried": 5, "detail": "起動した"}))
    assert act == Sleep(30.0) and key in state.started
    act, state = _step(state, Done(act, None))
    reserved = _leave_snap([_item(reserved=key)])
    act, state = _step(state, Done(Observe(), reserved))
    assert isinstance(act, run_decide.Leave) and act.key == key and act.reserved == key
    act, state = _step(state, Done(act, {"ok": False, "sent": False, "waiting": {"reason": "in-flight"}, "detail": "待つ"}))
    assert act == Sleep(30.0)


def test_5151_a_leave_failure_is_counted_with_the_limit_of_its_route():
    """返送を試す手は `deliver_attempts` 回、続きの起動だけの手は `attempts` 回で尽き、知らせの種類が違う。"""
    policy = Policy(poll=30.0, attempts=1, deliver_attempts=2, deliver_grace=60.0)
    snap = _leave_snap([_item(route="launch")])
    nxt = run_decide.decide(policy, RunState(), Done(Observe(), snap))
    failed = {"ok": False, "sent": True, "tried": 3, "detail": "断られた"}
    after = run_decide.decide(policy, nxt.state, Done(nxt.act, failed))
    assert after.state.failed == (nxt.act.key,) and after.state.final == ()
    assert [(u.kind, u.key) for u in after.state.unreported] == [("launch_failed", nxt.act.key)]
    deliver = _leave_snap([_item(route="deliver")])
    nxt = run_decide.decide(policy, RunState(), Done(Observe(), deliver))
    assert nxt.act.left == 2
    after = run_decide.decide(policy, nxt.state, Done(nxt.act, failed))
    assert after.state.failed == () and after.state.count(nxt.act.key) == 1


def test_5151_a_lane_whose_wrapper_vanished_is_relaunched_by_the_goal_while_a_wait_remains():
    """消えた待機レーン: 待ちが残るレーンは回答済みでも回答の後の起動をせず `/goal` を入れ直す。すべて解けたレーンは `Leave` が代わるので回復の手を作らない。"""
    lost = {"lane": "b", "row": "r1", "sid": "sb", "seq": 3, "awaiting": True, "answered_seq": 6, "kind": "lost"}
    snap = _leave_snap(waiting=["sb"])
    snap = dataclasses.replace(run_decide.Snapshot.of(snap), works=[lost]).as_dict()
    act, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Launch("b", "r1", goal="sb", recovery=True)
    standing = dataclasses.replace(run_decide.Snapshot.of(_leave_snap([_item()])), works=[lost]).as_dict()
    act, _ = _step(RunState(), Done(Observe(), standing))
    assert isinstance(act, run_decide.Leave)


def test_5151_a_paused_plan_still_lets_a_running_standby_lane_leave():
    """区切りで止めた計画でも、実行中の待機レーンは待機を出る手で行を終えられる（実行中の行は終わりまで流す）。"""
    act, _ = _step(RunState(), Done(Observe(), _leave_snap([_item()], state="paused")))
    assert act == _leave_of(_item(), left=POLICY.attempts)


def test_5151_a_request_covered_by_a_reservation_is_not_resent_by_the_usual_delivery():
    """予約で覆った承認は、画面へ渡した後も予約の `row_resumed` が揃うまで普段の返送（`Deliver`）へ戻さない。"""
    policy = Policy(poll=30.0, attempts=2, deliver_grace=0.0)
    base = run_decide.with_progress(_leave_snap(), [("q1", "b", "r1", True, False, False)])
    covered = run_decide.with_standby(base, [], [], covered=["q1"])
    assert run_decide.decide(policy, RunState(), Done(Observe(), covered)).act == Sleep(30.0)
    assert run_decide.decide(policy, RunState(), Done(Observe(), base)).act == run_decide.Deliver("q1", "b", "r1")


def test_5151_a_waiting_lane_whose_wrapper_vanished_gets_the_goal_without_a_resume_instruction():
    """消えた待機レーン: 再開の指示が無くても、待ちが残るままラッパーが消えたレーン（写しの `lost`）は `/goal` を入れ直す。"""
    snap = run_decide.with_standby(_leave_snap(), [], ["sb"], lost=[("b", "r1", "sb")])
    act, _ = _step(RunState(), Done(Observe(), snap))
    # 打つ直前とハブの処理の時に対象が動いていれば置き換えない（`lost`）。キーは `/goal` の入れ直しと同じ
    assert act == Launch("b", "r1", goal="sb", lost=True) and act.key == Launch("b", "r1", goal="sb").key


def test_5151_a_vanished_standby_lane_that_spent_the_goal_relaunches_is_reported_and_kept_open_while_lost():
    """消えた待機レーン: `/goal` の入れ直しが起動できた回数で尽きたら、止まり（`standby_lost`）として知らせる。レーンが `lost` に残る間は閉じない。"""
    snap = run_decide.with_standby(_leave_snap(), [], ["sb"], lost=[("b", "r1", "sb")])
    key = Launch("b", "r1", goal="sb", lost=True).key
    tries = tuple(run_decide.LaunchTry("b", "r1", key, True, "起動した") for _ in range(POLICY.attempts))
    act, state = _step(RunState(history=tries), Done(Observe(), snap))
    assert isinstance(act, run_decide.Report) and act.kind == "lane_stalled" and act.key == "stall:b/r1:standby_lost"
    assert "ラッパーが消え" in act.detail
    opened = dataclasses.replace(run_decide.Snapshot.of(snap), stall_requests=[["req-1", "b", act.key]], judged=True).as_dict()
    assert not any(isinstance(a, run_decide.Withdraw) for a in run_decide._withdrawable(run_decide.Snapshot.of(opened)))
    back = dataclasses.replace(run_decide.Snapshot.of(opened), lost=[], waiting=[]).as_dict()
    assert run_decide._withdrawable(run_decide.Snapshot.of(back)) == [run_decide.Withdraw("b", "req-1", act.key)]


def test_5151_a_spent_leave_of_a_paused_plan_is_reported():
    """区切りで止めた計画でも、待機を出る手の尽きた起動（`launch_failed`）は知らせる（待機レーンの行も終わりまで流すため）。"""
    act, state = _step(RunState(), Done(Observe(), _leave_snap([_item()], state="paused")))
    assert isinstance(act, run_decide.Leave)
    act, state = _step(state, Done(act, {"ok": False, "sent": False, "final": True, "detail": "起動できない"}))
    assert isinstance(act, run_decide.Report) and act.kind == "launch_failed" and act.key == state.failed[0]


def test_5151_a_carried_work_makes_no_leave():
    """再開の指示で分類を持ち越した作業（工程の処理がまだ動いている）には、待機を出る手を作らない。"""
    carried = {"lane": "b", "row": "r1", "sid": "sb", "seq": 3, "awaiting": False, "answered_seq": 0, "kind": "carry"}
    snap = dataclasses.replace(run_decide.Snapshot.of(_leave_snap([_item()])), works=[carried]).as_dict()
    act, _ = _step(RunState(), Done(Observe(), snap))
    assert not isinstance(act, run_decide.Leave)


def test_5151_a_failure_before_sending_is_counted_and_reported_when_spent():
    """打つ前の失敗（索引を書けない）も 1 回数え、尽きたら知らせる。待ち・古い写しとは区別する。"""
    snap = _leave_snap([_item()])
    act, state = _step(RunState(), Done(Observe(), snap))
    broken = {"ok": False, "detail": "マシンの計画の索引を書けない: 書き込めない"}
    act, state = _step(state, Done(act, broken))
    key = run_decide._next_key("sb", 7)
    assert state.count(key) == 1 and state.failed == ()
    act, state = _step(state, Done(act, None))
    act, state = _step(state, Done(Observe(), snap))
    act, state = _step(state, Done(act, broken))
    assert state.failed == (key,) and [(u.kind, u.key) for u in state.unreported] == [("launch_failed", key)]
