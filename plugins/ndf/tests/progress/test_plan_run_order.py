"""触る場所の重なりの知らせに既定の順序を付ける（#4304 の決定 10）。

判断（`run_decide`）は DB を使わずに確かめる。`run_order.write_order` は `opened`（SQLite と PostgreSQL）で確かめ、足した `after` の
組の記録（#5298）の分岐は `lite`（SQLite だけ）と畳み込みの単体で確かめる。
重なりの知らせ（`touches_overlap`）を開く実装は #4295 が持つので、知らせの中身（`lanes`・`rows`・`reorderable`）を直接与える。
"""

from __future__ import annotations

import pytest

from ndf.progress import lane, model, plan, store
from ndf.progress.lane import fold, rules
from ndf.progress.lane.types import DefaultAfter
from ndf.progress.plan import merge_sync, run, run_decide, run_order, touches, touches_peers
from ndf.progress.plan.run_decide import Done, Launch, Observe, Order, Policy, Release, RunState, Sleep
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc

POLICY = Policy(poll=30.0, attempts=2)


def _snap(*overlaps, state="running", wakeable=(), merged=()):
    snap = run_decide.snapshot(state, False, list(wakeable), [["a", "r1", "s1"]])
    snap = run_decide.with_merged(run_decide.with_halts(run_decide.with_stalls(snap, []), []), list(merged))
    return run_decide.with_progress(snap, [], list(overlaps))


def _step(state, done):
    nxt = run_decide.decide(POLICY, state, done)
    return nxt.act, nxt.state


# --- 判断（純粋） ----------------------------------------------------------------------------------


def test_4304_an_overlap_is_ordered_after_releasing_touches_and_before_launching():
    act, state = _step(RunState(), Done(Observe(), _snap("q1", "q2", merged=[["a", "r1", "s1", False]], wakeable=[["c", "r1"]])))
    assert act == Release("a", "r1", "s1")
    act, state = _step(state, Done(act, True))
    assert act == Order("q1")
    act, state = _step(state, Done(act, {"closed": True}))
    assert act == Order("q2")
    # 1 回の観測で同じ手を 2 回出さず、順序を付け終えたら今のとおり起動へ進む
    act, state = _step(state, Done(act, {"closed": True}))
    assert act == Launch("c", "r1")


@pytest.mark.parametrize("plan_state", ["paused", "cancelled"])
def test_4304_a_plan_that_is_not_running_does_not_order_overlaps(plan_state):
    act, _ = _step(RunState(), Done(Observe(), _snap("q1", state=plan_state)))
    assert not isinstance(act, Order)


def test_4304_an_overlap_left_open_is_not_ordered_again():
    act, state = _step(RunState(), Done(Observe(), _snap("q1")))
    act, state = _step(state, Done(act, {"left": True}))
    assert act == Sleep(30.0)
    # 次の観測でも同じ知らせは開いたままだが、順序を付け直さない
    act, state = _step(state, Done(Observe(), _snap("q1")))
    assert act == Sleep(30.0)


def test_4304_an_order_the_plan_could_not_take_leads_to_reading_again():
    act, state = _step(RunState(), Done(Observe(), _snap("q1")))
    act, _ = _step(state, Done(act, None))
    assert isinstance(act, Observe)


def test_4304_a_snapshot_recorded_before_the_overlaps_existed_has_none():
    snap = run_decide.snapshot("running", False, [], [])
    snap.pop("overlaps")
    assert run_decide.Snapshot.of(snap).overlaps == []


# --- 状態機械を読む・書く ------------------------------------------------------------------------------


def _create(st, doc):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, doc, True)


def _notice(st, pid, reorderable):
    body = {
        "kind": rules.TOUCHES_OVERLAP,
        "lane": "a",
        "row": "r1",
        "with": {"plan": "p6", "lane": "b", "row": "r1"},
        "lanes": ["a", "b"],
        "rows": ["r1", "r1"],
        "design_files": ["src/a/x.py"],
        "reorderable": reorderable,
    }
    with store.transaction(st) as conn:
        return plan.open_request(conn, pid, body, "触る場所が重なった", "workflow")


def _read(st, pid):
    with store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, pid)
        return view, [e.draft for e in store.read_events(conn, pid)]


def _two(after_of_a=()):
    return _doc(_decl("a", [[1]], after=after_of_a), _decl("b", [[2]], touches=("src/b",)))


def test_4304_write_order_adds_the_after_with_the_rule_and_closes_the_notice(opened):
    pid = _create(opened, _two())
    key = _notice(opened, pid, ["a", "b"])
    with store.transaction(opened) as conn:
        assert run_order.write_order(conn, pid, key) == {"closed": True, "rule": "ordered", "lane": "b", "after": "a/r1"}
        # 耐久ステップの回復で 2 回目を打っても、閉じた知らせには書かない
        assert run_order.write_order(conn, pid, key) is None
    view, drafts = _read(opened, pid)
    assert view.lanes["b"].after == ("a/r1",)
    assert view.requests[key].closed is not None
    changed = [d for d in drafts if d.kind == "lane_changed"]
    added = {"after": ["a/r1"], "rule": "default_order", "ref": "a/r1", "row": "r1"}
    assert [(d.row_key, d.actor, d.payload) for d in changed] == [("b", "workflow", added)]
    # 足した組は記録の畳み込みから読める（再起動の後も同じ。#5298）
    assert view.lanes["b"].default_after == (DefaultAfter("r1", "a/r1"),) and view.lanes["a"].default_after == ()


def test_4304_write_order_closes_a_notice_without_a_reorderable_lane_with_the_reason(opened):
    pid = _create(opened, _two())
    key = _notice(opened, pid, [])
    with store.transaction(opened) as conn:
        assert run_order.write_order(conn, pid, key) == {"closed": True, "rule": "base_sync"}
    view, drafts = _read(opened, pid)
    assert view.requests[key].closed is not None and view.lanes["b"].after == ()
    assert not [d for d in drafts if d.kind == "lane_changed"]
    assert "ベースブランチ" in next(d.reason for d in drafts if d.kind == "request_closed")


def test_4304_write_order_leaves_a_notice_whose_after_would_make_a_cycle(opened):
    pid = _create(opened, _two(after_of_a=("b",)))
    key = _notice(opened, pid, ["a", "b"])
    with store.transaction(opened) as conn:
        assert run_order.write_order(conn, pid, key) == {"left": True}
    view, _ = _read(opened, pid)
    assert view.requests[key].closed is None and view.lanes["b"].after == ()


def test_4304_write_order_is_not_written_once_the_plan_is_stopped(opened):
    pid = _create(opened, _two())
    key = _notice(opened, pid, ["a", "b"])
    with store.transaction(opened) as conn:
        plan.stop_plan(conn, pid, "止める")
    with store.transaction(opened) as conn:
        assert run_order.write_order(conn, pid, key) is None


def test_4304_the_snapshot_carries_the_open_overlap_notices(opened):
    pid = _create(opened, _two())
    key = _notice(opened, pid, [])
    with store.transaction(opened) as conn:
        assert run.read_snapshot(conn, pid)["overlaps"] == [key]


# --- 一覧のファイルだけの重なり（#5298 の受け入れ条件 4・5・8） ------------------------------------------------

MD = "docs/a/x.md"


def _pair(path):
    return {"label": path, "a": {"value": path, "literal": True}, "b": {"value": path, "literal": True}, "same_repo": True}


def _listed_notice(st, pid, design):
    body = {
        "kind": rules.TOUCHES_OVERLAP,
        "lane": "a",
        "row": "r1",
        "with": {"plan": "p6", "lane": "b", "row": "r1"},
        "lanes": ["a", "b"],
        "rows": ["r1", "r1"],
        "design_files": list(design),
        "design_pairs": [_pair(p) for p in design],
        "reorderable": ["a", "b"],
    }
    with store.transaction(st) as conn:
        return plan.open_request(conn, pid, body, "触る場所が重なった", "workflow")


def _set_list(st, pid, files):
    with store.transaction(st) as conn:
        lane.lock_plan(conn, pid)
        store.append_latest(conn, pid, [model.EventDraft(lane.MERGE_FILES_SET, "organizer", payload={"files": list(files)})])


def test_5298_4_write_order_closes_an_overlap_of_listed_files_without_after(opened):
    pid = _create(opened, _two())
    _set_list(opened, pid, [MD])
    key = _listed_notice(opened, pid, [MD])
    with store.transaction(opened) as conn:
        assert run_order.write_order(conn, pid, key) == {"closed": True, "rule": "listed"}
    view, drafts = _read(opened, pid)
    assert view.lanes["b"].after == () and not [d for d in drafts if d.kind == "lane_changed"]
    [closed] = [d for d in drafts if d.kind == "request_closed"]
    assert "後にマージする側がベースブランチをマージして直す" in closed.reason
    # 閉じた結果の語は閉じるイベントにあり、畳み込みが記録から読む（再起動の後も同じ）
    assert closed.payload == {"rule": "listed"} and view.requests[key].closed_rule == "listed"


@pytest.mark.parametrize("files", [[MD], []])
def test_5298_5_8_write_order_still_adds_the_after_when_a_file_is_out_of_the_list(opened, files):
    pid = _create(opened, _two())
    _set_list(opened, pid, files)
    key = _listed_notice(opened, pid, [MD, "src/a/x.py"] if files else [MD])
    with store.transaction(opened) as conn:
        assert run_order.write_order(conn, pid, key) == {"closed": True, "rule": "ordered", "lane": "b", "after": "a/r1"}
    view, _ = _read(opened, pid)
    assert view.lanes["b"].after == ("a/r1",) and view.requests[key].closed_rule == "ordered"


def test_5298_a_request_closed_by_the_organizer_has_no_rule(opened):
    pid = _create(opened, _two())
    key = _notice(opened, pid, [])
    with store.transaction(opened) as conn:
        plan.close_request(conn, pid, key, "並行してよい")
    view, drafts = _read(opened, pid)
    assert view.requests[key].closed_rule is None
    assert next(d for d in drafts if d.kind == "request_closed").payload is None


# --- 足した after の組の記録（#5298 の受け入れ条件 7・不変条件 I38） -------------------------------------------


@pytest.fixture
def lite(root):
    """SQLite だけのステートマシンの DB。組の記録はイベントの中身と畳み込みの分岐で、両 DB に共通する書き込みと読み直しは
    `test_4304_write_order_adds_the_after_with_the_rule_and_closes_the_notice` が確かめる（PostgreSQL の DB を作らない）。"""
    with store.open_store(store.default_url(root), root) as st:
        yield st


def _ordered(st):
    """既定の順序が、レーン b に `a/r1` の待ちを足した計画。"""
    pid = _create(st, _two())
    key = _notice(st, pid, ["a", "b"])
    with store.transaction(st) as conn:
        run_order.write_order(conn, pid, key)
    return pid


def _set(st, pid, name, changes):
    with store.transaction(st) as conn:
        plan.change_lane(conn, pid, name, changes, "オーガナイザーが決めた")
    return _read(st, pid)[0].lanes[name]


@pytest.mark.parametrize(
    "changes",
    [{"after": ["a/r1"]}, {"after": []}, {"after": ["a/r1"], "touches": ["src/b/y"]}],
    ids=["same-after", "empty-after", "after-and-touches"],
)
def test_5298_7_a_set_that_writes_the_after_drops_the_recorded_pairs(lite, changes):
    pid = _ordered(lite)
    spec = _set(lite, pid, "b", changes)
    # オーガナイザーが書いた after は、自動で外す対象の組に残らない
    assert spec.after == tuple(changes["after"]) and spec.default_after == ()


def test_5298_7_a_set_of_touches_only_keeps_the_recorded_pairs(lite):
    pid = _ordered(lite)
    spec = _set(lite, pid, "b", {"touches": ["src/b/y"]})
    assert spec.after == ("a/r1",) and spec.default_after == (DefaultAfter("r1", "a/r1"),)


def test_5298_7_an_after_the_organizer_wrote_first_is_not_recorded_as_a_default_order(lite):
    pid = _create(lite, _two())
    key = _notice(lite, pid, ["a", "b"])
    # 知らせが開いてから順序を付けるまでの間に、オーガナイザーが同じ待ちを書いた
    _set(lite, pid, "b", {"after": ["a/r1"]})
    with store.transaction(lite) as conn:
        assert run_order.write_order(conn, pid, key) == {"closed": True, "rule": "ordered", "lane": "b", "after": "a/r1"}
    view, drafts = _read(lite, pid)
    assert view.requests[key].closed is not None and view.requests[key].closed_rule == "ordered"
    assert view.lanes["b"].after == ("a/r1",) and view.lanes["b"].default_after == ()
    assert [d.actor for d in drafts if d.kind == "lane_changed"] == ["organizer"]


@pytest.mark.parametrize("lanes", [["a", "b"], ["b", "a"]])
def test_5298_the_recorded_pair_has_the_row_of_the_lane_put_later(lite, lanes):
    pid = _create(lite, _doc(_decl("a", [[1]]), _decl("b", [[2], [3]], touches=("src/b",))))
    rows = {"a": "r1", "b": "r2"}
    body = {
        "kind": rules.TOUCHES_OVERLAP,
        "lanes": lanes,
        "rows": [rows[n] for n in lanes],
        "design_files": ["src/a/x.py"],
        "reorderable": ["b"],
    }
    with store.transaction(lite) as conn:
        key = plan.open_request(conn, pid, body, "触る場所が重なった", "workflow")
    with store.transaction(lite) as conn:
        run_order.write_order(conn, pid, key)
    view, _ = _read(lite, pid)
    assert view.lanes["b"].default_after == (DefaultAfter("r2", "a/r1"),)


def _changed(spec, *bodies):
    for body in bodies:
        spec = fold._changed_spec(spec, body)
    return spec


def _order_body(ref, after, row="r1"):
    return {"after": list(after), "rule": "default_order", "ref": ref, "row": row}


def test_5298_i38_the_fold_keeps_only_the_pairs_that_are_still_in_the_after():
    spec = lane.LaneSpec("c", "p-c", "sprint", ("src/c",))
    both = _changed(spec, _order_body("a/r1", ["a/r1"]), _order_body("b/r1", ["a/r1", "b/r1"], row="r2"))
    assert both.default_after == (DefaultAfter("r1", "a/r1"), DefaultAfter("r2", "b/r1"))
    # 外した変更は、その組だけを消す
    lifted = _changed(both, {"after": ["b/r1"], "rule": "default_order_lifted", "ref": "a/r1"})
    assert lifted.after == ("b/r1",) and lifted.default_after == (DefaultAfter("r2", "b/r1"),)
    # after から外れた組は、どの変更の後でも持たない
    assert _changed(both, _order_body("d/r1", ["b/r1", "d/r1"])).default_after == (DefaultAfter("r2", "b/r1"), DefaultAfter("r1", "d/r1"))


def test_5298_7_moving_a_row_keeps_the_pairs_the_move_does_not_touch():
    spec = lane.LaneSpec("b", "p-b", "sprint", ("src/b",))
    ordered = _changed(spec, _order_body("x/r1", ["x/r1"]), _order_body("a/r1", ["x/r1", "a/r1"], row="r2"))
    # `lane add --replace` が x/r1 を y/r1 へ付け替えても、付け替えに関係しない a/r1 の組は残る
    moved = _changed(ordered, {"after": ["y/r1", "a/r1"], "moved_from": "x/r1"})
    assert moved.after == ("y/r1", "a/r1") and moved.default_after == (DefaultAfter("r2", "a/r1"),)


def test_5298_i38_a_default_order_recorded_without_ref_and_row_is_not_tracked():
    spec = lane.LaneSpec("c", "p-c", "sprint", ("src/c",))
    got = _changed(spec, {"after": ["a/r1"], "rule": "default_order"})
    assert got.after == ("a/r1",) and got.default_after == ()


# --- 一覧が変わったときの見直し（観測） ---------------------------------------------------------------------


def _side(seen, merge_seq):
    specs = {n: lane.LaneSpec(n, f"p-{n}", "sprint", (f"src/{n}",)) for n in ("a", "b")}
    view = lane.PlanView("p", "p", "running", (), {}, None, specs, repo="o/r", seen=seen, merge_files_seq=merge_seq)
    row = lane.LaneRow("r1", {"kind": "sprint", "issues": []}, "running")
    return lane.PlanSide(view, {n: [row] for n in specs})


def test_5298_every_row_is_compared_again_once_after_the_list_changes():
    every = {lane.RowRef("p", n, "r1") for n in ("a", "b")}
    assert touches._compared_pairs(_side({"p": 5}, 7), touches_peers._Peers())[1] == every
    # 一覧が変わっていなければ、次の観測では比べ直さない
    assert touches._compared_pairs(_side({"p": 8}, 7), touches_peers._Peers())[1] == set()


def test_5298_one_round_reads_the_setting_once_for_both_comparisons(monkeypatch, tmp_path):
    reads, seen = [], []
    got = merge_sync.MergeFilesRead((MD,), None, None, None)
    monkeypatch.setattr(touches.merge_sync, "read_merge_files", lambda cwd: reads.append(cwd) or got)
    monkeypatch.setattr(touches, "record_designs", lambda ctx: None)
    monkeypatch.setattr(touches, "_read_own", lambda ctx: None)

    def record_diffs(ctx):
        ctx.found += 1

    def compare(ctx, others=None):
        seen.append(ctx.merge_source)
        return touches_peers._Peers()

    monkeypatch.setattr(touches, "record_diffs", record_diffs)
    monkeypatch.setattr(touches, "compare_overlaps", compare)
    ctx = touches.Cycle({"plan_id": "p", "cwd": str(tmp_path)}, touches.Memory(), deadline=0.0)
    touches._one_round(ctx)
    # 差分で新しいファイルを見つけて 2 回比べ直す周でも、設定ファイルを読むのは 1 回で、同じ入れ物を使う
    assert reads == [tmp_path] and len(seen) == 2 and seen[0] is seen[1] and seen[0].read is got
