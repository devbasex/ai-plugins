"""PR をマージしたスプリントの触る場所を外す（#4304 の受け入れ条件 5・I6）。

判断（`run_decide`）とマージの記録の読み方（`run_merged.merge_counted`）は DB を使わずに確かめる。`run_merged.merged_rows` と
`run.write_release` は `opened`（SQLite と PostgreSQL）で確かめる。スプリントの事象は差し替えて渡す。
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from ndf.progress import lane, model, plan, store
from ndf.progress.plan import run, run_decide, run_merged
from ndf.progress.plan.run_decide import Done, Launch, Observe, Policy, Release, RunState, Sleep
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc

POLICY = Policy(poll=30.0, attempts=2)


def _snap(*merged, state="running", wakeable=()):
    snap = run_decide.snapshot(state, False, list(wakeable), [["a", "r1", "s1"]])
    return run_decide.with_merged(run_decide.with_halts(run_decide.with_stalls(snap, []), []), list(merged))


def _step(state, done):
    nxt = run_decide.decide(POLICY, state, done)
    return nxt.act, nxt.state


# --- 判断（純粋） ----------------------------------------------------------------------------------


def test_4304_a_merged_row_is_released_and_a_reopened_row_is_restored_before_launching():
    act, state = _step(RunState(), Done(Observe(), _snap(["a", "r1", "s1", False], ["b", "r1", "s2", True], wakeable=[["c", "r1"]])))
    assert act == Release("a", "r1", "s1")
    act, state = _step(state, Done(act, True))
    assert act == Release("b", "r1", "s2", restore=True)
    # 1 回の観測で同じ手を 2 回出さず、外し終えたら今のとおり起動へ進む
    act, state = _step(state, Done(act, True))
    assert act == Launch("c", "r1")


def test_4304_a_paused_plan_still_releases_touches():
    act, _ = _step(RunState(), Done(Observe(), _snap(["a", "r1", "s1", False], state="paused")))
    assert act == Release("a", "r1", "s1")


def test_4304_a_stopped_plan_does_not_release_touches():
    act, _ = _step(RunState(), Done(Observe(), _snap(["a", "r1", "s1", False], state="cancelled")))
    assert not isinstance(act, Release)


def test_4304_a_release_the_plan_could_not_take_leads_to_reading_again():
    act, state = _step(RunState(), Done(Observe(), _snap(["a", "r1", "s1", False])))
    act, _ = _step(state, Done(act, None))
    assert isinstance(act, Observe)


def test_4304_a_snapshot_recorded_before_the_merged_rows_existed_has_none():
    snap = run_decide.snapshot("running", False, [], [])
    snap.pop("merged")
    assert run_decide.Snapshot.of(snap).merged == []
    act, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Sleep(30.0)


# --- マージの記録の読み方 ----------------------------------------------------------------------------


def _ev(seq, kind, row="pull-request", **payload):
    return model.Event(seq, datetime(2026, 11, 30, tzinfo=UTC), model.EventDraft(kind, "conductor", row, payload=payload))


def _step_ev(seq, step, merge, status="ok"):
    report = {"tool": "plan", "status": status, "summary": "s", "metrics": {"round": 0, "steps": 3, **({"merge": merge} if merge else {})}}
    return _ev(seq, run_merged.STEP_EVENT, step=step, status="finished", report=report)


@pytest.mark.parametrize(
    ("events", "counted"),
    [
        # 工程「Pull Request」のマージ・マージ済み
        ([_step_ev(1, "pr-merge", "merged")], True),
        ([_step_ev(1, "pr-merge", "already")], True),
        # マージを先送りしただけなら外さない。値の無い記録（この変更の前の記録）も数えない
        ([_step_ev(1, "pr-merge", "deferred")], False),
        ([_step_ev(1, "pr-merge", None)], False),
        # 先送りの後のデプロイの release-merge の成功で外す。止まった release は数えない
        ([_step_ev(1, "pr-merge", "deferred"), _step_ev(2, "release", "merged")], True),
        ([_step_ev(1, "pr-merge", "deferred"), _step_ev(2, "release", "merged", status="stopped")], False),
        # 回答の待ちの記録（結果を持たない）は数えない
        ([_ev(1, run_merged.STEP_EVENT, step="pr-merge", status="waiting", report=None)], False),
        # ほかのステップ（設計書の PR のマージなど）は数えない
        ([_step_ev(1, "design-merge", "merged")], False),
        # 直近の開き直し（どの工程のものでも）より前のマージの記録は数えない。開き直しの後のマージでまた数える
        ([_step_ev(1, "pr-merge", "merged"), _ev(2, run_merged.REOPENED, row="impl")], False),
        ([_step_ev(1, "pr-merge", "deferred"), _step_ev(2, "release", "merged"), _ev(3, run_merged.REOPENED, row="deploy")], False),
        ([_step_ev(1, "pr-merge", "merged"), _ev(2, run_merged.REOPENED, row="impl"), _step_ev(3, "pr-merge", "merged")], True),
        ([], False),
    ],
)
def test_4304_merge_counted_reads_the_merge_records_after_the_last_reopen(events, counted):
    assert run_merged.merge_counted(events) is counted


# --- 状態機械を読む・書く ------------------------------------------------------------------------------


def _create(st, doc):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, doc, True)


def _start(conn, pid, lane_name, key):
    view, _ = lane.read_plan(conn, pid)
    sid = store.create_machine(conn, ("sprint", REPO, f"{lane_name}-{key}"), view.lanes[lane_name].machine_id, None, [])
    lane.start_row(conn, pid, lane_name, key, sid)
    return sid


def _loop_decl(name):
    return {**_decl(name, [], touches=(f"src/{name}",)), "rows": [{"kind": "loop", "loop": name}]}


@pytest.fixture
def sprint_events(monkeypatch):
    """スプリントのステートマシンの事象を差し替える（子の ID → 事象の並び）。ほかのステートマシンは今のとおり読む。"""
    found: dict[str, list[model.Event]] = {}
    real = store.read_events

    def read(conn, machine_id, after=0):
        return found[machine_id] if machine_id in found else real(conn, machine_id, after)

    monkeypatch.setattr(run.store, "read_events", read)
    return found


def _merged(st, pid):
    with store.transaction(st) as conn:
        view, rows = lane.read_view(conn, pid)
        return run_merged.merged_rows(conn, view, rows)


def test_4304_merged_rows_release_merged_sprints_but_not_loop_rows_and_restore_reopened_ones(opened, sprint_events):
    pid = _create(opened, _doc(_decl("a", [[1]]), _decl("b", [[2]], touches=("src/b",)), _loop_decl("c")))
    with store.transaction(opened) as conn:
        sa_, sb, sc = (_start(conn, pid, n, "r1") for n in ("a", "b", "c"))
    merged = [_step_ev(1, "pr-merge", "merged")]
    sprint_events.update({sa_: merged, sb: [_step_ev(1, "pr-merge", "deferred")], sc: merged})
    assert _merged(opened, pid) == [("a", "r1", sa_, False)]

    with store.transaction(opened) as conn:
        assert run.write_release(conn, pid, Release("a", "r1", sa_)) is True
        # 耐久ステップの回復で 2 回目を打っても、外した記録は 1 つだけ
        assert run.write_release(conn, pid, Release("a", "r1", sa_)) is False
    assert _merged(opened, pid) == []

    # 外した後に工程を開き直すと、比較へ戻す行になる
    sprint_events[sa_] = [*merged, _ev(2, run_merged.REOPENED, row="impl")]
    assert _merged(opened, pid) == [("a", "r1", sa_, True)]
    with store.transaction(opened) as conn:
        assert run.write_release(conn, pid, Release("a", "r1", sa_, restore=True)) is True
        assert run.write_release(conn, pid, Release("a", "r1", sa_, restore=True)) is False
        view, _ = lane.read_plan(conn, pid)
        kinds = [e.draft.kind for e in store.read_events(conn, pid) if e.draft.kind.startswith("touches_")]
    assert view.released == frozenset() and kinds == ["touches_released", "touches_restored"]


_ADD = ("add", lambda conn, pid: plan.add_lane(conn, pid, _decl("x", [[3]])))
_SET = ("set", lambda conn, pid: plan.change_lane(conn, pid, "b", {"touches": ["src/a"]}, "広げる"))


@pytest.mark.parametrize(("name", "change"), [_ADD, _SET])
def test_4304_a_lane_touching_the_released_place_can_be_added_and_set(opened, sprint_events, refused, name, change):
    """マージの記録のあるスプリントの触る場所を外すと、同じ場所を触るレーンの追加と触る場所の変更（`ndf lanes set`）が
    I13 に断られない（受け入れ条件 5）。"""
    pid = _create(opened, _doc(_decl("a", [[1]]), _decl("b", [[2]], touches=("src/b",))))
    with store.transaction(opened) as conn:
        sid = _start(conn, pid, "a", "r1")
    # マージの記録の前と、マージを先送りしただけの間は断られる
    sprint_events[sid] = [_step_ev(1, "pr-merge", "deferred")]
    assert _merged(opened, pid) == []
    assert "I13" in refused(opened, lambda conn: change(conn, pid))

    sprint_events[sid].append(_step_ev(2, "release", "merged"))
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, pid)
        for lane_name, row, s, restore in run_merged.merged_rows(conn, view, rows):
            run.write_release(conn, pid, Release(lane_name, row, s, restore))
    with store.transaction(opened) as conn:
        change(conn, pid)
        view, rows = lane.read_view(conn, pid)
    assert lane.plan_errors(view, rows) == []


def test_4304_a_release_is_not_written_once_the_plan_is_stopped(opened):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    with store.transaction(opened) as conn:
        sid = _start(conn, pid, "a", "r1")
        plan.stop_plan(conn, pid, "止める")
    with store.transaction(opened) as conn:
        assert run.write_release(conn, pid, Release("a", "r1", sid)) is None
