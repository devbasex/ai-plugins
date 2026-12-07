"""`change_lanes` と `add_lane_with` の前置き（ロック・同期・読み直し）と、書く事象の組み立てを固定する（I-005 の前に足す）。"""

from __future__ import annotations

import json
from pathlib import Path

from ndf.progress import lane, model, plan, store
from ndf.progress.lane.types import MOVED
from ndf.progress.plan.merge_sync import MergeFilesRead, MergeSource
from plan_decls import REPO, doc, sprint_decl, sprint_doc, work
from plan_decls import decl as _decl

SA = sprint_doc("sa", work("w1", [1], ("src/a/",)), work("w2", [2], ("src/b/",)), work("w3", [3], ("src/c/",)))
SB = sprint_doc("sb", work("w3", [3], ("src/c/",)))


def _plan(st):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, doc(_decl("a", [[1]], touches=("src/a",)), _decl("b", [[2]], touches=("src/b",))), True)


def _with_sa(st, *others):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, doc(sprint_decl("la", "sa"), *others), True, {"sa": SA})


def _events_after(st, pid, seq):
    with store.transaction(st) as conn:
        return [e.draft for e in store.read_events(conn, pid)][seq:]


def _count(st, pid):
    return len(_events_after(st, pid, 0))


def _request(st, pid, lane_name):
    with store.transaction(st) as conn:
        return plan.open_request(conn, pid, {"lane": lane_name, "want": "変える"}, "急ぐ", "workflow")


def _spy(monkeypatch):
    """ロック・同期・読み直しの呼ばれた順を記録する。"""
    calls: list[str] = []
    lock, read, sync = lane.lock_plan, lane.read_view, plan.sync_merge_files

    def spy_lock(conn, pid):
        calls.append("lock")
        return lock(conn, pid)

    def spy_read(conn, pid, *a, **k):
        calls.append("read")
        return read(conn, pid, *a, **k)

    def spy_sync(conn, pid, merge, actor):
        calls.append(f"sync:{actor}")
        return sync(conn, pid, merge, actor)

    monkeypatch.setattr(lane, "lock_plan", spy_lock)
    monkeypatch.setattr(lane, "read_view", spy_read)
    monkeypatch.setattr(plan, "sync_merge_files", spy_sync)
    return calls


def _merge():
    return MergeSource(MergeFilesRead(("docs/x.md",), None, None, None))


# --- 前置き: ロック → 同期 → 読み直し ---------------------------------------------------------------


def test_change_lanes_locks_then_syncs_then_reads(opened, monkeypatch):
    pid = _plan(opened)
    calls = _spy(monkeypatch)
    with store.transaction(opened) as conn:
        plan.change_lanes(conn, pid, [("a", {"touches": ["src/a2"]})], "広げる", how=plan.Changing(merge=_merge()))
    assert calls[:3] == ["lock", "sync:organizer", "read"]


def test_add_lane_with_locks_then_syncs_then_reads(opened, monkeypatch):
    pid = _plan(opened)
    calls = _spy(monkeypatch)
    with store.transaction(opened) as conn:
        plan.add_lane_with(conn, pid, _decl("c", [[3]], touches=("src/c",)), plan.Adding(merge=_merge()))
    assert calls[:3] == ["lock", "sync:organizer", "read"]


def test_without_merge_both_lock_then_read_and_write_no_list(opened, monkeypatch):
    pid = _plan(opened)
    calls = _spy(monkeypatch)
    with store.transaction(opened) as conn:
        plan.change_lanes(conn, pid, [("a", {"touches": ["src/a2"]})], "広げる")
    assert calls[:2] == ["lock", "read"]
    calls.clear()
    with store.transaction(opened) as conn:
        plan.add_lane_with(conn, pid, _decl("c", [[3]], touches=("src/c",)), plan.Adding())
    assert calls[:2] == ["lock", "read"]
    assert all(d.kind != lane.MERGE_FILES_SET for d in _events_after(opened, pid, 0))


def test_a_refused_change_still_took_the_lock_before_reading(opened, refused, monkeypatch):
    pid = _plan(opened)
    calls = _spy(monkeypatch)
    assert "nothing" in refused(opened, lambda conn: plan.change_lanes(conn, pid, [("nothing", {"touches": ["x"]})], "無い"))
    assert calls[:2] == ["lock", "read"]


# --- change_lanes の事象 ----------------------------------------------------------------------------


def test_change_lanes_writes_the_changes_then_closes_the_request_with_the_same_reason(opened):
    pid = _plan(opened)
    req = _request(opened, pid, "a")
    seq = _count(opened, pid)
    with store.transaction(opened) as conn:
        got = plan.change_lanes(conn, pid, [("a", {"touches": ["src/a2"]}), ("b", {"touches": ["src/b2"]})], "広げる", req)
    assert got is None
    drafts = _events_after(opened, pid, seq)
    assert [(d.kind, d.actor, d.row_key, d.reason) for d in drafts] == [
        ("lane_changed", "organizer", "a", "広げる"),
        ("lane_changed", "organizer", "b", "広げる"),
        ("request_closed", "organizer", req, "広げる"),
    ]
    assert drafts[0].payload["touches"] == ["src/a2"] and drafts[1].payload["touches"] == ["src/b2"]
    assert drafts[0].payload["batch"] == drafts[1].payload["batch"]


def test_change_lane_is_change_lanes_with_one_change(opened):
    pid = _plan(opened)
    seq = _count(opened, pid)
    with store.transaction(opened) as conn:
        plan.change_lane(conn, pid, "b", {"after": ["a"]}, "待つ")
    [d] = _events_after(opened, pid, seq)
    assert (d.kind, d.actor, d.row_key, d.reason, d.payload) == ("lane_changed", "organizer", "b", "待つ", {"after": ["a"]})


# --- add_lane_with の事象 ---------------------------------------------------------------------------


def test_add_lane_with_by_default_writes_lane_added_by_the_organizer_without_idle(opened):
    pid = _plan(opened)
    seq = _count(opened, pid)
    with store.transaction(opened) as conn:
        tid = plan.add_lane_with(conn, pid, _decl("c", [[3]], touches=("src/c",)), plan.Adding())
    assert tid == model.machine_id("lane", REPO, lane.lane_table_name("p6", "c"))
    [d] = _events_after(opened, pid, seq)
    assert (d.kind, d.actor, d.row_key, d.reason) == ("lane_added", "organizer", "c", None)
    assert "idle" not in d.payload


def test_add_lane_with_actor_and_idle_change_only_the_writer_and_the_idle_issue(opened):
    pid = _plan(opened)
    seq = _count(opened, pid)
    with store.transaction(opened) as conn:
        plan.add_lane_with(conn, pid, _decl("c", [[3]], touches=("src/c",)), plan.Adding())
        plan.add_lane_with(conn, pid, _decl("d", [[4]], touches=("src/d",)), plan.Adding(actor=model.WORKFLOW_ACTOR, idle=4))
    plain, assigned = _events_after(opened, pid, seq)
    assert (assigned.kind, assigned.actor, assigned.row_key) == ("lane_added", model.WORKFLOW_ACTOR, "d")
    assert assigned.payload["idle"] == 4
    assert set(assigned.payload) - set(plain.payload) == {"idle"}


def test_assign_lane_is_add_lane_with_the_workflow_and_the_issue(opened):
    pid = _plan(opened)
    seq = _count(opened, pid)
    with store.transaction(opened) as conn:
        plan.assign_lane(conn, pid, _decl("c", [[3]], touches=("src/c",)), "3")
    [d] = _events_after(opened, pid, seq)
    assert (d.kind, d.actor, d.payload["idle"]) == ("lane_added", model.WORKFLOW_ACTOR, 3)


def test_add_lane_closes_the_request_after_the_lane_with_its_own_reason(opened):
    pid = _plan(opened)
    req = _request(opened, pid, "a")
    seq = _count(opened, pid)
    with store.transaction(opened) as conn:
        plan.add_lane(conn, pid, _decl("c", [[3]], touches=("src/c",)), req)
    drafts = _events_after(opened, pid, seq)
    assert [(d.kind, d.actor, d.row_key, d.reason) for d in drafts] == [
        ("lane_added", "organizer", "c", None),
        ("request_closed", "organizer", req, "レーン c を足した"),
    ]


def test_replace_writes_lane_added_then_the_repointed_afters_with_the_moved_row_then_the_close(opened, tmp_path):
    pid = _with_sa(opened, _decl("x", [[9]], touches=("docs/",), after=("la/w3",)), _decl("z", [[8]], touches=("lib/",), after=("la",)))
    req = _request(opened, pid, "la")
    path = tmp_path / "sb.json"
    path.write_text(json.dumps(SB), encoding="utf-8")
    seq = _count(opened, pid)
    with store.transaction(opened) as conn:
        plan.add_lane(conn, pid, sprint_decl("lb", "sb"), req, plan.read_plan_file(Path(path)), ("la", "r3"))
    drafts = _events_after(opened, pid, seq)
    why = "行 la/r3 をレーン lb へ移す"
    plan_drafts = [d for d in drafts if d.kind in ("lane_added", "lane_changed", "request_closed")]
    assert [(d.kind, d.row_key) for d in plan_drafts] == [
        ("lane_added", "lb"),
        ("lane_changed", "x"),
        ("lane_changed", "z"),
        ("request_closed", req),
    ]
    changed = {d.row_key: d for d in plan_drafts if d.kind == "lane_changed"}
    assert {n: (d.actor, d.reason, d.payload) for n, d in changed.items()} == {
        "x": ("organizer", why, {"after": ["lb/r1"], MOVED: "la/r3"}),
        "z": ("organizer", why, {"after": ["la", "lb/r1"], MOVED: "la/r3"}),
    }
    assert plan_drafts[-1].reason == "レーン lb を足した"
    assert plan_drafts[0].payload["after"] == ["la/r1", "la/r2"]


def test_without_replace_no_lane_changed_is_written(opened):
    pid = _plan(opened)
    seq = _count(opened, pid)
    with store.transaction(opened) as conn:
        plan.add_lane(conn, pid, _decl("c", [[3]], touches=("src/c",), after=("a",)))
    assert [d.kind for d in _events_after(opened, pid, seq)] == ["lane_added"]
