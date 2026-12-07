"""再開の指示の判断（#4575 の Task 4・決定 3・4、受け入れ条件 3・6・8・9・10・11・12 の判断の側、不変条件 I2・I3）。

判断（`run_decide`）は純粋な関数なので、写しへ指示のある作業（`works`）を直に載せて確かめる。指示を書く呼び手と分類の材料の
読み取りは後の単位で入る。
"""

from __future__ import annotations

import pytest

from ndf.progress.lane import liveness
from ndf.progress.plan import deliver_decide, run_decide
from ndf.progress.plan.run_decide import Done, Launch, Observe, Policy, Report, RunState, Sleep

POLICY = Policy(poll=30.0, attempts=2)
OK = {"ok": True, "detail": "起動した"}
NG = {"ok": False, "detail": "tmux が無い"}


def _snap(state="running", running=(), answered=(), stalls=(), relaunch=(), works=(), wakeable=(), reported=()):
    snap = run_decide.snapshot(state, False, list(wakeable), list(running), list(reported), list(answered))
    snap = run_decide.with_stalls(snap, stalls, relaunch=relaunch)
    return {**snap, "works": [dict(w) for w in works]}


def _work(kind, lane="a", row="r1", sid="s1", seq=10, awaiting=False, answered_seq=0):
    return {"lane": lane, "row": row, "sid": sid, "seq": seq, "awaiting": awaiting, "answered_seq": answered_seq, "kind": kind}


def _step(state, done):
    nxt = run_decide.decide(POLICY, state, done)
    return nxt.act, nxt.state, nxt.finished


def _recovered(snap, **changes):
    """指示の項目が空で、計画の状態と起動できる未着手の作業が写しと同じ読み。"""
    base = {"works": [], "answered": {}, "ended": (), "lanes": (), "state": snap["state"], "wakeable": [tuple(w) for w in snap["wakeable"]]}
    return run_decide.Recovered(**{**base, **changes})


# --- with_recovery ---------------------------------------------------------------------------------


def test_4575_with_recovery_loads_the_works_and_replaces_the_answers_and_the_plan_state():
    snap = _snap(running=[("a", "r1", "s1")], answered=[("a", "r1", "s1", 3)])
    work = _work(liveness.LOST)
    got = run_decide.with_recovery(
        snap, _recovered(snap, works=[work], answered={"s1": ("a", "r1", "s1", 4)}, lanes=("a",), state="cancelled")
    )
    assert got["works"] == [work] and got["answered"] == [["a", "r1", "s1", 4]] and got["state"] == "cancelled"


def test_4575_with_recovery_keeps_the_answers_in_the_order_of_the_lanes():
    """先頭のレーンの回答の差し替えと、中のレーンへの新しい回答の挿入の後も、回答はレーンの順に並ぶ。None の項目は除き、対象でない項目は残す。"""
    snap = _snap(answered=[("a", "r1", "sa", 3), ("c", "r1", "sc", 5), ("d", "r1", "sd", 7)])
    answered = {"sa": ("a", "r1", "sa", 4), "sb": ("b", "r1", "sb", 6), "sd": None}
    got = run_decide.with_recovery(snap, _recovered(snap, answered=answered, lanes=("a", "b", "c", "d")))
    assert got["answered"] == [["a", "r1", "sa", 4], ["b", "r1", "sb", 6], ["c", "r1", "sc", 5]]


def test_4575_a_work_ended_during_the_judgement_leaves_no_continuation_launch():
    """判定の間に終わった作業は、回答・目標の再設定・中止の元の並びから除かれ、続きの起動の候補が出ない。"""
    snap = _snap(running=[("a", "r1", "s1"), ("b", "r1", "s2")], answered=[("a", "r1", "s1", 3)], relaunch=[("a", "r1", "s1")])
    got = run_decide.with_recovery(snap, _recovered(snap, answered={"s1": None}, ended=("s1",), lanes=("a", "b")))
    assert got["answered"] == [] and got["relaunch"] == [] and got["running"] == [["b", "r1", "s2"]]
    act, _, _ = _step(RunState(), Done(Observe(), got))
    assert act == Sleep(30.0)
    stopped = run_decide.with_recovery({**snap, "state": "cancelled"}, _recovered(snap, ended=("s1",), state="cancelled"))
    act, _, _ = _step(RunState(), Done(Observe(), stopped))
    assert act == Launch("b", "r1", cancel="s2")


def test_4575_a_plan_paused_during_the_judgement_starts_no_pending_row():
    snap = _snap(wakeable=[("b", "r1")])
    got = run_decide.with_recovery(snap, _recovered(snap, state="paused", wakeable=[]))
    assert got["wakeable"] == [] and got["state"] == "paused"
    act, _, finished = _step(RunState(), Done(Observe(), got))
    assert finished and act is None


def test_4575_an_empty_recovered_read_changes_nothing():
    snap = _snap(running=[("a", "r1", "s1")], answered=[("a", "r1", "s1", 3)], wakeable=[("b", "r1")])
    assert run_decide.with_recovery(snap, _recovered(snap)) == snap


# --- _settle と起動し直しの候補 ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "work", "want"),
    [
        ("cancelled", _work(liveness.LOST), Launch("a", "r1", cancel="s1", recovery=True)),
        ("running", _work(liveness.LOST, awaiting=True, answered_seq=7), Launch("a", "r1", resume="s1", seq=7, recovery=True)),
        ("running", _work(liveness.LOST), Launch("a", "r1", goal="s1", recovery=True)),
        ("paused", _work(liveness.LOST), Launch("a", "r1", goal="s1", recovery=True)),
    ],
)
def test_4575_a_lost_work_gets_one_recovery_launch_of_its_kind(state, work, want):
    answered = [("a", "r1", "s1", 7)] if work["awaiting"] else []
    snap = _snap(state=state, running=[("a", "r1", "s1")], answered=answered, relaunch=[("a", "r1", "s1")], works=[work])
    act, state_, _ = _step(RunState(), Done(Observe(), snap))
    assert act == want
    if want.goal:
        assert act.key == "recover:s1"
    # 1 作業の候補は 1 つ（今ある 3 つの続きの起動を除く）
    assert run_decide._candidates(state_, POLICY) == [want]


def test_4575_a_goal_recovery_skips_the_account_check_and_the_relaunch_cap():
    """`recover:` は目標の再設定の回数の上限を当てない（尽きた `goal:` の履歴があっても起動し直す）。"""
    tries = tuple(run_decide.LaunchTry("a", "r1", "goal:s1", True, "起動した") for _ in range(POLICY.attempts))
    snap = _snap(running=[("a", "r1", "s1")], works=[_work(liveness.LOST)])
    act, _, _ = _step(RunState(history=tries), Done(Observe(), snap))
    assert act == Launch("a", "r1", goal="s1", recovery=True)


def test_4575_a_lost_work_forgets_its_earlier_launch_records_once():
    """消えた作業は、同じ指示で初めて「消えた」と分けた読み直しで一度だけ、続きの起動の記録を忘れる。history は残す。"""
    keys = ("next:s1:3", "next:s1:5", "cancel:s1", "goal:s1", "recover:s1")
    others = ("next:s10:3", "goal:s2", "a/r2")
    tries = (run_decide.LaunchTry("a", "r1", "goal:s1", False, "失敗"),)
    earlier = RunState(
        launched=(*keys, *others),
        waits=tuple((k, 1) for k in (*keys, *others)),
        attempts=tuple((k, 2) for k in (*keys, *others)),
        failed=(*keys, *others),
        final=(*keys, *others),
        unreported=tuple(Report("a", k, "失敗") for k in (*keys, *others)),
        reported=(*keys, *others),
        noticed=("stall:a/r1:ended", "stall:a/r2:ended", "stall:b/r1:ended"),
        history=tries,
    )
    # 最初の読み直しが持ち越しなら忘れず、後から消えた読み直しで忘れる
    carry = _snap(running=[("a", "r1", "s1")], works=[_work(liveness.CARRY)])
    carried = run_decide._settle(run_decide.replace(earlier, snapshot=run_decide.Snapshot.of(carry)))
    assert carried == run_decide.replace(earlier, snapshot=run_decide.Snapshot.of(carry))

    lost = _snap(running=[("a", "r1", "s1")], works=[_work(liveness.LOST)])
    settled = run_decide._settle(run_decide.replace(carried, snapshot=run_decide.Snapshot.of(lost)))
    assert settled.forgotten == ("s1:10",)
    for name in ("launched", "failed", "final", "reported"):
        assert getattr(settled, name) == others
    assert [k for k, _ in settled.waits] == list(others) and [k for k, _ in settled.attempts] == list(others)
    assert [u.key for u in settled.unreported] == list(others)
    assert settled.noticed == ("stall:a/r2:ended", "stall:b/r1:ended") and settled.history == tries

    # 同じ指示の 2 回目の「消えた」では忘れない
    again = run_decide._settle(run_decide.replace(settled, failed=("recover:s1",)))
    assert again.failed == ("recover:s1",) and again.forgotten == ("s1:10",)


def test_4575_a_carried_work_has_no_launch_and_its_stall_is_noticed():
    """持ち越す作業は、回答の後・目標の再設定・中止のどの起動も候補にしない。止まりは今と同じに知らせる。"""
    stall = ("a", "stall:a/r1:ended", "止まった", None, "r1")
    works = [_work(liveness.CARRY, awaiting=True, answered_seq=3)]
    snap = _snap(running=[("a", "r1", "s1")], answered=[("a", "r1", "s1", 3)], stalls=[stall], works=works)
    act, state, _ = _step(RunState(), Done(Observe(), snap))
    assert isinstance(act, Report) and act.key == "stall:a/r1:ended"
    assert run_decide._candidates(state, POLICY) == []
    act, _, _ = _step(RunState(), Done(Observe(), {**snap, "state": "cancelled"}))
    assert act == Sleep(30.0)
    # 目標の再設定の起動も候補にしない
    act, _, _ = _step(RunState(), Done(Observe(), _snap(running=[("a", "r1", "s1")], relaunch=[("a", "r1", "s1")], works=works)))
    assert act == Sleep(30.0)


def test_4575_a_done_work_is_settled_and_launches_as_without_an_instruction():
    """済ませた作業は指示を済みにし、以後は指示の無い作業と同じ候補（回答の後の起動）になる。読み直しは済んだ指示を渡す。"""
    snap = _snap(running=[("a", "r1", "s1")], answered=[("a", "r1", "s1", 3)], works=[_work(liveness.DONE, awaiting=True, answered_seq=3)])
    act, state, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Launch("a", "r1", resume="s1", seq=3) and state.handled == ("s1:10",)
    act, state, _ = _step(state, Done(act, OK))
    assert act == Sleep(30.0)
    act, _, _ = _step(state, Done(Sleep(30.0)))
    assert act == Observe(settled=("s1:10",))


def test_4575_a_done_work_of_a_stopped_plan_does_not_add_a_cancel_launch():
    """中止した計画の `done` は、中止させる起動の回数を増やさない（起動済みの中止は打ち直さない）。"""
    snap = _snap(state="cancelled", running=[("a", "r1", "s1")], works=[_work(liveness.DONE)])
    act, state, _ = _step(RunState(launched=("cancel:s1",), waits=(("cancel:s1", 1),)), Done(Observe(), snap))
    assert act == Sleep(30.0) and state.handled == ("s1:10",) and state.launched == ("cancel:s1",)


def test_4575_no_works_leave_the_state_and_the_launches_as_they_are():
    snap = _snap(running=[("a", "r1", "s1")], answered=[("a", "r1", "s1", 3)])
    before = RunState(failed=("goal:s1",), noticed=("stall:a/r1:ended",))
    act, state, _ = _step(before, Done(Observe(), snap))
    assert act == Launch("a", "r1", resume="s1", seq=3)
    assert (state.handled, state.forgotten, state.failed, state.noticed) == ((), (), ("goal:s1",), ("stall:a/r1:ended",))


# --- _after_launch --------------------------------------------------------------------------------


def test_4575_a_successful_recovery_settles_the_instruction_and_a_second_loss_is_only_noticed():
    """不変条件 I2: 1 つの指示による起動し直しの成功は 1 回まで。同じ指示で再び消えれば止まりを知らせるだけにする。"""
    stall = ("a", "stall:a/r1:ended", "止まった", None, "r1")
    snap = _snap(running=[("a", "r1", "s1")], stalls=[stall], works=[_work(liveness.LOST)])
    act, state, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Launch("a", "r1", goal="s1", recovery=True)
    act, state, _ = _step(state, Done(act, OK))
    assert act == Sleep(30.0) and state.handled == ("s1:10",)
    # 起動し直した直後の読み直しでは止まりを知らせない（続きの起動の直後）
    act, state, _ = _step(state, Done(Observe(settled=state.handled), snap))
    assert act == Sleep(30.0)
    act, state, _ = _step(state, Done(Observe(settled=state.handled), snap))
    assert isinstance(act, Report) and act.kind == run_decide.LANE_STALLED


def test_4575_a_launch_not_made_because_the_wrapper_runs_also_settles_the_instruction():
    snap = _snap(state="cancelled", running=[("a", "r1", "s1")], works=[_work(liveness.LOST)])
    act, state, _ = _step(RunState(), Done(Observe(), snap))
    act, state, _ = _step(state, Done(act, {"ok": True, "detail": "期待する名前のラッパーが既に動いている"}))
    assert state.handled == ("s1:10",)


def test_4575_a_waiting_or_failed_recovery_keeps_the_instruction_and_retries_after_the_request_closes():
    snap = _snap(running=[("a", "r1", "s1")], works=[_work(liveness.LOST)])
    want = Launch("a", "r1", goal="s1", recovery=True)
    act, state, _ = _step(RunState(), Done(Observe(), snap))
    act, state, _ = _step(state, Done(act, {"ok": False, "waiting": {"reason": "machine-lanes"}, "detail": "待つ"}))
    assert act == Sleep(30.0) and state.handled == () and state.count(want.key) == 0
    for _ in range(POLICY.attempts):
        act, state, _ = _step(state, Done(Observe(), snap))
        assert act == want
        act, state, _ = _step(state, Done(act, NG))
    assert act == Report("a", "recover:s1", "recover:s1: tmux が無い") and state.handled == ()
    act, state, _ = _step(state, Done(act, "request-1"))
    act, state, _ = _step(state, Done(Observe(), _snap(running=[("a", "r1", "s1")], works=[_work(liveness.LOST)], reported=["recover:s1"])))
    assert act == Sleep(30.0)
    # 「起動に失敗した」のリクエストを閉じれば打ち直す
    act, _, _ = _step(state, Done(Observe(), snap))
    assert act == want


# --- _notice_stalls・_reportable・decide ----------------------------------------------------------------


def test_4575_a_lane_to_be_relaunched_is_not_noticed_until_its_recovery_runs_out():
    stall = ("a", "stall:a/r1:ended", "止まった", None, "r1")
    snap = _snap(running=[("a", "r1", "s1")], stalls=[stall], works=[_work(liveness.LOST)])
    act, state, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Launch("a", "r1", goal="s1", recovery=True) and state.noticed == ()
    act, state, _ = _step(state, Done(act, NG))
    act, state, _ = _step(state, Done(Observe(), snap))
    act, state, _ = _step(state, Done(act, NG))
    # 尽きたレーンは知らせる
    assert isinstance(act, Report) and act.kind == run_decide.LAUNCH_FAILED
    act, state, _ = _step(state, Done(act, "request-1"))
    act, state, _ = _step(state, Done(Observe(), {**snap, "reported": ["recover:s1"]}))
    assert isinstance(act, Report) and act.kind == run_decide.LANE_STALLED


def test_4575_a_paused_plan_reports_the_launch_failures_of_instructed_works_only():
    """区切りで止めた計画でも、指示を受けた作業の続きの起動の `launch_failed` を返す。指示の無い作業の分は今と同じに返さない。"""
    failed = Report("b", "next:s2:3", "next:s2:3: 失敗")
    snap = _snap(state="paused", running=[("a", "r1", "s1"), ("b", "r1", "s2")], works=[_work(liveness.LOST)])
    act, state, _ = _step(RunState(unreported=(failed,)), Done(Observe(), snap))
    assert act == Launch("a", "r1", goal="s1", recovery=True)
    for _ in range(POLICY.attempts - 1):
        act, state, _ = _step(state, Done(act, NG))
        act, state, _ = _step(state, Done(Observe(), snap))
    act, state, _ = _step(state, Done(act, NG))
    assert act == Report("a", "recover:s1", "recover:s1: tmux が無い")
    assert deliver_decide._reportable(state, run_decide._snap(state)) == [state.unreported[1]]


def test_4575_all_cancel_recoveries_run_out_into_cancel_failed():
    snap = _snap(state="cancelled", running=[("a", "r1", "s1")], works=[_work(liveness.LOST)])
    act, state, _ = _step(RunState(), Done(Observe(), snap))
    for _ in range(POLICY.attempts - 1):
        act, state, _ = _step(state, Done(act, NG))
        act, state, _ = _step(state, Done(Observe(), snap))
    act, state, finished = _step(state, Done(act, NG))
    assert finished and state.outcome == run_decide.OUTCOME_CANCEL_FAILED


def test_4575_a_launch_records_its_recovery_flag_and_old_launches_read_without_it():
    """`Launch` の新しい項目は既定値を持ち、前のバージョンの起動の辞書（`recovery` が無い）からも作れる。"""
    assert Launch("a", "r1", resume="s1", seq=3, recovery=True).key == Launch("a", "r1", resume="s1", seq=3).key
    assert Launch(**{"lane": "a", "row": "r1", "goal": "s1"}).key == "goal:s1"
    assert RunState().handled == () and RunState().forgotten == () and Observe().settled == ()
