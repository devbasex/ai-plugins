"""一覧からの割り当て（#4050 の Task 12・受け入れ条件 12、#4088 の 3 点目）。

判断（`run_decide`）は DB を使わずに確かめ、割り当ての耐久ステップ（`run.assign_idle`）と写し（`run.snapshot_of`）は
`opened`（SQLite と PostgreSQL）で確かめる。
"""

from __future__ import annotations

import os
from datetime import timedelta

import pytest

from ndf.progress import lane, model, plan, store
from ndf.progress.lane import machine
from ndf.progress.plan import idle, run, run_decide
from ndf.progress.plan.run_decide import Complete, Done, Launch, Observe, Report, RunState, Sleep
from ndf.progress.lane import launch
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc

POLICY = run_decide.Policy(poll=30.0, attempts=2)


@pytest.fixture(autouse=True)
def _no_liveness_probes(monkeypatch):
    """生死の判定の材料（`ndf relay ls`・`ndf progress wait`）を打たない。"""
    monkeypatch.setattr(launch, "wrappers", lambda run=None, activity=False: None)
    monkeypatch.setattr(launch, "sprint_wait", lambda sprint_id, run=None: None)


def _snap(state="running", complete=False, wakeable=(), running=(), reported=(), halts=(), idle=(), listed_seq=0, free=None, relist=None):
    snap = run_decide.snapshot(state, complete, list(wakeable), list(running), list(reported))
    snap = run_decide.with_halts(run_decide.with_stalls(snap, []), halts)
    return run_decide.with_idle(snap, list(idle), listed_seq, free, relist)


def _step(state, done):
    nxt = run_decide.decide(POLICY, state, done)
    return nxt.act, nxt.state, nxt.finished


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


IDLE = [(5, 10), (6, 10)]


def test_a_free_slot_with_nothing_to_start_assigns_the_head_of_the_list_once_per_observation():
    act, state, _ = _step(RunState(), Done(Observe(), _snap(running=[("a", "r1", "s1")], idle=IDLE, listed_seq=10, free=1)))
    assert act == run_decide.Assign(5, 10, 10) and act.key == "assign:5:10"
    # 足せたら同じ写しで 2 本目を足さず、読み直す
    act, state, _ = _step(state, Done(act, {"ok": True, "lane": "i5"}))
    assert act == Observe()


@pytest.mark.parametrize(
    "snap",
    [
        _snap(running=[("a", "r1", "s1")], idle=IDLE, listed_seq=10, free=0),
        _snap(running=[("a", "r1", "s1")], idle=[], listed_seq=10, free=3),
        _snap(running=[("a", "r1", "s1")], idle=IDLE, listed_seq=10, free=None),
        _snap(state="paused", running=[("a", "r1", "s1")], idle=IDLE, listed_seq=10, free=3),
    ],
    ids=["free-0", "empty-list", "cap-unknown", "paused"],
)
def test_no_lane_is_assigned_without_a_free_slot_a_list_or_a_running_plan(snap):
    act, _, _ = _step(RunState(), Done(Observe(), snap))
    assert not isinstance(act, run_decide.Assign)


def test_no_second_lane_is_assigned_while_an_assigned_lane_has_not_started():
    """一覧から足したレーンが未着手の間は、空きがあっても次の課題を足さない（足しても同じく空きで絞られて始まらない）。"""
    snap = run_decide.with_idle(_snap(running=[("a", "r1", "s1")]), IDLE, 10, 1, None, ["i5"])
    act, _, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Sleep(30.0)


def test_a_row_that_can_start_goes_before_the_list():
    act, _, _ = _step(RunState(), Done(Observe(), _snap(wakeable=[("a", "r2")], idle=IDLE, listed_seq=10, free=3)))
    assert act == Launch("a", "r2")


def test_after_the_last_row_the_wrapper_is_halted_before_a_lane_is_assigned():
    """上限 1 で最後の行を終えたラッパーが動いていると空きは 0。先に止め、止めた後の読み直しで割り当てる（#4088 の 3 点目）。"""
    ended = dict(complete=True, idle=IDLE, listed_seq=10)
    act, state, _ = _step(RunState(), Done(Observe(), _snap(halts=[("a", "r1")], free=0, **ended)))
    assert act == Launch("a", "r1", halt=True)
    act, state, _ = _step(state, Done(act, {"ok": True, "detail": "止めた"}))
    assert act == Sleep(30.0)
    act, state, _ = _step(state, Done(Observe(), _snap(free=1, **ended)))
    assert act == run_decide.Assign(5, 10, 10)


def test_a_halt_that_gave_up_is_reported_before_a_lane_is_assigned():
    ended = dict(complete=True, idle=IDLE, listed_seq=10, halts=[("a", "r1")], free=0)
    act, state, _ = _step(RunState(), Done(Observe(), _snap(**ended)))
    for _ in range(POLICY.attempts):
        act, state, _ = _step(state, Done(act, {"ok": False, "detail": "止められない"}))
        if isinstance(act, Sleep):
            act, state, _ = _step(state, Done(Observe(), _snap(**ended)))
    assert isinstance(act, Report) and act.kind == run_decide.HALT_FAILED


def test_after_the_last_row_a_left_list_assigns_and_an_empty_list_completes():
    act, _, _ = _step(RunState(), Done(Observe(), _snap(complete=True, idle=IDLE, listed_seq=10, free=1)))
    assert act == run_decide.Assign(5, 10, 10)
    act, _, _ = _step(RunState(), Done(Observe(), _snap(complete=True, idle=IDLE, listed_seq=10, free=0)))
    assert act == Sleep(30.0)
    act, _, _ = _step(RunState(), Done(Observe(), _snap(complete=True, listed_seq=10, free=1)))
    assert act == Complete()


def test_an_empty_list_waits_for_the_relist_and_reports_it_once_after_the_grace():
    waiting = {"pending": True, "ended": 20, "overdue": False, "detail": "作り直しが済んでいない"}
    act, state, _ = _step(RunState(), Done(Observe(), _snap(complete=True, free=1, relist=waiting)))
    assert act == Sleep(30.0)
    # 猶予を越えると、古い一覧に課題が残り空きが 0 でも、知らせが 1 回だけ開く
    overdue = _snap(complete=True, free=0, idle=IDLE, listed_seq=10, relist={**waiting, "overdue": True})
    reports = []
    for _ in range(3):
        act, state, _ = _step(state, Done(Observe(), overdue))
        if isinstance(act, Report):
            reports.append(act)
            act, state, _ = _step(state, Done(act, "request-1"))
            overdue = {**overdue, "reported": ["relist:20"]}
        assert act == Sleep(30.0)
    assert [(r.key, r.kind) for r in reports] == [("relist:20", run_decide.RELIST_PENDING)]


def test_a_refused_assignment_is_reported_once_and_the_next_issue_is_assigned():
    snap = _snap(running=[("a", "r1", "s1")], idle=IDLE, listed_seq=10, free=1)
    act, state, _ = _step(RunState(), Done(Observe(), snap))
    act, state, _ = _step(state, Done(act, {"ok": False, "detail": "規則に反する"}))
    assert isinstance(act, Report) and act.key == "assign:5:10" and "規則に反する" in act.detail
    act, state, _ = _step(state, Done(act, "request-1"))
    assert state.assign_failed == ((5, 10),)
    for _ in range(3):
        act, state, _ = _step(state, Done(Observe(), snap))
        assert act == run_decide.Assign(6, 10, 10, skipped=((5, 10),))
    # 一覧を作り直す（項目の世代が進む）と、5 を候補へ戻す
    act, _, _ = _step(state, Done(Observe(), _snap(running=[("a", "r1", "s1")], idle=[(5, 12), (6, 12)], listed_seq=12, free=1)))
    assert act == run_decide.Assign(5, 12, 12)


def test_a_stale_assignment_reads_again_without_a_report():
    act, state, _ = _step(RunState(), Done(Observe(), _snap(running=[("a", "r1", "s1")], idle=IDLE, listed_seq=10, free=1)))
    act, state, _ = _step(state, Done(act, {"ok": False, "stale": True}))
    assert act == Observe() and state.unreported == () and state.assign_failed == ()


def test_complete_carries_the_refused_issues():
    act, state, _ = _step(RunState(assign_failed=((5, 10),)), Done(Observe(), _snap(complete=True, idle=[(5, 10)], listed_seq=10, free=1)))
    assert act == Complete(skipped=((5, 10),))


def test_still_skipped_skips_only_while_the_failure_is_as_new_as_the_item():
    assert run_decide.still_skipped([(5, 10), (6, 10)], [(5, 10)]) == {5}
    assert run_decide.still_skipped([(5, 12), (6, 10)], [(5, 10)]) == set()
    assert run_decide.still_skipped([(5, 12)], [(5, 10), (5, 12)]) == {5}


def test_a_snapshot_from_an_older_version_without_the_list_keys_is_read_with_defaults():
    old = {k: v for k, v in _snap(complete=True).items() if k not in ("idle", "listed_seq", "relist", "free")}
    act, _, _ = _step(RunState(), Done(Observe(), old))
    assert act == Complete()
    old = {k: v for k, v in _snap(running=[("a", "r1", "s1")]).items() if k not in ("idle", "listed_seq", "relist", "free")}
    act, _, _ = _step(RunState(launched=("a/r1",)), Done(Observe(), old))
    assert act == Sleep(30.0)


def _list_idle(conn, pid, issues, ended_seq=0):
    """一覧（`idle_listed`）を書く。中身は `idle.relist` が書く形で、GitHub を読まない。"""
    items = [{"issue": n, "title": f"課題 {n}", "milestone": "01 a", "milestone_order": 1} for n in issues]
    at = "2026-11-29T00:00:00+00:00"
    body = {"items": items, "ended_seq": ended_seq, "milestones": [1], "fetch_seq": 0, "fetched_at": at, "listed_at": at}
    return idle._append(conn, pid, [model.EventDraft("idle_listed", "organizer", payload=body)])[-1]


def _assign_spec(progress_url, root, pid):
    return {"url": progress_url, "root": str(root), "plan_id": pid}


def test_assign_idle_adds_the_head_as_a_lane_after_the_unfinished_lanes(opened, progress_url, root):
    pid = _create(opened, _doc(_decl("a", [[1]]), _decl("b", [[2]], touches=("src/b",))))
    with store.transaction(opened) as conn:
        sa_ = _start(conn, pid, "a", "r1")
        lane.end_row(conn, sa_, "completed", "workflow")
        seq = _list_idle(conn, pid, [5, 6])
    got = run.assign_idle(_assign_spec(progress_url, root, pid), 5, seq, seq, [])
    assert got == {"ok": True, "lane": "i5"}
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, pid)
        events = store.read_events(conn, pid)
    added = events[-1].draft
    assert added.kind == "lane_added" and added.actor == "workflow" and added.payload["idle"] == 5
    assert list(view.lanes["i5"].touches) == []
    assert list(view.lanes["i5"].after) == ["b"]
    assert [set(r.issues()) for r in rows["i5"]] == [{5}] and rows["i5"][0].input["kind"] == "sprint"
    # 足したレーンは次の読み直しで、after の b が終わっていなくても行を始める起動になる（スプリントの行は設計から流れる。#4050 の決定 2）
    assert ("i5", "r1") in lane.wakeable_lanes(view, rows)
    # 一覧から外れ、同じ手を打ち直しても 2 本目を足さない
    assert [i.issue for i in idle.current(view, rows)] == [6]
    assert run.assign_idle(_assign_spec(progress_url, root, pid), 5, seq, seq, []) == {"ok": False, "stale": True}


def test_with_one_free_slot_an_assigned_lane_waiting_on_a_pending_source_stops_further_assignment(opened, progress_url, root, monkeypatch):
    """上限 2・a が r1 を実行中で r2 が未着手・b が after a/r2 のとき、空き 1 で足した i5 も空きで絞られる。次の読み直しで
    i6 を足さず、空きが 2 になって a/r2 か i5 が始まるのを待つ（決定 15 と一覧の割り当て）。"""
    monkeypatch.setattr(machine, "cap", lambda *a, **k: 2)
    pid = _create(opened, _doc(_decl("a", [[1], [3]]), _decl("b", [[2]], touches=("src/b",), after=("a/r2",))))
    with store.transaction(opened) as conn:
        _start(conn, pid, "a", "r1")
        seq = _list_idle(conn, pid, [5, 6])
    snap = _snapshot(opened, pid)
    assert snap["free"] == 1 and snap["wakeable"] == [] and snap["assigned"] == []
    act, state, _ = _step(RunState(launched=("a/r1",)), Done(Observe(), snap))
    assert act == run_decide.Assign(5, seq, seq)
    assert run.assign_idle(_assign_spec(progress_url, root, pid), 5, seq, seq, []) == {"ok": True, "lane": "i5"}
    snap = _snapshot(opened, pid)
    assert snap["free"] == 1 and snap["wakeable"] == [] and snap["assigned"] == ["i5"]
    act, _, _ = _step(state, Done(Observe(), snap))
    assert not isinstance(act, run_decide.Assign)


def test_assign_idle_is_stale_after_an_adjustment_or_a_pause(opened, progress_url, root):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    with store.transaction(opened) as conn:
        seq = _list_idle(conn, pid, [5, 6])
        idle.adjust(conn, pid, 6, "pin", "急ぐ", "organizer")
    assert run.assign_idle(_assign_spec(progress_url, root, pid), 5, seq, seq, []) == {"ok": False, "stale": True}
    with store.transaction(opened) as conn:
        plan.pause_plan(conn, pid, "区切り")
        now = lane.read_view(conn, pid)[0].idle.idle_seq
    assert run.assign_idle(_assign_spec(progress_url, root, pid), 6, now, now, []) == {"ok": False, "stale": True}


def test_assign_idle_skips_the_refused_head_it_was_given(opened, progress_url, root):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    with store.transaction(opened) as conn:
        seq = _list_idle(conn, pid, [5, 6])
    got = run.assign_idle(_assign_spec(progress_url, root, pid), 6, seq, seq, [[5, seq]])
    assert got == {"ok": True, "lane": "i6"}


def test_assign_idle_returns_the_refusal_and_writes_nothing(opened, progress_url, root, monkeypatch):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    with store.transaction(opened) as conn:
        seq = _list_idle(conn, pid, [5])

    def refuse(conn, pid, decl, request=None, actor="organizer", idle=None):
        real(conn, pid, decl, request, actor, idle)
        raise model.Refused("規則に反する")

    real = plan.add_lane
    monkeypatch.setattr(plan, "add_lane", refuse)
    assert run.assign_idle(_assign_spec(progress_url, root, pid), 5, seq, seq, []) == {"ok": False, "detail": "規則に反する"}
    view, _ = _view_of(opened, pid)
    assert "i5" not in view.lanes


def _view_of(st, pid):
    with store.transaction(st) as conn:
        return lane.read_view(conn, pid)


def test_snapshot_carries_the_list_the_free_slots_and_the_relist_wait(opened, monkeypatch):
    monkeypatch.setattr(machine, "cap", lambda *a, **k: 2)
    pid = _create(opened, _doc(_decl("a", [[1]])))
    with store.transaction(opened) as conn:
        sid = _start(conn, pid, "a", "r1")
        seq = _list_idle(conn, pid, [5, 6])
        idle.adjust(conn, pid, 6, "pin", "急ぐ", "organizer")
    snap = _snapshot(opened, pid)
    # pin した 6 が先頭で、項目の世代は調整の番号。5 は一覧の番号のまま
    assert snap["idle"][0][0] == 6 and snap["idle"][0][1] > seq and snap["idle"][1] == [5, seq]
    assert snap["listed_seq"] == snap["idle"][0][1] and snap["free"] == 1 and snap["relist"]["pending"] is False
    with store.transaction(opened) as conn:
        lane.end_row(conn, sid, "completed", "workflow")
        view, rows = lane.read_view(conn, pid)
    later = view.idle.ended_at + timedelta(seconds=idle.relist_after())
    got = run.snapshot_of(view, rows, now=later)
    assert got["relist"]["pending"] is True and got["relist"]["overdue"] is True and got["relist"]["ended"] == view.idle.ended_seq
    assert f"ndf lanes idle refresh {view.name}" in got["relist"]["detail"]
    assert run.snapshot_of(view, rows, now=view.idle.ended_at)["relist"]["overdue"] is False


def test_advance_puts_the_workflow_marker_first(monkeypatch, tmp_path):
    monkeypatch.setenv("NDF_LANES_RUN", "")

    def stop(*a, **k):
        raise RuntimeError("読む前に止める")

    monkeypatch.setattr(run.store, "open_store", stop)
    with pytest.raises(RuntimeError):
        run.advance(run.Where(tmp_path, "sqlite://", REPO, tmp_path), "p6", POLICY)
    assert os.environ["NDF_LANES_RUN"] == "p6"
