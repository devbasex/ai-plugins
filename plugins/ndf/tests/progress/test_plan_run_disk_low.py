"""計画を進める耐久ワークフローの、ディスクの空きの待ちの知らせ `disk_low`（#5008 の受け入れ条件 11・13）。"""

from __future__ import annotations

import pytest

from ndf.progress import lane, plan, store
from ndf.progress.lane import launch, machine
from ndf.progress.plan import run, run_decide, run_disk
from ndf.progress.plan.run_decide import CloseDisk, Done, Launch, Observe, Policy, Report, RunState, Sleep
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc

POLICY = Policy(poll=30.0, attempts=2)
DISKS = [{"name": "/work/.worktrees", "free_gib": 3.2, "floor_gib": 20.0}]
WAITED = {
    "ok": False,
    "waiting": {"reason": machine.DISK, "disks": DISKS},
    "detail": "/work/.worktrees の空き 3.2 GiB が下限 20.0 GiB を下回った",
}
OK = {"ok": True, "detail": "起動した"}


def _snap(wakeable=(), reported=(), state="running"):
    snap = run_decide.snapshot(state, False, list(wakeable), [], list(reported), [])
    return run_decide.with_halts(run_decide.with_stalls(snap, []), [])


def _step(state, done):
    nxt = run_decide.decide(POLICY, state, done)
    return nxt.act, nxt.state


@pytest.fixture(autouse=True)
def _no_liveness_probes(monkeypatch):
    monkeypatch.setattr(launch, "wrappers", lambda run=None, activity=False: None)
    monkeypatch.setattr(launch, "sprint_wait", lambda sprint_id, run=None: None)


def test_a_launch_waiting_for_disk_is_not_a_failure_and_opens_one_disk_low_report():
    """空きで待たされた起動は失敗に数えず、待たされた起動が 2 つでも `disk_low` を 1 件だけ開く（受け入れ条件 11）。"""
    act, state = _step(RunState(), Done(Observe(), _snap(wakeable=[("a", "r1"), ("b", "r1")])))
    assert act == Launch("a", "r1")
    act, state = _step(state, Done(act, WAITED))
    reports = []
    while act != Sleep(30.0):
        if isinstance(act, Report):
            reports.append(act)
            act, state = _step(state, Done(act, "request-1"))
        else:
            assert act == Launch("b", "r1")
            act, state = _step(state, Done(act, WAITED))
    (report,) = reports
    assert (report.kind, report.key, dict(report.facts)["disks"]) == (run_decide.DISK_LOW, run_decide.DISK_LOW, DISKS)
    assert "3.2 GiB" in report.detail and "20.0 GiB" in report.detail
    assert state.failed == () and state.count("a/r1") == 0 and state.count("b/r1") == 0 and state.errors == ()
    # 開いている間は、次の読み直しで待たされても足さない
    act, state = _step(state, Done(Observe(), _snap(wakeable=[("a", "r1")], reported=[run_decide.DISK_LOW])))
    assert act == Launch("a", "r1")
    act, state = _step(state, Done(act, WAITED))
    assert act == Sleep(30.0) and state.unreported == ()


def test_the_report_is_closed_once_the_launch_after_the_wait_starts():
    """空きが戻り、待たせた起動をもう一度実行して起動できたら、人が手で直さなくても `disk_low` を閉じる（受け入れ条件 13）。"""
    reported = [run_decide.DISK_LOW]
    act, state = _step(RunState(), Done(Observe(), _snap(wakeable=[("a", "r1")], reported=reported)))
    assert act == Launch("a", "r1")
    act, state = _step(state, Done(act, OK))
    assert act == CloseDisk()
    act, state = _step(state, Done(act, True))
    assert act == Sleep(30.0) and state.launched == ("a/r1",)


def test_the_report_stays_open_while_the_launch_still_waits():
    act, state = _step(RunState(), Done(Observe(), _snap(wakeable=[("a", "r1")], reported=[run_decide.DISK_LOW])))
    act, state = _step(state, Done(act, WAITED))
    assert act == Sleep(30.0)


def test_write_close_disk_closes_the_open_disk_low_request(opened):
    """閉じる手は、計画のステートマシンに開いている `disk_low` のリクエストを閉じる（止めた記録を DB から外す）。"""
    st = opened
    with store.transaction(st) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[1]])), True)
    with store.transaction(st) as conn:
        assert run.write_report(conn, pid, Report("", run_decide.DISK_LOW, "空きが足りない", run_decide.DISK_LOW, (("disks", DISKS),)))
    with store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, pid)
        (req,) = [r for r in view.open_requests() if r.body.get("kind") == run_decide.DISK_LOW]
        assert req.body["disks"] == DISKS
        assert run_disk.write_close_disk(conn, pid, run.REPORT_ACTOR) is True
    with store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, pid)
        assert [r for r in view.open_requests() if r.body.get("kind") == run_decide.DISK_LOW] == []
        assert run_disk.write_close_disk(conn, pid, run.REPORT_ACTOR) is None
