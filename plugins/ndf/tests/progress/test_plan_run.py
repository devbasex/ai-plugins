"""計画を進める耐久ワークフロー（#3097 の受け入れ条件 1・2・4）。

判断（`run_decide`）は DB を使わずに確かめる。写し（`read_snapshot`）は `opened`（SQLite と PostgreSQL）で確かめる。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf.core import loop
from ndf.progress import command, lane, plan, store
from ndf.progress.lane import launch, liveness, machine
from ndf.progress.plan import cli as plan_cli
from ndf.progress.plan import run, run_decide
from ndf.progress.plan.run_decide import Complete, Done, Launch, Observe, Policy, Report, RunState, Sleep, Withdraw
from plan_decls import NO_SEAT, REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc

POLICY = Policy(poll=30.0, attempts=2)


def _snap(
    state="running",
    complete=False,
    wakeable=(),
    running=(),
    reported=(),
    answered=(),
    stalls=(),
    halts=(),
    judged=True,
    released=(),
    idle=(),
    listed_seq=0,
    free=None,
    relist=None,
):
    snap = run_decide.snapshot(state, complete, list(wakeable), list(running), list(reported), list(answered))
    snap = run_decide.with_released(run_decide.with_halts(run_decide.with_stalls(snap, stalls, judged=judged), halts), released)
    return run_decide.with_idle(snap, list(idle), listed_seq, free, relist)


@pytest.fixture(autouse=True)
def _no_liveness_probes(monkeypatch):
    """生死の判定の材料（`ndf relay ls`・`ndf progress wait`）を打たない。読めない材料は判定を unknown にし、止まりにしない。"""
    monkeypatch.setattr(launch, "wrappers", lambda run=None, activity=False: None)
    monkeypatch.setattr(launch, "sprint_wait", lambda sprint_id, run=None: None)


def _step(state, done):
    nxt = run_decide.decide(POLICY, state, done)
    return nxt.act, nxt.state, nxt.finished


# --- 判断（純粋） ----------------------------------------------------------------------------------


def test_first_act_is_to_observe_and_a_sleep_leads_to_observe_again():
    act, state, _ = _step(RunState(), None)
    assert act == Observe()
    act, _, _ = _step(state, Done(Sleep(30.0)))
    assert act == Observe()


def test_each_wakeable_lane_is_launched_once_then_it_sleeps():
    state = RunState()
    act, state, _ = _step(state, Done(Observe(), _snap(wakeable=[("a", "r1"), ("b", "r1")])))
    assert act == Launch("a", "r1")
    act, state, _ = _step(state, Done(act, {"ok": True, "detail": "起動した"}))
    assert act == Launch("b", "r1")
    act, state, _ = _step(state, Done(act, {"ok": True, "detail": "起動した"}))
    assert act == Sleep(30.0)
    # 起動したレーンがまだ行を始めていなくても、次の読み直しで再起動しない
    act, state, _ = _step(state, Done(Observe(), _snap(wakeable=[("a", "r1"), ("b", "r1")])))
    assert act == Sleep(30.0) and state.launched == ("a/r1", "b/r1")


def test_the_next_row_of_the_same_lane_is_launched_after_the_row_ends():
    """スプリントの終わりで行が完了になり、同じレーンの次の行が起動できる行になれば起動する（受け入れ条件 2）。"""
    state = RunState(launched=("a/r1",))
    act, state, _ = _step(state, Done(Observe(), _snap(wakeable=[("a", "r2")])))
    assert act == Launch("a", "r2") and state.launched == ()


def test_a_row_with_an_answer_but_no_next_wakes_its_conductor_once_per_answer():
    """回答が載った後に next が打たれていない行は、猶予を待たずに conductor を起動する。同じ回答では 1 回だけ（3346-5）。"""
    answered = [("a", "r1", "s1", 7)]
    act, state, _ = _step(RunState(), Done(Observe(), _snap(running=[("a", "r1", "s1")], answered=answered)))
    assert act == Launch("a", "r1", resume="s1", seq=7) and act.key == "next:s1:7"
    act, state, _ = _step(state, Done(act, {"ok": True, "detail": "起動した"}))
    assert act == Sleep(30.0)
    act, state, _ = _step(state, Done(Observe(), _snap(running=[("a", "r1", "s1")], answered=answered)))
    assert act == Sleep(30.0)
    # 次の回答が載れば、新しいキーで再起動する
    act, state, _ = _step(state, Done(Observe(), _snap(running=[("a", "r1", "s1")], answered=[("a", "r1", "s1", 9)])))
    assert act == Launch("a", "r1", resume="s1", seq=9)


# --- 待ちが解けた行の起動し直し（#4050 の Task 9・受け入れ条件 4） ----------------------------------------

RELEASED = [("b", "r1", "sb", 9)]
HELD_RUNNING = [("b", "r1", "sb")]


def test_a_row_whose_wait_cleared_is_relaunched_once_on_its_own_seat():
    act, state, _ = _step(RunState(), Done(Observe(), _snap(running=HELD_RUNNING, released=RELEASED)))
    # 回答の後の next と同じ続きの起動（行を始めた席のまま。上限の判定を通さない）
    assert act == Launch("b", "r1", resume="sb", seq=9) and act.key == "next:sb:9" and act.continues
    act, state, _ = _step(state, Done(act, {"ok": True, "detail": "起動した"}))
    assert act == Sleep(30.0)
    act, state, _ = _step(state, Done(Observe(), _snap(running=HELD_RUNNING, released=RELEASED)))
    assert act == Sleep(30.0) and state.started == ("next:sb:9",)


def test_a_row_still_waiting_is_not_relaunched():
    act, _, _ = _step(RunState(), Done(Observe(), _snap(running=HELD_RUNNING)))
    assert act == Sleep(30.0)


def test_a_row_with_an_answer_and_a_cleared_wait_gets_one_continuation():
    snap = _snap(running=HELD_RUNNING, answered=[("b", "r1", "sb", 7)], released=RELEASED)
    act, state, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Launch("b", "r1", resume="sb", seq=7)
    act, state, _ = _step(state, Done(act, {"ok": True, "detail": "起動した"}))
    assert act == Sleep(30.0)


def test_a_relaunch_that_keeps_failing_is_reported_once_and_not_retried():
    act, state, _ = _step(RunState(), Done(Observe(), _snap(running=HELD_RUNNING, released=RELEASED)))
    act, state, _ = _step(state, Done(act, {"ok": False, "detail": "tmux が無い"}))
    assert act == Sleep(30.0)
    act, state, _ = _step(state, Done(Observe(), _snap(running=HELD_RUNNING, released=RELEASED)))
    act, state, _ = _step(state, Done(act, {"ok": False, "detail": "tmux が無い"}))
    assert act == Report("b", "next:sb:9", "next:sb:9: tmux が無い") and state.failed == ("next:sb:9",)
    act, state, _ = _step(state, Done(act, "request-1"))
    act, state, _ = _step(state, Done(Observe(), _snap(running=HELD_RUNNING, released=RELEASED, reported=["next:sb:9"])))
    assert act == Sleep(30.0)


def test_a_stopped_plan_does_not_wake_a_row_for_its_answer():
    snap = _snap(state="cancelled", running=[("a", "r1", "s1")], answered=[("a", "r1", "s1", 7)])
    act, _, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Launch("a", "r1", cancel="s1")


def test_a_failed_launch_is_retried_on_the_next_poll_and_given_up_after_the_attempts():
    state = RunState()
    act, state, _ = _step(state, Done(Observe(), _snap(wakeable=[("a", "r1")])))
    act, state, _ = _step(state, Done(act, {"ok": False, "detail": "tmux が無い"}))
    assert act == Sleep(30.0) and state.count("a/r1") == 1
    act, state, _ = _step(state, Done(Observe(), _snap(wakeable=[("a", "r1")])))
    assert act == Launch("a", "r1")
    act, state, _ = _step(state, Done(act, {"ok": False, "detail": "tmux が無い"}))
    # 回数が尽きたら、起動できなかったことをオーガナイザーへ知らせる
    assert act == Report("a", "a/r1", "a/r1: tmux が無い") and state.failed == ("a/r1",) and len(state.errors) == 2
    act, state, _ = _step(state, Done(act, "request-1"))
    assert act == Sleep(30.0) and state.reported == ("a/r1",)
    # リクエストが開いている間は再起動しない
    act, state, _ = _step(state, Done(Observe(), _snap(wakeable=[("a", "r1")], reported=["a/r1"])))
    assert act == Sleep(30.0)
    # オーガナイザーがリクエストを閉じたら、回数を戻して再起動する
    act, state, _ = _step(state, Done(Observe(), _snap(wakeable=[("a", "r1")])))
    assert act == Launch("a", "r1") and state.failed == () and state.count("a/r1") == 0 and state.reported == ()


def test_a_launch_that_cannot_succeed_is_reported_without_retrying():
    act, state, _ = _step(RunState(), Done(Observe(), _snap(wakeable=[("a", "r1"), ("b", "r1")])))
    act, state, _ = _step(state, Done(act, {"ok": False, "final": True, "detail": "loop の行"}))
    assert act == Report("a", "a/r1", "a/r1: loop の行") and state.count("a/r1") == 1
    act, state, _ = _step(state, Done(act, "request-1"))
    assert act == Launch("b", "r1")


def test_a_launch_that_cannot_succeed_stays_failed_after_the_request_is_closed():
    """打ち直しても起動できない失敗は、リクエストを閉じても再起動しない（閉じるたびに同じリクエストが開き直さない）。"""
    act, state, _ = _step(RunState(), Done(Observe(), _snap(wakeable=[("a", "r1")])))
    act, state, _ = _step(state, Done(act, {"ok": False, "final": True, "detail": "loop の行"}))
    act, state, _ = _step(state, Done(act, "request-1"))
    act, state, _ = _step(state, Done(Observe(), _snap(wakeable=[("a", "r1")])))
    assert act == Sleep(30.0) and state.failed == ("a/r1",) and state.reported == () and state.unreported == ()
    # 行が動けば（キーが変われば）その行は起動する
    act, state, _ = _step(state, Done(Observe(), _snap(wakeable=[("a", "r2")])))
    assert act == Launch("a", "r2")


def test_a_stalled_lane_is_reported_once_per_notice_key():
    """止まったレーンはリクエストで 1 回だけ知らせ、リクエストを閉じても同じキーでは知らせ直さない。行か判定が変われば知らせる。"""
    stall = ("a", "stall:a/r1:ended", "レーン a の行 r1: 止まった", None, "r1")
    act, state, _ = _step(RunState(), Done(Observe(), _snap(running=[("a", "r1", "s1")], stalls=[stall])))
    assert isinstance(act, Report) and (act.lane, act.key, act.kind) == ("a", "stall:a/r1:ended", run_decide.LANE_STALLED)
    act, state, _ = _step(state, Done(act, "request-1"))
    assert act == Sleep(30.0)
    act, state, _ = _step(state, Done(Observe(), _snap(running=[("a", "r1", "s1")], reported=["stall:a/r1:ended"], stalls=[stall])))
    assert act == Sleep(30.0)
    # リクエストを閉じても、同じ止まりは知らせ直さない
    act, state, _ = _step(state, Done(Observe(), _snap(running=[("a", "r1", "s1")], stalls=[stall])))
    assert act == Sleep(30.0) and state.unreported == ()
    other = ("a", "stall:a/r1:stalled", "レーン a の行 r1: ラッパーが止まった", None, "r1")
    act, state, _ = _step(state, Done(Observe(), _snap(running=[("a", "r1", "s1")], stalls=[other])))
    assert isinstance(act, Report) and act.key == "stall:a/r1:stalled" and act.kind == run_decide.LANE_STALLED


def test_a_stall_names_the_last_move_and_the_launch_attempts_of_the_row():
    """止まりの知らせに、最後に動いた時刻と、その行の起動の試みの回数と最後の結果が載る（#2585 の受け入れ条件 1）。"""
    act, state, _ = _step(RunState(), Done(Observe(), _snap(wakeable=[("a", "r1")])))
    act, state, _ = _step(state, Done(act, {"ok": False, "detail": "tmux が無い"}))
    act, state, _ = _step(state, Done(Observe(), _snap(wakeable=[("a", "r1")])))
    act, state, _ = _step(state, Done(act, {"ok": True, "detail": "起動した"}))
    stall = ("a", "stall:a/r1:ended", "レーン a の行 r1: 止まった", "2026-11-05T12:56:00+00:00", "r1")
    act, state, _ = _step(state, Done(Observe(), _snap(running=[("a", "r1", "s1")], stalls=[stall])))
    assert isinstance(act, Report) and act.kind == run_decide.LANE_STALLED
    assert "2026-11-05T12:56:00+00:00" in act.detail and "2 回" in act.detail and "起動できた" in act.detail
    assert dict(act.facts) == {"moved": "2026-11-05T12:56:00+00:00", "launches": 2, "last_launch": "起動できた", "background": None}


def test_a_stall_request_is_withdrawn_once_the_lane_moves_and_noticed_again_if_it_stalls_again():
    """止まりを知らせた後にレーンが動き出したらリクエストを閉じ、また止まれば知らせ直す（#2585 の受け入れ条件 2）。"""
    stall = ("a", "stall:a/r1:ended", "レーン a の行 r1: 止まった", None, "r1")
    running = [("a", "r1", "s1")]
    act, state, _ = _step(RunState(), Done(Observe(), _snap(running=running, stalls=[stall])))
    act, state, _ = _step(state, Done(act, "request-1"))
    asked = run_decide.with_stall_requests(_snap(running=running, reported=["stall:a/r1:ended"]), [("request-1", "a", "stall:a/r1:ended")])
    # 判定を読めない回（unknown）は動き出したと読まない
    act, state, _ = _step(state, Done(Observe(), run_decide.with_stalls(asked, [], ["a"])))
    assert act == Sleep(30.0)
    act, state, _ = _step(state, Done(Observe(), asked))
    assert act == run_decide.Withdraw("a", "request-1", "stall:a/r1:ended")
    act, state, _ = _step(state, Done(act, True))
    assert act == Sleep(30.0) and state.noticed == () and state.reported == ()
    act, state, _ = _step(state, Done(Observe(), _snap(running=running, stalls=[stall])))
    assert isinstance(act, Report) and act.key == "stall:a/r1:ended"


def test_a_lane_whose_goal_was_cleared_is_relaunched_with_the_goal_while_the_account_is_usable():
    """認証の失敗で /goal が外れたレーンは、アカウントが使えれば知らせずに /goal を入れ直して再起動する。同じスプリントで
    再起動できるのは回数まで、尽きたら止まりとして知らせる（#3243）。"""
    stall = ("a", "stall:a/r1:stalled", "レーン a の行 r1: ラッパーが止まっている", None, "r1")
    stalled = run_decide.with_stalls(_snap(running=[("a", "r1", "s1")]), [stall], relaunch=[("a", "r1", "s1")])
    moving = _snap(running=[("a", "r1", "s1")])
    state = RunState()
    for _ in range(POLICY.attempts):
        act, state, _ = _step(state, Done(Observe(), stalled))
        assert act == Launch("a", "r1", goal="s1") and act.key == "goal:s1" and state.unreported == ()
        act, state, _ = _step(state, Done(act, {"ok": True, "detail": "起動した"}))
        assert act == Sleep(30.0)
        act, state, _ = _step(state, Done(Observe(), moving))
    act, state, _ = _step(state, Done(Observe(), stalled))
    assert isinstance(act, Report) and act.key == "stall:a/r1:stalled" and "2 回" in act.detail


@pytest.mark.parametrize(
    ("snap", "kind"),
    [
        (run_decide.with_stalls(_snap(running=[("a", "r1", "s1")]), [], relaunch=[("a", "r1", "s1")]), "goal"),
        (_snap(running=[("a", "r1", "s1")], answered=[("a", "r1", "s1", 7)]), "resume"),
    ],
)
def test_a_stall_read_right_after_a_continuation_launch_is_not_reported_until_it_is_seen_again(snap, kind):
    """続き（/goal の入れ直し・回答の後の next）を起動した直後の読み直しでは、一覧に残る前の起動の止まった姿で
    知らせない。次の読み直しでも止まっていれば知らせる（#2629 の回帰）。"""
    stall = ("a", "stall:a/r1:ended", "レーン a の行 r1: 止まった", None, "r1")
    act, state, _ = _step(RunState(), Done(Observe(), snap))
    assert isinstance(act, Launch) and getattr(act, kind) == "s1"
    act, state, _ = _step(state, Done(act, {"ok": True, "detail": "起動した"}))
    stopped = _snap(running=[("a", "r1", "s1")], stalls=[stall])
    act, state, _ = _step(state, Done(Observe(), stopped))
    assert act == Sleep(30.0) and state.unreported == ()
    act, state, _ = _step(state, Done(Observe(), stopped))
    assert isinstance(act, Report) and act.key == "stall:a/r1:ended"


def test_a_lane_whose_goal_was_cleared_is_reported_when_the_account_is_not_usable():
    stall = ("a", "stall:a/r1:stalled", "レーン a の行 r1: ラッパーが止まっている", None, "r1")
    act, _, _ = _step(RunState(), Done(Observe(), _snap(running=[("a", "r1", "s1")], stalls=[stall])))
    assert isinstance(act, Report) and act.key == "stall:a/r1:stalled"


def test_a_stall_request_is_not_withdrawn_from_a_read_that_did_not_judge():
    """生死を判定していない写し（計画が動いていない・材料の口が無い）では、止まりのリクエストを閉じない。"""
    asked = run_decide.with_stall_requests(_snap(running=[("a", "r1", "s1")]), [("request-1", "a", "stall:a/r1:ended")])
    act, _, _ = _step(RunState(), Done(Observe(), run_decide.with_stalls(asked, [], judged=False)))
    assert act == Sleep(30.0)


def test_the_wrapper_of_a_lane_whose_last_row_ended_is_halted_once():
    """最後の行が終わったレーンのラッパーが動いていれば止める。止めた後は同じ行で止め直さない（#3173）。"""
    act, state, _ = _step(RunState(), Done(Observe(), _snap(halts=[("a", "r1")])))
    assert act == Launch("a", "r1", halt=True) and act.key == "halt:a/r1"
    act, state, _ = _step(state, Done(act, {"ok": True, "detail": "止めた"}))
    assert act == Sleep(30.0)
    act, state, _ = _step(state, Done(Observe(), _snap(halts=[("a", "r1")])))
    assert act == Sleep(30.0)


def test_wrappers_are_halted_before_the_plan_completes_and_before_the_workflow_ends():
    """計画を完了にする前と、耐久ワークフローを終える前に、終わったレーンのラッパーを止める（#3173）。"""
    act, state, _ = _step(RunState(), Done(Observe(), _snap(complete=True, halts=[("a", "r1")])))
    assert act == Launch("a", "r1", halt=True)
    act, state, _ = _step(state, Done(act, {"ok": True, "detail": "止めた"}))
    # 止める手は起動した起動（launched）に数えない
    assert act == Complete() and state.as_result()["launched"] == []
    act, state, finished = _step(RunState(), Done(Observe(), _snap(state="completed", halts=[("b", "r2")])))
    assert act == Launch("b", "r2", halt=True) and not finished
    _, state, finished = _step(state, Done(act, {"ok": True, "detail": "止めた"}))
    assert finished and state.outcome == "completed"


def test_a_wrapper_that_cannot_be_halted_is_reported_and_does_not_hold_the_end():
    """止められないラッパーは回数が尽きたら halt_failed で知らせ、リクエストを閉じた後は止め直さない（#3173）。"""
    act, state, _ = _step(RunState(), Done(Observe(), _snap(halts=[("a", "r1")])))
    act, state, _ = _step(state, Done(act, {"ok": False, "detail": "錠が空かない"}))
    act, state, _ = _step(state, Done(Observe(), _snap(halts=[("a", "r1")])))
    act, state, _ = _step(state, Done(act, {"ok": False, "detail": "錠が空かない"}))
    assert act == Report("a", "halt:a/r1", "halt:a/r1: 錠が空かない", run_decide.HALT_FAILED)
    act, state, _ = _step(state, Done(act, "request-1"))
    # オーガナイザーがリクエストを閉じた後も止め直さず（リクエストを開き直さず）、計画を完了にする
    act, state, _ = _step(state, Done(Observe(), _snap(complete=True, halts=[("a", "r1")])))
    assert act == Complete() and state.unreported == ()


def test_a_failed_halt_is_retried_and_reported_before_the_plan_completes_or_the_workflow_ends():
    """止める手が失敗したら、完了・終わりより先に読み直して止め直し、尽きたら halt_failed を知らせる（#3173）。"""
    ended = _snap(complete=True, halts=[("a", "r1")])
    act, state, _ = _step(RunState(), Done(Observe(), ended))
    act, state, _ = _step(state, Done(act, {"ok": False, "detail": "錠が空かない"}))
    assert act == Sleep(30.0)
    act, state, _ = _step(state, Done(Observe(), ended))
    assert act == Launch("a", "r1", halt=True)
    act, state, _ = _step(state, Done(act, {"ok": False, "detail": "錠が空かない"}))
    assert act == Report("a", "halt:a/r1", "halt:a/r1: 錠が空かない", run_decide.HALT_FAILED)
    act, state, finished = _step(RunState(), Done(Observe(), _snap(state="completed", halts=[("b", "r2")])))
    act, state, finished = _step(state, Done(act, {"ok": False, "detail": "錠が空かない"}))
    assert act == Sleep(30.0) and not finished


def test_a_snapshot_recorded_before_answers_existed_is_read_with_no_answers():
    """回答の後の再起動より前に記録した写し（answered が無い）も、回復のときに読める。"""
    old = {"state": "running", "complete": False, "wakeable": [], "running": [], "reported": []}
    assert run_decide.Snapshot.of(old).answered == []
    act, _, _ = _step(RunState(), Done(Observe(), old))
    assert act == Sleep(30.0)


def test_the_read_after_the_goal_relaunches_run_out_does_not_ask_for_the_account():
    """/goal の再起動を使い切ったスプリントは、読み直しの手の spent に載る（アカウントを確かめ直さない。#3243）。"""
    stall = ("a", "stall:a/r1:stalled", "レーン a の行 r1: ラッパーが止まっている", None, "r1")
    stalled = run_decide.with_stalls(_snap(running=[("a", "r1", "s1")]), [stall], relaunch=[("a", "r1", "s1")])
    state = RunState()
    reads = []
    for _ in range(POLICY.attempts):
        act, state, _ = _step(state, Done(Observe(), stalled))
        act, state, _ = _step(state, Done(act, {"ok": True, "detail": "起動した"}))
        reads.append(_step(state, Done(Sleep(30.0)))[0])
        act, state, _ = _step(state, Done(Observe(), _snap(running=[("a", "r1", "s1")])))
    assert reads == [Observe(), Observe(spent=("s1",))]


def test_a_launched_lane_that_does_not_start_its_row_in_time_counts_as_a_failure():
    """起動した conductor が期限までに行を始めなければ、起動の失敗として打ち直し、尽きたら知らせる。"""
    pol = Policy(poll=30.0, attempts=2, up=60.0)

    def step(state, done):
        nxt = run_decide.decide(pol, state, done)
        return nxt.act, nxt.state

    act, state = step(RunState(), Done(Observe(), _snap(wakeable=[("a", "r1")])))
    act, state = step(state, Done(act, {"ok": True, "detail": "起動した"}))
    act, state = step(state, Done(Observe(), _snap(wakeable=[("a", "r1")])))
    assert act == Sleep(30.0) and state.launched == ("a/r1",)
    act, state = step(state, Done(Observe(), _snap(wakeable=[("a", "r1")])))
    assert act == Launch("a", "r1") and state.count("a/r1") == 1 and state.launched == ()
    act, state = step(state, Done(act, {"ok": True, "detail": "起動した"}))
    act, state = step(state, Done(Observe(), _snap(wakeable=[("a", "r1")])))
    act, state = step(state, Done(Observe(), _snap(wakeable=[("a", "r1")])))
    assert isinstance(act, Report) and act.key == "a/r1" and "60 秒" in act.detail and state.failed == ("a/r1",)


def test_a_report_the_plan_could_not_take_leads_to_reading_the_plan_again():
    """起動の最中に計画が止められ、リクエストを書けなかった（None）なら、知らせた扱いにせず読み直す。"""
    act, state, _ = _step(RunState(), Done(Observe(), _snap(wakeable=[("a", "r1")])))
    act, state, _ = _step(state, Done(act, {"ok": False, "final": True, "detail": "loop の行"}))
    assert isinstance(act, Report)
    act, state, _ = _step(state, Done(act, None))
    assert act == Observe() and state.reported == () and state.unreported == ()


def test_complete_plan_is_written_when_all_rows_are_done_and_the_run_finishes():
    act, state, _ = _step(RunState(), Done(Observe(), _snap(complete=True)))
    assert act == Complete()
    _, state, finished = _step(state, Done(act, True))
    assert finished and state.outcome == "completed"
    # 完了を書けなかった（排他の中の読み直しで一覧か作り直しの待ちが残った）ら、次の観測までの間を置く（#4050 の Task 12）
    act, _, finished = _step(state, Done(Complete(), False))
    assert act == Sleep(30.0) and not finished


def test_a_stopped_plan_cancels_running_sprints_then_ends_as_stopped():
    act, state, _ = _step(RunState(), Done(Observe(), _snap(state="cancelled", running=[("a", "r1", "s1")])))
    assert act == Launch("a", "r1", cancel="s1")
    act, state, _ = _step(state, Done(act, {"ok": True, "detail": "起動した"}))
    assert act == Sleep(30.0)
    _, state, finished = _step(state, Done(Observe(), _snap(state="cancelled")))
    assert finished and state.outcome == "stopped"


def test_a_stopped_plan_whose_cancel_cannot_be_launched_ends_as_cancel_failed_without_a_report():
    """止めた計画のステートマシンへはリクエストを書けないので、中止の起動が尽きたら Report を打たずに結果へ載せて終える。"""
    running = [("a", "r1", "s1"), ("b", "r1", "s2")]
    act, state, _ = _step(RunState(), Done(Observe(), _snap(state="cancelled", running=running)))
    act, state, _ = _step(state, Done(act, {"ok": False, "final": True, "detail": "止められない"}))
    # 尽きた中止があっても、ほかの実行中の行の中止は起動する
    assert act == Launch("b", "r1", cancel="s2") and state.failed == ("cancel:s1",)
    act, state, finished = _step(state, Done(act, {"ok": False, "final": True, "detail": "止められない"}))
    assert finished and state.outcome == "cancel_failed" and state.failed == ("cancel:s1", "cancel:s2")


def test_a_paused_plan_wakes_only_answered_rows_and_ends_as_paused_once_nothing_runs():
    """区切りで止めた計画は次の行を起動せず、実行中の行の回答の後の再起動は続け、行が無くなれば paused で終える。"""
    snap = _snap(state="paused", running=[("a", "r1", "s1")], answered=[("a", "r1", "s1", 4)])
    act, state, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Launch("a", "r1", resume="s1", seq=4)
    act, state, _ = _step(state, Done(act, {"ok": True, "detail": "起動した"}))
    assert act == Sleep(30.0)
    _, state, finished = _step(state, Done(Observe(), _snap(state="paused")))
    assert finished and state.outcome == "paused"


def test_a_paused_plan_reports_a_stalled_running_row_but_holds_launch_failures_until_resumed():
    """区切りで止めた計画でも、実行中の行の止まりは知らせ、動き出したら閉じる。起動できなかった起動は再開まで知らせない。"""
    stall = ("a", "stall:a/r1:ended", "レーン a の行 r1: 止まった", None, "r1")
    held = Report("b", "b/r1", "起動できない")
    act, state, _ = _step(RunState(unreported=(held,)), Done(Observe(), _snap(state="paused", running=[("a", "r1", "s1")], stalls=[stall])))
    assert isinstance(act, Report) and (act.key, act.kind) == ("stall:a/r1:ended", run_decide.LANE_STALLED)
    act, state, _ = _step(state, Done(act, "request-1"))
    assert act == Sleep(30.0) and state.unreported == (held,)
    moved = run_decide.with_stall_requests(
        _snap(state="paused", running=[("a", "r1", "s1")], reported=["stall:a/r1:ended"]), [("request-1", "a", "stall:a/r1:ended")]
    )
    act, _, _ = _step(state, Done(Observe(), moved))
    assert act == Withdraw("a", "request-1", "stall:a/r1:ended")


def test_a_plan_not_yet_started_is_only_watched():
    act, _, _ = _step(RunState(), Done(Observe(), _snap(state="pending", wakeable=[("a", "r1")])))
    assert act == Sleep(30.0)


def test_policy_reads_the_poll_from_the_environment(monkeypatch):
    monkeypatch.setenv(run.POLL_ENV, "5")
    assert run.policy().poll == 5.0 and run.policy().up > 5.0
    monkeypatch.delenv(run.POLL_ENV)
    assert run.policy().poll > 5.0


# --- 写しの形（現状固定。I-021） --------------------------------------------------------------------


def test_snapshot_without_reported_and_answered_has_empty_lists_and_no_judgement():
    snap = run_decide.snapshot("pending", False, [], [])
    assert snap == {
        "state": "pending",
        "complete": False,
        "wakeable": [],
        "running": [],
        "reported": [],
        "answered": [],
        "stalls": [],
        "unknown": [],
        "judged": False,
        "relaunch": [],
        "stall_requests": [],
        "halts": [],
        "released": [],
        "idle": [],
        "listed_seq": 0,
        "relist": None,
        "free": None,
        "assigned": [],
        "works": [],
        "deliveries": [],
        "merged": [],
        "overlaps": [],
        "release": None,
        "urgent": False,
        "lifts": False,
        "standby": [],
        "waiting": [],
        "covered": [],
        "lost": [],
    }
    assert list(snap) == [
        "state",
        "complete",
        "wakeable",
        "running",
        "reported",
        "answered",
        "stalls",
        "unknown",
        "judged",
        "relaunch",
        "stall_requests",
        "halts",
        "released",
        "idle",
        "listed_seq",
        "relist",
        "free",
        "assigned",
        "works",
        "deliveries",
        "merged",
        "overlaps",
        "release",
        "urgent",
        "lifts",
        "standby",
        "waiting",
        "covered",
        "lost",
    ]


def test_snapshot_turns_tuples_into_lists_so_the_record_round_trips_through_json():
    snap = run_decide.snapshot(
        "running",
        True,
        [("a", "r1"), ("b", "r2")],
        [("c", "r3", "s1")],
        ("a/r1", "b/r2"),
        (("c", "r3", "s1", 7),),
    )
    assert snap["state"] == "running" and snap["complete"] is True
    assert snap["wakeable"] == [["a", "r1"], ["b", "r2"]]
    assert snap["running"] == [["c", "r3", "s1"]]
    assert snap["reported"] == ["a/r1", "b/r2"]
    assert snap["answered"] == [["c", "r3", "s1", 7]]
    assert json.loads(json.dumps(snap)) == snap


def test_snapshot_takes_reported_and_answered_by_keyword_and_copies_every_input():
    wakeable = [("a", "r1")]
    running = [("b", "r2", "s1")]
    reported = ["a/r1"]
    answered = [("b", "r2", "s1", 3)]
    snap = run_decide.snapshot("paused", False, wakeable, running, answered=answered, reported=reported)
    assert snap["reported"] == ["a/r1"] and snap["answered"] == [["b", "r2", "s1", 3]]
    reported.append("x/y")
    wakeable.append(("x", "y"))
    assert snap["reported"] == ["a/r1"] and snap["wakeable"] == [["a", "r1"]]
    assert snap["reported"] is not reported and snap["wakeable"] is not wakeable


# --- ステートマシンからの写し ------------------------------------------------------------------------------


def _create(st, doc):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, doc, True)


def _snapshot(st, pid):
    with store.transaction(st) as conn:
        return run.read_snapshot(conn, pid)


def _start(conn, pid, lane_name, key):
    view, _ = lane.read_plan(conn, pid)
    sid = store.create_machine(conn, ("sprint", REPO, f"{lane_name}-{key}"), view.lanes[lane_name].machine_id, None, [])
    lane.start_row(conn, pid, lane_name, key, sid)
    return sid


def test_snapshot_reads_both_tables_and_follows_after(opened, monkeypatch):
    """計画の状態は計画とレーンのステートマシンから読める（受け入れ条件 4）。スプリントの行の b は after を見ずに起動でき、
    after の起点の a が先に並ぶ（#4050 の決定 2）。生死の材料（found）を渡さない読みは判定しない（judged が偽）。
    空き（free）は自分の計画の稼働中のレーンを上限から引いた数である（#4050 の Task 12）。"""
    monkeypatch.setattr(machine, "cap", lambda *a, **k: 4)
    pid = _create(opened, _doc(_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",), after=("a/r1",))))
    assert _snapshot(opened, pid) == _snap(wakeable=[("a", "r1"), ("b", "r1")], judged=False, free=4)
    with store.transaction(opened) as conn:
        sid = _start(conn, pid, "a", "r1")
    assert _snapshot(opened, pid) == _snap(wakeable=[("b", "r1")], running=[("a", "r1", sid)], judged=False, free=3)
    with store.transaction(opened) as conn:
        lane.end_row(conn, sid, "completed", "conductor")
    # 終わったスプリントの行は、最後の観測が済むまで読み直しのたびに観測する（#4295）
    ended = _snap(wakeable=[("a", "r2"), ("b", "r1")], judged=False, free=4)
    assert _snapshot(opened, pid) == {**ended, "urgent": True}


def test_first_input_starts_the_row_with_the_lane_table_as_parent(opened):
    pid = _create(opened, _doc(_decl("a", [[1, 2]])))
    with store.transaction(opened) as conn:
        text = run.first_input(conn, pid, Launch("a", "r1"))
        view, _ = lane.read_plan(conn, pid)
    assert "progress" in text and "--parent" in text and view.lanes["a"].machine_id in text and '"start"' in text
    # #3858: 目標を入れて、行を始めた後も工程を続ける
    assert text.startswith("/goal /ndf:development-workflow #1 #2 -- ") and '"next"' in text


def test_snapshot_lists_a_running_row_whose_answer_has_no_next_and_drops_it_after_the_mark(opened):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    with store.transaction(opened) as conn:
        sid = _start(conn, pid, "a", "r1")
        seq = lane.record_answer(conn, sid, {"answer": "approved"})
    assert _snapshot(opened, pid)["answered"] == [["a", "r1", sid, seq]]
    with store.transaction(opened) as conn:
        text = run.first_input(conn, pid, Launch("a", "r1", resume=sid, seq=seq))
        lane.record_resumed(conn, sid, "conductor")
    assert '"resumed"' in text and '"next"' in text and sid in text
    assert _snapshot(opened, pid)["answered"] == []


def test_a_row_answered_only_by_the_answered_command_is_launched_to_continue(st, repo, capsys):
    """`ndf lanes answered` だけで回答した行には、回答の後の起動の手が出る（#4304 の退行テスト）。"""
    rid = command.repo_id(repo)
    with store.transaction(st) as conn:
        pid = plan.create_plan(conn, rid, _doc(_decl("a", [[1]])), True)
        sid = _start(conn, pid, "a", "r1")
    assert plan_cli.main(["answered", sid, "--answer", "はい"]) == 0
    capsys.readouterr()
    snap = _snapshot(st, pid)
    ((_, _, _, seq),) = snap["answered"]
    act, _, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Launch("a", "r1", resume=sid, seq=seq)


def test_snapshot_lists_a_held_row_once_its_wait_clears_until_it_enters_the_phase(opened):
    pid = _create(opened, _doc(_decl("a", [[1]]), _decl("b", [[2]], after=("a",))))
    with store.transaction(opened) as conn:
        sa_, sb = _start(conn, pid, "a", "r1"), _start(conn, pid, "b", "r1")
        held = lane.hold_phases(conn, sb, [lane.HoldItem("実装", "implement", ("a",))]).record["seq"]
    assert _snapshot(opened, pid)["released"] == []
    with store.transaction(opened) as conn:
        lane.end_row(conn, sa_, "completed", "workflow")
    assert _snapshot(opened, pid)["released"] == [["b", "r1", sb, held]]
    # 起動し直した conductor の row resumed では外れず、実装の開始で外れる
    with store.transaction(opened) as conn:
        lane.record_resumed(conn, sb, "conductor")
    assert _snapshot(opened, pid)["released"] == [["b", "r1", sb, held]]
    with store.transaction(opened) as conn:
        draft = lane.model.EventDraft(lane.ROW_ENTERED, "conductor", "r1", payload={"phase": "implement", "stage": "実装", "review": False})
        lane.checked_write(conn, pid, "b", [draft])
    assert _snapshot(opened, pid)["released"] == []


def test_snapshot_relaunches_a_stalled_wrapper_only_while_the_account_is_usable(opened):
    """ラッパーが認証で止まったレーンを、アカウントが使えるときだけ写しの relaunch に載せ、入力は /goal で始まる（#3243）。"""
    pid = _create(opened, _doc(_decl("a", [[1]])))
    with store.transaction(opened) as conn:
        sid = _start(conn, pid, "a", "r1")
    auth = {"w-a": {"running": True, "state": "stalled", "reason": "認証の失敗で /goal が外れた"}}
    idle = {sid: {"status": "ok"}}
    usable = liveness.Probes(wrapper_name=lambda name: f"w-{name}", wrappers=lambda: auth, sprint=idle.get, account_ok=lambda: True)
    with store.transaction(opened) as conn:
        snap = run.read_snapshot(conn, pid, usable)
        blocked = run.read_snapshot(conn, pid, _probes(auth, idle))
        text = run.first_input(conn, pid, Launch("a", "r1", goal=sid))
    assert snap["relaunch"] == [["a", "r1", sid]] and [s[1] for s in snap["stalls"]] == ["stall:a/r1:stalled"]
    assert blocked["relaunch"] == [] and text.startswith("/goal ") and sid in text
    asked = []
    counted = liveness.Probes(
        wrapper_name=lambda name: f"w-{name}", wrappers=lambda: auth, sprint=idle.get, account_ok=lambda: asked.append(1) or True
    )
    with store.transaction(opened) as conn:
        spent = run.read_snapshot(conn, pid, counted, spent=[sid])
    # 再起動を使い切ったスプリントのためにアカウントを確かめず、止まりとして知らせる
    assert spent["relaunch"] == [] and asked == [] and [s[1] for s in spent["stalls"]] == ["stall:a/r1:stalled"]


def _loop_decl(name):
    return {**_decl(name, []), "rows": [{"kind": "loop", "loop": name}]}


class _NoRecords:
    def read(self, number):
        return ""

    def write(self, number, body):
        return None


def test_a_loop_row_ends_through_its_table_and_is_cancelled_with_the_loop_halted(opened, tmp_path):
    """#3558: 開発ループの行は工程の無い子のステートマシンを持ち、next で完了すると行が終わる。中止はループを止めてから打つ。"""
    import argparse

    from ndf.progress import command, gate
    from ndf.progress import run as table_run

    pid = _create(opened, _doc(_loop_decl("lr")))
    with store.transaction(opened) as conn:
        assert '"--loop"' in run.first_input(conn, pid, Launch("lr", "r1"))
        view, _ = lane.read_plan(conn, pid)
        _, doc, drafts = command._loop_new(
            argparse.Namespace(loop="lr", mode=None, issues=None, pr_title=None, requirements=None, disable=[], carry=None, parent="x")
        )
        sid = store.create_machine(conn, ("sprint", REPO, "lr-r1"), view.lanes["lr"].machine_id, doc, drafts)
        lane.start_row(conn, pid, "lr", "r1", sid)
        cancel = run.first_input(conn, pid, Launch("lr", "r1", cancel=sid))
        goal = run.first_input(conn, pid, Launch("lr", "r1", goal=sid))
    assert '"stop"' in cancel and '"--now"' in cancel and '"get"' in goal and '"next"' not in goal
    env = gate.lane_env(table_run.Env(facts=lambda w, c, d: {}, records=lambda c: _NoRecords()))
    out = table_run.advance(opened, sid, tmp_path, env)
    assert out["status"] == "ok" and out["metrics"]["state"] == "completed"
    with store.transaction(opened) as conn:
        ended = [e for e in store.read_events(conn, view.lanes["lr"].machine_id) if e.draft.kind == "row_ended"]
    assert [(e.draft.row_key, e.draft.state) for e in ended] == [("r1", "completed")]


def test_first_input_refuses_a_lane_of_another_repository(opened):
    """別のリポジトリを定義したレーンを、計画のリポジトリで起動しない。"""
    pid = _create(opened, _doc({**_decl("a", [[1]]), "repo": "https://example.invalid/o/other"}))
    with store.transaction(opened) as conn, pytest.raises(launch.Unsupported, match="other"):
        run.first_input(conn, pid, Launch("a", "r1"))


def test_first_input_treats_a_lane_naming_the_plan_repository_as_the_same_repository(opened):
    """repo に計画のリポジトリを書いたレーンは、書かないレーンと同じリポジトリとして起動する（検査と同じ規則）。"""
    pid = _create(opened, _doc({**_decl("a", [[1]]), "repo": REPO}))
    with store.transaction(opened) as conn:
        assert "progress" in run.first_input(conn, pid, Launch("a", "r1"))


def test_snapshot_lists_the_launches_with_an_open_launch_failed_request(opened):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    with store.transaction(opened) as conn:
        key = plan.open_request(
            conn, pid, {"lane": "a", "kind": run.LAUNCH_FAILED, "launch": "a/r1", "detail": "x"}, "起動できない", "workflow"
        )
    assert _snapshot(opened, pid)["reported"] == ["a/r1"]
    with store.transaction(opened) as conn:
        plan.close_request(conn, pid, key, "直した")
    assert _snapshot(opened, pid)["reported"] == []


def _probes(wrappers, sprints):
    return liveness.Probes(wrapper_name=lambda name: f"w-{name}", wrappers=lambda: wrappers, sprint=sprints.get)


def test_snapshot_lists_a_stalled_lane_but_not_a_lane_waiting_for_an_answer(opened):
    """承認ゲートの回答を待つレーンは正常な待ちで、conductor が落ちたレーンだけを止まりとして写しへ載せる。"""
    pid = _create(opened, _doc(_decl("a", [[1]]), _decl("b", [[2]], touches=("src/b",))))
    with store.transaction(opened) as conn:
        sa_, sb = _start(conn, pid, "a", "r1"), _start(conn, pid, "b", "r1")
    gate = {"status": "gate", "summary": "承認ゲート"}
    idle = {"status": "ok", "summary": "次の手"}
    with store.transaction(opened) as conn:
        snap = run.read_snapshot(conn, pid, _probes({}, {sa_: gate, sb: idle}))
    assert [s[:2] for s in snap["stalls"]] == [["b", "stall:b/r1:ended"]]
    with store.transaction(opened) as conn:
        key = run.write_report(conn, pid, Report("b", "stall:b/r1:ended", "止まった", run.LANE_STALLED, (("moved", "t"),)))
    assert key is not None
    with store.transaction(opened) as conn:
        snap = run.read_snapshot(conn, pid)
        view, _ = lane.read_plan(conn, pid)
    assert snap["reported"] == ["stall:b/r1:ended"] and snap["stall_requests"] == [[key, "b", "stall:b/r1:ended"]]
    assert view.requests[key].body["moved"] == "t"
    # レーンが動き出したら耐久ワークフローがリクエストを閉じる。閉じたリクエストは二度閉じない
    with store.transaction(opened) as conn:
        assert run.withdraw_report(conn, pid, key, "b") is True
        assert run.withdraw_report(conn, pid, key, "b") is None
        view, _ = lane.read_plan(conn, pid)
    assert view.open_requests() == [] and view.requests[key].closed == "レーン b が動き出した"


def test_snapshot_reads_the_last_move_of_a_stalled_lane_from_the_lane_and_sprint_tables(opened):
    """止まったレーンの最後に動いた時刻は、その行の事象とスプリントのステートマシンの事象の最後の時刻（#2585）。"""
    pid = _create(opened, _doc(_decl("a", [[1]])))
    with store.transaction(opened) as conn:
        sid = _start(conn, pid, "a", "r1")
        view, _ = lane.read_plan(conn, pid)
        last = store.read_events(conn, view.lanes["a"].machine_id)[-1].at
        snap = run.read_snapshot(conn, pid, _probes({}, {sid: {"status": "ok"}}))
    (stall,) = snap["stalls"]
    assert stall[:2] == ["a", "stall:a/r1:ended"] and stall[3] == last.isoformat() and stall[4] == "r1"
    assert snap["judged"] is True and snap["unknown"] == []


def test_snapshot_lists_a_lane_whose_last_row_ended_while_its_wrapper_runs(opened):
    """最後の行が終わったのにラッパーが動いているレーンを、写しの halts に載せる。一覧を読めなければ載せない（#3173）。"""
    pid = _create(opened, _doc(_decl("a", [[1]]), _decl("b", [[2]], touches=("src/b",))))
    with store.transaction(opened) as conn:
        lane.end_row(conn, _start(conn, pid, "a", "r1"), "completed", "conductor")
    running = {"w-a": {"running": True}, "w-b": {"running": True}}
    with store.transaction(opened) as conn:
        assert run.read_snapshot(conn, pid, _probes(running, {}))["halts"] == [["a", "r1"]]
        assert run.read_snapshot(conn, pid, _probes({"w-a": {"running": False}}, {}))["halts"] == []
        assert run.read_snapshot(conn, pid, _probes(None, {}))["halts"] == []
        key = run.write_report(conn, pid, Report("a", "halt:a/r1", "止められない", run.HALT_FAILED))
        view, _ = lane.read_plan(conn, pid)
    assert view.requests[key].body["halt"] == "halt:a/r1" and "止められない" in view.requests[key].reason


def test_a_paused_plan_judges_its_running_rows_and_takes_a_stall_report(opened):
    """区切りで止めた計画は終わりの状態でないので、実行中の行の生死を判定し、止まりのリクエストを書いて閉じられる。"""
    pid = _create(opened, _doc(_decl("a", [[1], [2]])))
    with store.transaction(opened) as conn:
        sid = _start(conn, pid, "a", "r1")
        plan.pause_plan(conn, pid, "区切り")
    with store.transaction(opened) as conn:
        snap = run.read_snapshot(conn, pid, _probes({}, {sid: {"status": "ok"}}))
    assert snap["judged"] and [s[1] for s in snap["stalls"]] == ["stall:a/r1:ended"]
    with store.transaction(opened) as conn:
        key = run.write_report(conn, pid, Report("a", "stall:a/r1:ended", "止まった", run.LANE_STALLED))
        assert key is not None and run.withdraw_report(conn, pid, key, "a") is True


def test_a_report_is_not_written_once_the_plan_is_stopped(opened):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    with store.transaction(opened) as conn:
        plan.stop_plan(conn, pid, "放棄")
        assert run.write_report(conn, pid, Report("a", "a/r1", "x")) is None


def test_loop_without_dbos_gives_the_same_decisions():
    """判断のループは DBOS を起動せずに同じ判断を回せる（落ちた後の回復と同じ判断を返す）。"""
    snaps = iter([_snap(wakeable=[("a", "r1")]), _snap(complete=True)])

    def perform(act):
        if isinstance(act, Observe):
            return Done(act, next(snaps))
        if isinstance(act, Launch):
            return Done(act, {"ok": True, "detail": "起動した"})
        return Done(act, True)

    final = loop.run(lambda s, d: run_decide.decide(POLICY, s, d), perform, RunState())
    assert final.as_result() == {"outcome": "completed", "launched": ["a/r1"], "failed": [], "errors": []}


# --- 現状固定（#4575 の Task 1）: 再開の指示の項目を持たない記録から、前と同じ操作の列が出る ---------------------------


def _replay(snaps, launched):
    """読み直しのたびに `snaps` を 1 つずつ JSON を通して渡し（記録から読み戻した形）、出た操作の列を返す。起動の結果は `launched`
    から順に取り、知らせは `request-<番号>`、閉じる・完了は真を返す。読み直しの材料が尽きるか、終われば止める。"""
    snaps, launched = list(snaps), list(launched)
    acts, state, done = [], RunState(), None
    while True:
        nxt = run_decide.decide(POLICY, state, done)
        state = nxt.state
        if nxt.finished:
            return [*acts, ("finished", state.outcome)]
        act = nxt.act
        acts.append(act)
        if isinstance(act, Observe):
            if not snaps:
                return acts
            done = Done(act, json.loads(json.dumps(snaps.pop(0))))
        elif isinstance(act, Launch):
            done = Done(act, launched.pop(0))
        elif isinstance(act, Report):
            done = Done(act, f"request-{len(acts)}")
        else:
            done = Done(act) if isinstance(act, Sleep) else Done(act, True)


def test_4575_a_record_without_recovery_items_replays_into_the_same_acts():
    """11.0.52 が残した形の写し（指示の項目が無い）の並びから、起動・回答の後の起動・止まりの知らせ・中止・終わりが今と同じ順で出る。
    指示の無い消えたレーン（ラッパーが止まった a）は知らせだけで、起動の操作を出さない（受け入れ条件 6・非機能の移行性）。"""
    ok = {"ok": True, "detail": "起動した"}
    running = [("a", "r1", "s1"), ("b", "r1", "s2")]
    stall = ("a", "stall:a/r1:stalled", "レーン a の行 r1: ラッパーが止まった", None, "r1")
    snaps = [
        _snap(wakeable=[("a", "r1"), ("b", "r1")]),
        _snap(running=running, answered=[("b", "r1", "s2", 3)]),
        _snap(running=running, stalls=[stall]),
        _snap(running=running, reported=["stall:a/r1:stalled"], stalls=[stall]),
        _snap(state="cancelled", running=[("a", "r1", "s1")]),
        _snap(state="cancelled"),
    ]
    got = _replay(snaps, [ok, {"ok": False, "detail": "tmux が無い"}, ok, ok, ok])
    reports = [(a.lane, a.key, a.kind) for a in got if isinstance(a, Report)]
    assert reports == [("a", "stall:a/r1:stalled", run_decide.LANE_STALLED)]
    assert [a for a in got if not isinstance(a, Report)] == [
        Observe(),
        Launch("a", "r1"),
        Launch("b", "r1"),
        Sleep(30.0),
        Observe(),
        Launch("b", "r1", resume="s2", seq=3),
        Sleep(30.0),
        Observe(),
        Sleep(30.0),
        Observe(),
        Sleep(30.0),
        Observe(),
        Launch("a", "r1", cancel="s1"),
        Sleep(30.0),
        Observe(),
        ("finished", "stopped"),
    ]
    assert isinstance(got[8], Report)


# --- #4575 の Task 3: 席が無い続きの起動は、起動の許可を通して席の指定を外して打ち直す（決定 6・受け入れ条件 13） ----------------


@pytest.fixture
def lane_launch(fake_launch_lane):
    """`launch_lane` の読み取りを偽にし、`installed_entry` と `replace` の呼び出しを数える。`replace` は `answers` を順に返す。"""
    fake = fake_launch_lane(record=lambda seat: (seat, seat.entry))

    def launch_with(cap, *results, how=None):
        return fake.launch_with({"resume": "s1", "seq": 3} if how is None else how, *results, cap=cap)

    return launch_with, fake.seen, fake.entry


def test_4575_a_continuing_start_without_a_seat_is_launched_through_the_admission(lane_launch):
    launch_with, seen, chosen = lane_launch
    got = launch_with(3, NO_SEAT, {"ok": True, "detail": "起動した"})
    assert got == {"ok": True, "detail": "起動した", "no_seat": True}
    (first, first_entry), (again, again_entry) = seen["replace"]
    assert (first.seated, again.seated, again.seat, again.held) == (True, False, "lane:a:r1", ("w-b",))
    # 席なしの打ち直しは、同じステップで選んだ導入先を使い、選び直さない
    assert first_entry == again_entry == chosen and seen["entry"] == 1


def test_4575_a_continuing_start_without_a_seat_waits_at_the_cap_without_failing(lane_launch):
    launch_with, seen, _ = lane_launch
    got = launch_with(1, NO_SEAT)
    assert got["ok"] is False and got["no_seat"] is True and got["waiting"]["reason"] == launch.MACHINE_LANES
    assert len(seen["replace"]) == 1 and seen["entry"] == 1


def test_4044_a_start_and_a_retry_without_a_seat_write_the_same_version_2_index(lane_launch, tmp_path):
    """行を始める起動と、シートが無い続きの起動の打ち直しは、同じ形のバージョン 2 の索引（保存先と接続先）を書く（_place）。"""
    launch_with, _, _ = lane_launch
    assert launch_with(3, {"ok": True, "detail": "起動した"}, how={})["ok"]
    (first,) = machine.indexed()
    machine.unindex_plan("plan:own")
    assert launch_with(3, NO_SEAT, {"ok": True, "detail": "起動した"})["ok"]
    (again,) = machine.indexed()
    assert (
        first
        == again
        == machine.PlanPlace(
            "plan:own", str(tmp_path), "p6", str(tmp_path / "store"), {"url": f"sqlite:///{tmp_path}/state.db", "exact": True}
        )
    )


def test_4575_other_refusals_of_a_continuing_start_are_returned_as_they_are(lane_launch):
    launch_with, seen, _ = lane_launch
    assert launch_with(3, {"ok": False, "detail": "席が違う"}) == {"ok": False, "detail": "席が違う"}
    assert len(seen["replace"]) == 1


def test_4575_a_start_of_a_row_chooses_the_entry_in_replace_as_now(lane_launch):
    launch_with, seen, _ = lane_launch
    assert launch_with(3, {"ok": True, "detail": "起動した"}, how={})["ok"]
    assert seen["entry"] == 0 and seen["replace"][0][1] is None and seen["replace"][0][0].seated is False


@pytest.mark.parametrize(
    ("snap", "act"),
    [
        (_snap(running=[("a", "r1", "s1")], answered=[("a", "r1", "s1", 3)]), Launch("a", "r1", resume="s1", seq=3)),
        (_snap(state="cancelled", running=[("a", "r1", "s1")]), Launch("a", "r1", cancel="s1")),
    ],
)
def test_4575_a_continuing_start_waiting_at_the_cap_opens_no_launch_failed(snap, act):
    """席なしの打ち直しが上限で待てば、回答の後の起動も中止の起動も失敗に数えず、「起動に失敗した」を開かず、次の読み直しで打ち直す。"""
    capped = {
        "ok": False,
        "no_seat": True,
        "waiting": {"reason": launch.MACHINE_LANES, "machine_lanes": 1, "cap": 1, "unreadable": []},
        "detail": "待つ",
    }
    state = RunState()
    for _ in range(POLICY.attempts + 1):
        got, state, _ = _step(state, Done(Observe(), snap))
        assert got == act
        got, state, _ = _step(state, Done(act, capped))
        assert got == Sleep(30.0)
    assert state.failed == () and state.count(act.key) == 0 and state.unreported == ()


def test_4304_deliver_release_and_assemble_come_out_from_the_reads_alone():
    """受け入れ条件 8: 回答の記録のほかにオーガナイザーのコマンドが無くても、返送・触る場所を外す・組み立ての手が出る。"""
    snap = run_decide.snapshot("running", False, [], [["a", "r1", "s1"]])
    snap = run_decide.with_halts(run_decide.with_stalls(snap, []), [])
    snap = run_decide.with_progress(snap, [["request-1", "a", "r1", False, False, False]], [])
    snap = run_decide.with_merged(snap, [["b", "r1", "s2", False]])
    snap = run_decide.with_release(snap, {"phase": "none", "batch": ["request-3"], "ready": None})
    state, done, acts = RunState(), Done(Observe(), snap), []
    for result in ({"ok": True}, True, {"ok": True, "step": "start"}, None):
        act, state, _ = _step(state, done)
        acts.append(act)
        done = Done(act, result)
    assert acts == [
        run_decide.Deliver("request-1", "a", "r1"),
        run_decide.Release("b", "r1", "s2"),
        run_decide.Assemble(("request-3",)),
        Sleep(30.0),
    ]


# --- #5008: 行を始める起動の前のディスクの空き（受け入れ条件 12・14・15・17） ----------------------------------------------


@pytest.fixture
def disk(monkeypatch, tmp_path):
    """worktree の保存先（`.worktrees`）とステートマシンの DB の保存先（`tmp_path`）を別のファイルシステムに見せ、空きの GiB を
    保存先ごとに決める関数。読んだ保存先を `read` に残す。"""
    import os
    import subprocess
    from collections import namedtuple
    from types import SimpleNamespace

    from ndf.core import disk_space

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    trees = tmp_path / ".worktrees"
    trees.mkdir()
    usage = namedtuple("usage", "total used free")
    read: list = []

    def arrange(trees_gib=100.0, store_gib=100.0):
        def stat(path):
            return SimpleNamespace(st_dev=2 if Path(path) == trees else 1)

        def disk_usage(path):
            read.append(Path(path))
            free = trees_gib if Path(path) == trees else store_gib
            return usage(200 * 2**30, 0, int(free * 2**30))

        monkeypatch.setattr(disk_space, "os", SimpleNamespace(stat=stat, environ=os.environ))
        monkeypatch.setattr(disk_space, "disk_usage", disk_usage)
        return read

    return arrange


@pytest.mark.parametrize(("trees_gib", "store_gib"), [(1.0, 100.0), (100.0, 1.0)])
def test_5008_a_start_of_a_row_is_not_launched_while_the_disk_is_below_the_floor(lane_launch, disk, tmp_path, trees_gib, store_gib):
    """worktree の側でも、別のファイルシステムの DB の側でも、空きが下限（既定 200 GiB の 10% = 20 GiB）を下回れば起動せずに待たせる。"""
    launch_with, seen, _ = lane_launch
    read = disk(trees_gib, store_gib)
    got = launch_with(3, how={})
    assert got["ok"] is False and "final" not in got and got["waiting"]["reason"] == machine.DISK
    (low,) = got["waiting"]["disks"]
    assert (low["free_gib"], low["floor_gib"]) == (1.0, 20.0) and "1.0 GiB" in got["detail"] and "20.0 GiB" in got["detail"]
    assert low["name"] == str(tmp_path / ".worktrees" if trees_gib < 20 else tmp_path)
    assert seen["replace"] == [] and set(read) == {tmp_path / ".worktrees", tmp_path}


def test_5008_a_start_of_a_row_is_launched_as_now_when_the_disk_is_above_the_floor(lane_launch, disk):
    launch_with, seen, _ = lane_launch
    disk(20.0, 20.0)
    assert launch_with(3, {"ok": True, "detail": "起動した"}, how={}) == {"ok": True, "detail": "起動した"}
    assert len(seen["replace"]) == 1


def test_5008_a_continuing_start_is_launched_without_checking_the_disk(lane_launch, disk):
    """回答の後の続きの起動（走っている作業）は、空きが下限を下回っていても確かめずに打つ（受け入れ条件 15）。"""
    launch_with, seen, _ = lane_launch
    read = disk(1.0, 1.0)
    assert launch_with(3, {"ok": True, "detail": "起動した"})["ok"]
    assert read == [] and len(seen["replace"]) == 1


@pytest.mark.parametrize("value", ['"20"', "-1"])
def test_5008_a_floor_setting_that_is_wrong_stops_the_start_for_good(lane_launch, disk, tmp_path, value):
    """下限の設定が数でない・負なら、既定の値に置き換えずに打ち直しても同じ失敗（final）で止め、理由に設定の誤りを出す。"""
    launch_with, seen, _ = lane_launch
    disk(100.0, 100.0)
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "worktree.json").write_text(f'{{"version": 1, "disk": {{"free_floor_gib": {value}}}}}', encoding="utf-8")
    got = launch_with(3, how={})
    assert got["ok"] is False and got["final"] is True and "下限の設定が正しくない" in got["detail"]
    assert seen["replace"] == []
