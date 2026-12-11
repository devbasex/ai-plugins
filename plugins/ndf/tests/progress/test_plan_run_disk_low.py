"""空きの待ちを `disk_low` で知らせ、空きが戻れば閉じる（#5008 の Task 9。受け入れ条件 11・13）。"""

from __future__ import annotations

import pytest

from ndf.progress import lane, plan, store
from ndf.progress.lane import machine
from ndf.progress.plan import run, run_decide
from ndf.progress.plan.run_decide import CloseDisk, Done, Launch, Observe, Policy, Report, RunState, Sleep
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc

POLICY = Policy(poll=30.0, attempts=2)
DISK_LOW = run_decide.DISK_LOW
LOW = [{"name": "/w", "free_gib": 1.0, "floor_gib": 5.0}]
WAITING = {"ok": False, "waiting": {"reason": machine.DISK, "disks": LOW}, "detail": "空きが足りない"}
STARTED = {"ok": True, "detail": "起動した"}


def _snap(state="running", complete=False, wakeable=(), reported=()):
    return run_decide.snapshot(state, complete, list(wakeable), [], list(reported), [])


def _step(state, done):
    nxt = run_decide.decide(POLICY, state, done)
    return nxt.act, nxt.state, nxt.finished


def _waits(*lanes):
    """`lanes` の行 r1 を起動して空きの待ちになった読み直しの後、次の手と状態を返す。"""
    act, state, _ = _step(RunState(), Done(Observe(), _snap(wakeable=[(n, "r1") for n in lanes])))
    return act, state


def test_a_launch_waiting_for_disk_is_not_a_failure_and_opens_one_disk_low_report():
    act, state = _waits("a")
    assert act == Launch("a", "r1")
    act, state, _ = _step(state, Done(act, WAITING))
    assert isinstance(act, Report) and (act.lane, act.key, act.kind) == ("", DISK_LOW, DISK_LOW)
    assert act.detail == "空きが足りない" and dict(act.facts) == {"disks": LOW}
    assert state.failed == () and state.started == () and state.attempts == () and state.disk_waits == ("a/r1",)


def test_two_launches_waiting_in_one_read_open_a_single_report():
    act, state = _waits("a", "b")
    act, state, _ = _step(state, Done(act, WAITING))
    act, state, _ = _step(state, Done(act, "request-1"))
    assert act == Launch("b", "r1")
    act, state, _ = _step(state, Done(act, WAITING))
    assert act == Sleep(30.0) and state.unreported == () and state.disk_waits == ("a/r1", "b/r1")


def test_a_report_still_open_on_the_next_read_is_not_opened_again():
    act, state = _waits("a")
    act, state, _ = _step(state, Done(act, WAITING))
    act, state, _ = _step(state, Done(act, "request-1"))
    assert act == Sleep(30.0)
    act, state, _ = _step(state, Done(Observe(), _snap(wakeable=[("a", "r1")], reported=[DISK_LOW])))
    assert act == Launch("a", "r1") and state.disk_waits == ()
    act, state, _ = _step(state, Done(act, WAITING))
    assert act == Sleep(30.0) and state.unreported == ()


def test_a_report_the_organizer_closed_is_opened_again_while_the_wait_continues():
    act, state = _waits("a")
    act, state, _ = _step(state, Done(act, WAITING))
    act, state, _ = _step(state, Done(act, "request-1"))
    act, state, _ = _step(state, Done(Observe(), _snap(wakeable=[("a", "r1")])))
    assert act == Launch("a", "r1")
    act, state, _ = _step(state, Done(act, WAITING))
    assert isinstance(act, Report) and act.key == DISK_LOW


def test_a_wait_for_another_reason_opens_no_disk_low():
    act, state = _waits("a")
    act, state, _ = _step(state, Done(act, {"ok": False, "waiting": {"reason": machine.RULE}, "detail": "上限"}))
    assert act == Sleep(30.0) and state.unreported == () and state.disk_waits == ()


def test_the_report_is_closed_once_the_launch_after_the_wait_starts():
    act, state, _ = _step(RunState(), Done(Observe(), _snap(wakeable=[("a", "r1")], reported=[DISK_LOW])))
    assert act == Launch("a", "r1")
    act, state, _ = _step(state, Done(act, STARTED))
    assert act == CloseDisk()
    act, state, _ = _step(state, Done(act, True))
    assert act == Sleep(30.0) and DISK_LOW not in state.reported and DISK_LOW not in state.snapshot.reported


def test_the_report_is_closed_when_no_row_is_left_to_start():
    act, state, _ = _step(RunState(), Done(Observe(), _snap(reported=[DISK_LOW])))
    assert act == CloseDisk()


def test_the_report_is_kept_while_a_launch_is_left_or_one_waits_again():
    act, state, _ = _step(RunState(), Done(Observe(), _snap(wakeable=[("a", "r1"), ("b", "r1")], reported=[DISK_LOW])))
    act, state, _ = _step(state, Done(act, STARTED))
    assert act == Launch("b", "r1")
    act, state, _ = _step(state, Done(act, WAITING))
    assert act == Sleep(30.0) and state.disk_waits == ("b/r1",)


@pytest.mark.parametrize("plan_state", [run_decide.CANCELLED, run_decide.COMPLETED])
def test_a_stopped_plan_does_not_close_the_report(plan_state):
    act, _, finished = _step(RunState(), Done(Observe(), _snap(state=plan_state, reported=[DISK_LOW])))
    assert act != CloseDisk()


def test_the_report_is_closed_before_the_plan_completes():
    act, state, _ = _step(RunState(), Done(Observe(), _snap(complete=True, reported=[DISK_LOW])))
    assert act == CloseDisk()
    act, state, _ = _step(state, Done(act, True))
    assert act == run_decide.Complete()


def test_a_close_the_plan_could_not_take_leads_to_reading_the_plan_again():
    act, state, _ = _step(RunState(), Done(Observe(), _snap(reported=[DISK_LOW])))
    act, state, _ = _step(state, Done(act, None))
    assert act == Observe()


# --- 計画のステートマシンのリクエスト ---------------------------------------------------------------


def _create(st):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, _doc(_decl("a", [[1]])), True)


def _notice():
    return Report("", DISK_LOW, "空きが足りない", DISK_LOW, (("disks", LOW),))


def test_disk_low_is_written_as_a_request_and_closed_by_the_step(opened):
    pid = _create(opened)
    with store.transaction(opened) as conn:
        key = run.write_report(conn, pid, _notice())
        assert key is not None
        view, _ = lane.read_plan(conn, pid)
        assert view.requests[key].body["disks"] == LOW and view.requests[key].body["disk"] == DISK_LOW
        assert run.read_snapshot(conn, pid)["reported"] == [DISK_LOW]
        assert run.write_close_disk(conn, pid) is True
        assert run.read_snapshot(conn, pid)["reported"] == []
        assert run.write_close_disk(conn, pid) is None


def test_writing_disk_low_again_while_one_is_open_returns_the_open_key(opened):
    """書いた後に結果を残す前に落ちて、回復が同じ知らせを打ち直しても、2 件目を書かない。"""
    pid = _create(opened)
    with store.transaction(opened) as conn:
        key = run.write_report(conn, pid, _notice())
        assert run.write_report(conn, pid, _notice()) == key
        view, _ = lane.read_plan(conn, pid)
        assert [r.key for r in view.open_requests() if r.body.get("kind") == DISK_LOW] == [key]


def test_write_close_disk_leaves_other_open_requests(opened):
    pid = _create(opened)
    with store.transaction(opened) as conn:
        plan.open_request(conn, pid, {"lane": "a", "kind": run.LAUNCH_FAILED, "launch": "a/r1", "detail": "x"}, "起動できない", "workflow")
        run.write_report(conn, pid, _notice())
        assert run.write_close_disk(conn, pid) is True
        assert run.read_snapshot(conn, pid)["reported"] == ["a/r1"]


def test_write_close_disk_does_not_write_once_the_plan_is_stopped(opened):
    pid = _create(opened)
    with store.transaction(opened) as conn:
        run.write_report(conn, pid, _notice())
        plan.stop_plan(conn, pid, "放棄")
        assert run.write_close_disk(conn, pid) is None
