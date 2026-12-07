"""触る場所の重なりの知らせに既定の順序を付ける（#4304 の決定 10）。

判断（`run_decide`）は DB を使わずに確かめる。`run_order.write_order` は `opened`（SQLite と PostgreSQL）で確かめ、足した `after` の
組の記録（#5298）の分岐は `lite`（SQLite だけ）と畳み込みの単体で確かめる。
重なりの知らせ（`touches_overlap`）を開く実装は #4295 が持つので、知らせの中身（`lanes`・`rows`・`reorderable`）を直接与える。
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest

from ndf.progress import lane, model, plan, store
from ndf.progress.lane import fold, lift, rules
from ndf.progress.lane.merge_files import build_merge_files
from ndf.progress.lane.types import Checked, DefaultAfter
from ndf.progress.plan import merge_sync, run, run_decide, run_order, touches, touches_peers
from ndf.progress.plan.run_decide import Done, Launch, Lift, Observe, Order, Policy, Release, RunState, Sleep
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


def _peer(plan_id, touched):
    """ほかの計画。レーン c は `touched` を触り、行は r1 の 1 つ。"""
    specs = {"c": lane.LaneSpec("c", f"{plan_id}-c", "sprint", (touched,))}
    view = lane.PlanView(plan_id, plan_id, "running", (), {}, None, specs, repo="o/r")
    row = lane.LaneRow("r1", {"kind": "sprint", "issues": []}, "running")
    return lane.PlanSide(view, {"c": [row]})


def _pairs(overlaps):
    return sorted((o.own.plan, o.own.lane, o.other.plan, o.other.lane) for o in overlaps)


def test_5298_after_the_list_changes_every_own_row_is_compared_with_each_peer():
    every = {lane.RowRef("p", n, "r1") for n in ("a", "b")}
    peers = touches_peers._Peers(sides=[_peer("q", "src/a"), _peer("s", "src/b")])
    found, dirty = touches._compared_pairs(_side({"p": 5}, 7), peers)
    # 一覧が変わった周は、どの相手との組でも自計画のすべての行を比べ直す
    assert dirty == every
    assert _pairs(found) == [("p", "a", "q", "c"), ("p", "b", "s", "c")]


def test_5298_without_a_list_change_peers_are_not_compared_again():
    peers = touches_peers._Peers(sides=[_peer("q", "src/a"), _peer("s", "src/b")])
    assert touches._compared_pairs(_side({"p": 8, "q": 1, "s": 1}, 7), peers) == ([], set())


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


# --- 足した after を外す手 Lift（#5298 の受け入れ条件 6・7・E6） ---------------------------------------------


def _view(lanes, *, touches=None, merge=(), checked=None, seqs=None, released=frozenset(), repo="o/r"):
    """`lanes` は名前 → (触る場所, 足した組の ref の並び, それ以外の after)。行はどれも r1 の 1 つ（実行前）。"""
    specs = {}
    for name, (files, refs, rest) in lanes.items():
        pairs = tuple(DefaultAfter("r1", r) for r in refs)
        specs[name] = lane.LaneSpec(name, f"p-{name}", "sprint", tuple(files), after=(*rest, *refs), default_after=pairs)
    return lane.PlanView(
        "p",
        "p",
        "running",
        (),
        {},
        None,
        specs,
        repo=repo,
        touches=touches or {},
        merge_files=build_merge_files(merge),
        checked=checked,
        input_seqs=seqs or {},
        released=released,
    )


def _rows(view, **states):
    return {n: [lane.LaneRow("r1", {"kind": "sprint", "issues": []}, states.get(n, "pending"))] for n in view.lanes}


def _counted(monkeypatch):
    calls = []
    real = rules.plan_errors
    monkeypatch.setattr(lift.rules, "plan_errors", lambda v, r: calls.append(v) or real(v, r))
    return calls


@pytest.mark.parametrize(
    ("b_files", "merge", "released", "why"),
    [
        (["src/b"], (), frozenset(), lift.GONE),
        ([MD], (MD,), frozenset(), lift.LISTED),
        ([MD], (), frozenset({("a", "r1")}), lift.RELEASED),
    ],
    ids=["overlap-gone", "overlap-listed", "row-released"],
)
def test_5298_6_a_pair_whose_overlap_is_gone_or_listed_is_lifted(b_files, merge, released, why):
    view = _view({"a": ([MD], (), ()), "b": (b_files, ("a/r1",), ())}, merge=merge, released=released)
    rows = _rows(view)
    assert lift.lift_candidates(view, rows) == [lift.LiftCandidate("b", "r1", "a/r1")]
    got = lift.lift_decide(view, rows)
    assert got.lifted == (lift.Lifted(lift.LiftCandidate("b", "r1", "a/r1"), (), why),) and got.kept == ()


def test_5298_6_a_pair_still_overlapping_out_of_the_list_is_not_a_candidate(monkeypatch):
    view = _view({"a": ([MD, "src/x.py"], (), ()), "b": ([MD, "src/x.py"], ("a/r1",), ())}, merge=(MD,))
    calls = _counted(monkeypatch)
    assert lift.lift_decide(view, _rows(view)) == lift.LiftDecision((), ())
    # 候補が無ければ計画の検査を呼ばない
    assert calls == []


@pytest.mark.parametrize("state", ["completed", "cancelled"])
def test_5298_a_pair_whose_ref_ended_is_not_a_candidate(state):
    view = _view({"a": (["src/a"], (), ()), "b": (["src/b"], ("a/r1",), ())})
    assert lift.lift_candidates(view, _rows(view, a=state)) == []


def test_5298_a_row_waiting_for_its_design_holds_the_pair():
    view = _view({"a": (["src/a"], (), ()), "b": (["src/b"], ("a/r1",), ())})
    held = dataclasses.replace(view.lanes["a"], touches_from_design=True)
    view = dataclasses.replace(view, lanes={**view.lanes, "a": held}, design_modes=frozenset({"standard"}))
    assert lift.lift_candidates(view, _rows(view)) == []


def test_5298_a_design_record_that_dropped_the_file_makes_the_pair_a_candidate():
    recorded = {("a", "r1"): lane.RowTouches(design_seq=3, design=("src/a/only.py",))}
    view = _view({"a": ([MD], (), ()), "b": ([MD], ("a/r1",), ())})
    assert lift.lift_candidates(view, _rows(view)) == []
    assert lift.lift_candidates(dataclasses.replace(view, touches=recorded), _rows(view))


@pytest.mark.parametrize(
    ("current", "lifted"),
    [({("a", "r1"): 11}, False), ({("a", "r1"): None}, False), ({("a", "r1"): 10}, True), ({}, True)],
    ids=["remade", "reopened", "same", "unknown"],
)
def test_5298_a_design_record_of_an_older_design_pr_holds_the_pair(current, lifted):
    # 実装に入った後で設計を開き直した行も、touches_from_design の無いレーンの行も、比べる記録の PR を今の設計 PR と突き合わせる。
    # 項目が None（開き直しで PR 番号が消えた）は保留し、項目が無いだけなら保留しない
    recorded = {("a", "r1"): lane.RowTouches(design_seq=3, design_pr=10, design=("src/a/only.py",))}
    view = _view({"a": ([MD], (), ()), "b": ([MD], ("a/r1",), ())}, touches=recorded)
    view = dataclasses.replace(view, current_design_prs=current)
    assert bool(lift.lift_candidates(view, _rows(view, a="running"))) is lifted


def test_5298_a_released_row_lifts_the_pair_without_waiting_for_the_other_design():
    # 先の行がマージ済みで比較から外れていれば、後の行が設計を開き直していても待たずに外す
    recorded = {("b", "r1"): lane.RowTouches(design_seq=3, design_pr=10, design=(MD,))}
    view = _view({"a": ([MD], (), ()), "b": ([MD], ("a/r1",), ())}, touches=recorded, released=frozenset({("a", "r1")}))
    view = dataclasses.replace(view, current_design_prs={("b", "r1"): 11})
    got = lift.lift_decide(view, _rows(view, a="running", b="running"))
    assert [x.why for x in got.lifted] == [lift.RELEASED]


def test_5298_only_rows_whose_design_record_lift_compares_read_the_current_design_pr():
    recorded = {key: lane.RowTouches(design_seq=3, design_pr=10, design=(MD,)) for key in [("a", "r1"), ("b", "r1")]}
    view = _view({"a": ([MD], (), ()), "b": ([MD], ("a/r1",), ()), "c": (["src/c"], (), ())}, touches=recorded)
    rows = _rows(view, a="running", b="running")
    assert rules.lift_rows(view, rows) == {("a", "r1"), ("b", "r1")}
    # 参照先が終わった組と、比較から外れた行を含む組は、設計 PR を見ずに決まるので読まない
    assert rules.lift_rows(view, _rows(view, a="completed", b="running")) == frozenset()
    assert rules.lift_rows(dataclasses.replace(view, released=frozenset({("a", "r1")})), rows) == frozenset()
    # 同じ入力で断った組は Lift が候補にしないので読まない。入力が変われば読む
    refused = Checked({"p": 5}, (("b", "r1", "a/r1"),))
    assert rules.lift_rows(dataclasses.replace(view, checked=refused, input_seqs={"p": 5}), rows) == frozenset()
    assert rules.lift_rows(dataclasses.replace(view, checked=refused, input_seqs={"p": 6}), rows) == {("a", "r1"), ("b", "r1")}
    # 設計の記録を使わない行は読まない
    assert rules.lift_rows(dataclasses.replace(view, touches={("b", "r1"): recorded[("b", "r1")]}), rows) == {("b", "r1")}


def _three():
    """c が b と a を、b が a を待つ 3 本。どの行も別の場所を触る設計の記録を持つ（設定の順は c・a・b）。"""
    recorded = {(n, "r1"): lane.RowTouches(design_seq=3, design=(f"src/{n}/only.py",)) for n in "abc"}
    lanes = {"c": (["src/c"], ("b/r1", "a/r1"), ()), "a": (["src/a"], (), ()), "b": (["src/b"], ("a/r1",), ())}
    return _view(lanes, touches=recorded)


def test_i002_lift_and_lift_rows_walk_every_recorded_pair_in_the_same_way():
    view = _three()
    rows = _rows(view, a="running", b="running", c="running")
    # 候補は設定の順でなく（レーン・行のキー・ref）の辞書順
    assert lift.lift_candidates(view, rows) == [
        lift.LiftCandidate("b", "r1", "a/r1"),
        lift.LiftCandidate("c", "r1", "a/r1"),
        lift.LiftCandidate("c", "r1", "b/r1"),
    ]
    assert rules.lift_rows(view, rows) == {("a", "r1"), ("b", "r1"), ("c", "r1")}


def test_i002_a_refused_pair_is_skipped_by_both_while_the_other_pairs_stay():
    refused = Checked({"p": 5}, (("c", "r1", "a/r1"), ("c", "r1", "b/r1")))
    view = dataclasses.replace(_three(), checked=refused, input_seqs={"p": 5})
    rows = _rows(view, a="running", b="running", c="running")
    assert lift.lift_candidates(view, rows) == [lift.LiftCandidate("b", "r1", "a/r1")]
    assert rules.lift_rows(view, rows) == {("a", "r1"), ("b", "r1")}


@pytest.mark.parametrize("state", ["completed", "cancelled"])
def test_i002_a_pair_whose_ref_ended_is_skipped_by_both_while_the_other_pairs_stay(state):
    view = _three()
    rows = _rows(view, a="running", b=state, c="running")
    # b/r1 を指す組だけが落ち、a/r1 を指す組は残る
    assert lift.lift_candidates(view, rows) == [lift.LiftCandidate("b", "r1", "a/r1"), lift.LiftCandidate("c", "r1", "a/r1")]
    assert rules.lift_rows(view, rows) == {("a", "r1"), ("b", "r1"), ("c", "r1")}


def test_i002_a_pair_whose_ref_names_a_whole_lane_is_left_to_the_plan():
    recorded = {(n, "r1"): lane.RowTouches(design_seq=3, design=(f"src/{n}/only.py",)) for n in "ab"}
    view = _view({"a": (["src/a"], (), ()), "b": (["src/b"], ("a",), ())}, touches=recorded)
    rows = _rows(view, a="running", b="running")
    assert lift.lift_candidates(view, rows) == []
    assert rules.lift_rows(view, rows) == frozenset()


def _recorded_pair(**kwargs):
    """b の r1 が a/r1 の後に足され、a・b の r1 がどちらも別の場所を触る設計の記録を持つ（I-002 の端の場合）。"""
    recorded = {(n, "r1"): lane.RowTouches(design_seq=3, design_pr=10, design=(f"src/{n}/only.py",)) for n in "ab"}
    return _view({"a": (["src/a"], (), ()), "b": (["src/b"], ("a/r1",), ())}, touches=recorded, **kwargs)


def _with_pair(view, row, ref):
    """b の足した組を（`row`, `ref`）の 1 つに差し替える。"""
    b = dataclasses.replace(view.lanes["b"], after=(ref,), default_after=(DefaultAfter(row, ref),))
    return dataclasses.replace(view, lanes={**view.lanes, "b": b})


def test_i002_a_pair_whose_ref_row_is_missing_reads_only_the_existing_end():
    # 参照先の行が無い組は Lift が比べられず候補にしないが、lift_rows は残る側の記録のある行を読む
    view = _with_pair(_recorded_pair(), "r1", "a/r9")
    rows = _rows(view, a="running", b="running")
    assert lift._lift_basis(view, rows, lift.LiftCandidate("b", "r1", "a/r9")) is None
    assert lift.lift_candidates(view, rows) == []
    assert rules.lift_rows(view, rows) == {("b", "r1")}


def test_i002_a_pair_whose_later_row_is_missing_reads_only_the_ref_end():
    view = _with_pair(_recorded_pair(), "r9", "a/r1")
    rows = _rows(view, a="running", b="running")
    assert lift._lift_basis(view, rows, lift.LiftCandidate("b", "r9", "a/r1")) is None
    assert lift.lift_candidates(view, rows) == []
    assert rules.lift_rows(view, rows) == {("a", "r1")}


def test_i002_a_released_key_of_a_missing_row_skips_the_pair_in_lift_rows_only():
    # 無い行のキーが比較から外れていれば、lift_rows はその組の行を読まない。Lift は行が無いので比べない
    view = _with_pair(_recorded_pair(released=frozenset({("a", "r9")})), "r1", "a/r9")
    rows = _rows(view, a="running", b="running")
    assert lift.lift_candidates(view, rows) == []
    assert rules.lift_rows(view, rows) == frozenset()


def test_i002_a_released_later_row_lifts_the_pair_and_is_not_read():
    view = _recorded_pair(released=frozenset({("b", "r1")}))
    rows = _rows(view, a="running", b="running")
    assert lift._lift_basis(view, rows, lift.LiftCandidate("b", "r1", "a/r1")) == lift.RELEASED
    assert rules.lift_rows(view, rows) == frozenset()


@pytest.mark.parametrize("current", [{("a", "r1"): 11}, {("a", "r1"): None}], ids=["remade", "reopened"])
def test_i002_rows_with_a_stale_design_record_are_still_read_while_lift_holds_the_pair(current):
    # 設計 PR が作り直された行は Lift が保留するが、今の設計 PR を読み続けるので lift_rows に残る
    view = dataclasses.replace(_recorded_pair(), current_design_prs=current)
    rows = _rows(view, a="running", b="running")
    assert lift._lift_basis(view, rows, lift.LiftCandidate("b", "r1", "a/r1")) is None
    assert rules.lift_rows(view, rows) == {("a", "r1"), ("b", "r1")}


def test_i002_a_pair_of_unrecorded_rows_is_compared_by_lift_without_being_read():
    view = _view({"a": (["src/a"], (), ()), "b": (["src/b"], ("a/r1",), ())})
    rows = _rows(view, a="running", b="running")
    assert lift._lift_basis(view, rows, lift.LiftCandidate("b", "r1", "a/r1")) == lift.GONE
    assert rules.lift_rows(view, rows) == frozenset()


def test_5298_a_lane_of_another_repository_is_lifted_only_when_the_overlap_is_gone():
    view = _view({"a": ([MD], (), ()), "b": ([MD], ("a/r1",), ())}, merge=(MD,))
    other = dataclasses.replace(view.lanes["b"], repo="o/other")
    foreign = dataclasses.replace(view, lanes={**view.lanes, "b": other})
    assert lift.lift_candidates(view, _rows(view)) and lift.lift_candidates(foreign, _rows(foreign)) == []


def _diamond(**kwargs):
    """S → X → T と S → Y → T の 2 つの経路。S と T は触る場所が重なり、T の X・Y への待ちが足した組。"""
    return _view(
        {
            "s": (["src/z"], (), ()),
            "x": (["src/x"], (), ("s/r1",)),
            "y": (["src/y"], (), ("s/r1",)),
            "t": (["src/z"], ("y/r1", "x/r1"), ()),
        },
        **kwargs,
    )


def test_5298_6_of_two_waits_that_hold_one_chain_only_the_first_in_order_is_lifted(monkeypatch):
    view = _diamond()
    calls = _counted(monkeypatch)
    got = lift.lift_decide(view, _rows(view))
    assert [(x.candidate.ref, x.after) for x in got.lifted] == [("x/r1", ("y/r1",))]
    [kept] = got.kept
    assert kept.candidate.ref == "y/r1" and "I13" in kept.reason and "y/r1" in kept.reason
    # 変更前の 1 回と候補ごとの 1 回
    assert len(calls) == 3


def test_5298_6_a_wait_whose_edge_another_ref_also_makes_can_be_lifted():
    view = _view({"a": (["src/z"], (), ()), "b": (["src/z"], ("a/r1",), ("a",))})
    # 重なりが残る組は候補にならないので、b の側の触る場所を外して候補にする
    gone = dataclasses.replace(view, released=frozenset({("a", "r1")}))
    got = lift.lift_decide(gone, _rows(gone))
    assert [x.after for x in got.lifted] == [("a",)]


def test_5298_6_a_wait_is_lifted_when_the_same_error_is_already_there_without_it():
    # s と t は前後の鎖が無く、外す前から I13 に当たっている
    view = _view({"s": (["src/z"], (), ()), "x": (["src/x"], (), ()), "t": (["src/z"], ("x/r1",), ())})
    got = lift.lift_decide(view, _rows(view))
    assert [x.candidate.ref for x in got.lifted] == ["x/r1"] and got.kept == ()


def test_5298_a_refused_pair_is_skipped_until_an_input_changes():
    seqs = {"p": 4}
    checked = Checked({"p": 4}, (("t", "r1", "y/r1"),))
    view = _view({"y": (["src/y"], (), ()), "t": (["src/t"], ("y/r1",), ())}, checked=checked, seqs=seqs)
    assert lift.lift_candidates(view, _rows(view)) == []
    moved = dataclasses.replace(view, input_seqs={"p": 4, "p-y": 2})
    assert [c.ref for c in lift.lift_candidates(moved, _rows(moved))] == ["y/r1"]


def test_5298_the_fold_records_the_last_reason_and_the_last_check():
    spec = lane.LaneSpec("b", "p-b", "sprint", ("src/b",), after=("a/r1",), default_after=(DefaultAfter("r1", "a/r1"),))
    view = lane.PlanView("p", "p", "running", (), {}, None, {"b": spec})
    kept = model.EventDraft("default_order_kept", "workflow", "b", reason="理由", payload={"ref": "a/r1"})
    view = fold._fold_order_kept(view, model.Event(5, datetime(2026, 1, 1), kept))
    assert view.lanes["b"].default_after == (DefaultAfter("r1", "a/r1", "理由"),)
    for seq in (6, 7):
        body = {"basis": {"p": seq}, "refused": [["b", "r1", "a/r1"]]}
        draft = model.EventDraft("default_order_checked", "workflow", payload=body)
        view = fold._fold_order_checked(view, model.Event(seq, datetime(2026, 1, 1), draft))
    assert view.checked == Checked({"p": 7}, (("b", "r1", "a/r1"),))


def _event(seq, kind, row_key="r1", payload=None):
    return model.Event(seq, datetime(2026, 1, 1), model.EventDraft(kind, "workflow", row_key, payload=payload))


def test_5298_only_the_events_that_change_the_judgement_move_the_input_seq():
    assert fold.input_seq([_event(1, "row_added"), _event(2, "row_started"), _event(3, "row_answered")]) == 2
    view = lane.PlanView("p", "p", "running", (), {}, None)
    view = fold._note_input(view, _event(3, "touches_released", "a"))
    assert view.input_seqs == {"p": 3}
    view = fold._note_input(view, _event(4, "touches_found", "a", {"source": "diff"}))
    view = fold._note_input(view, _event(5, "default_order_checked", None))
    assert view.input_seqs == {"p": 3}
    assert fold._note_input(view, _event(6, "touches_found", "a", {"source": "design"})).input_seqs == {"p": 6}


# --- Lift の書き込み ------------------------------------------------------------------------------


def _kinds(drafts, *kinds):
    return [d for d in drafts if d.kind in kinds]


def _lift(st, pid):
    with store.transaction(st) as conn:
        return run_order.write_lift(conn, pid)


def _record_design(st, pid, name, files):
    payload = {"row": "r1", "source": "design", "files": list(files)}
    with store.transaction(st) as conn:
        store.append_latest(conn, pid, [model.EventDraft(lane.TOUCHES_FOUND, "workflow", name, payload=payload)])


def test_5298_6_write_lift_removes_the_after_and_records_the_reason(lite):
    pid = _ordered(lite)
    # a の設計の触るファイルから、重なったファイルが消えた
    _record_design(lite, pid, "a", ["src/a/other.py"])
    _record_design(lite, pid, "b", ["src/a/x.py"])
    with store.transaction(lite) as conn:
        assert run.read_snapshot(conn, pid)["lifts"] is True
    assert _lift(lite, pid) == {"lifted": 1, "kept": 0}
    view, drafts = _read(lite, pid)
    assert view.lanes["b"].after == () and view.lanes["b"].default_after == ()
    last = _kinds(drafts, "lane_changed")[-1]
    assert (last.row_key, last.actor, last.payload) == ("b", "workflow", {"after": [], "rule": "default_order_lifted", "ref": "a/r1"})
    assert "a/r1" in last.reason and "重なりが消えた" in last.reason
    assert not _kinds(drafts, "default_order_kept", "default_order_checked")
    with store.transaction(lite) as conn:
        assert run.read_snapshot(conn, pid)["lifts"] is False


def _refusable(st):
    """外すと I13 に当たる組を持つ計画。s → x → t の x への待ちが足した組で、s と t は触る場所が重なる。"""
    doc = _doc(
        _decl("s", [[1]], touches=("src/z",)),
        _decl("x", [[2]], touches=("src/x",), after=("s",)),
        _decl("t", [[3]], touches=("src/z",), after=("x",)),
        _decl("u", [[4]], touches=("src/u",)),
    )
    pid = _create(st, doc)
    added = model.EventDraft("lane_changed", "workflow", "t", payload=_order_body("x/r1", ["x/r1"]))
    with store.transaction(st) as conn:
        store.append_latest(conn, pid, [added])
    return pid


def test_5298_6_e6_a_wait_that_cannot_be_lifted_is_kept_with_the_reason_once(lite, monkeypatch):
    pid = _refusable(lite)
    assert _lift(lite, pid) == {"lifted": 0, "kept": 1}
    view, drafts = _read(lite, pid)
    assert view.lanes["t"].after == ("x/r1",)
    [kept], [checked] = _kinds(drafts, "default_order_kept"), _kinds(drafts, "default_order_checked")
    assert kept.row_key == "t" and kept.payload == {"ref": "x/r1"} and "I13" in kept.reason
    assert checked.payload["refused"] == [["t", "r1", "x/r1"]]
    # 判定の入力が変わらない次の観測では、検査もイベントも増えない
    calls = _counted(monkeypatch)
    with store.transaction(lite) as conn:
        assert run.read_snapshot(conn, pid)["lifts"] is False
    calls.clear()
    assert _lift(lite, pid) == {"lifted": 0, "kept": 0}
    assert calls == [] and len(_read(lite, pid)[1]) == len(drafts)
    # `ndf lanes status` が、組ごとの外さなかった理由を載せる
    with store.transaction(lite) as conn:
        items = {i["lane"]: i for i in plan.status(conn, pid, datetime.now(UTC))["items"]}
    assert items["t"]["kept_after"] == [{"ref": "x/r1", "row": "r1", "reason": kept.reason}]
    assert "kept_after" not in items["x"]


@pytest.mark.parametrize("change", ["released", "row"])
def test_5298_a_change_of_an_input_judges_the_refused_wait_again(lite, change):
    pid = _refusable(lite)
    _lift(lite, pid)
    first = _kinds(_read(lite, pid)[1], "default_order_checked")[0]
    with store.transaction(lite) as conn:
        if change == "released":
            store.append_latest(conn, pid, [model.EventDraft("touches_released", "workflow", "u", payload={"row": "r1"})])
        else:
            view, _ = lane.read_view(conn, pid)
            added = model.EventDraft("row_added", "organizer", "r2", payload={"input": {"kind": "sprint", "issues": [9]}, "index": None})
            store.append_latest(conn, view.lanes["u"].machine_id, [added])
        assert run.read_snapshot(conn, pid)["lifts"] is True
    assert _lift(lite, pid) == {"lifted": 0, "kept": 1}
    drafts = _read(lite, pid)[1]
    checks = _kinds(drafts, "default_order_checked")
    # 判定し直した記録は追記し、前の記録は変えない。理由が同じなら書き直さない
    assert len(checks) == 2 and checks[0] == first and len(_kinds(drafts, "default_order_kept")) == 1


def test_5298_releasing_the_overlapping_row_lifts_a_refused_wait(lite):
    pid = _refusable(lite)
    _lift(lite, pid)
    with store.transaction(lite) as conn:
        store.append_latest(conn, pid, [model.EventDraft("touches_released", "workflow", "s", payload={"row": "r1"})])
    assert _lift(lite, pid) == {"lifted": 1, "kept": 0}
    assert _read(lite, pid)[0].lanes["t"].after == ()


def test_5298_7_write_lift_leaves_an_after_the_organizer_wrote_after_the_observation(lite):
    pid = _ordered(lite)
    _record_design(lite, pid, "a", ["src/a/other.py"])
    _record_design(lite, pid, "b", ["src/a/x.py"])
    with store.transaction(lite) as conn:
        assert run.read_snapshot(conn, pid)["lifts"] is True
    _set(lite, pid, "b", {"after": ["a/r1"]})
    assert _lift(lite, pid) == {"lifted": 0, "kept": 0}
    assert _read(lite, pid)[0].lanes["b"].after == ("a/r1",)


def test_5298_write_lift_is_not_written_once_the_plan_is_stopped(lite):
    pid = _ordered(lite)
    with store.transaction(lite) as conn:
        plan.stop_plan(conn, pid, "止める")
    assert _lift(lite, pid) is None


# --- Lift の判断（純粋） ----------------------------------------------------------------------------


def _lifting(*overlaps, lifts=True, **kwargs):
    return run_decide.with_lifts(_snap(*overlaps, **kwargs), lifts)


def test_5298_one_lift_follows_each_observation():
    act, state = _step(RunState(), Done(Observe(), _lifting("q1", wakeable=[["c", "r1"]])))
    assert act == Order("q1")
    act, state = _step(state, Done(act, {"closed": True}))
    assert act == Lift()
    act, state = _step(state, Done(act, {"lifted": 0, "kept": 1}))
    assert act == Launch("c", "r1")
    # 観測を打つと、もう一度出る
    act, _ = _step(state, Done(Observe(), _lifting()))
    assert act == Lift()


@pytest.mark.parametrize("value", [None, {"lifted": 1, "kept": 0}])
def test_5298_a_lift_that_changed_or_missed_the_plan_leads_to_reading_again(value):
    act, state = _step(RunState(), Done(Observe(), _lifting()))
    act, _ = _step(state, Done(act, value))
    assert isinstance(act, Observe)


@pytest.mark.parametrize("snap", [_lifting(lifts=False), _lifting(state="paused")])
def test_5298_no_lift_without_candidates_or_in_a_plan_that_is_not_running(snap):
    act, _ = _step(RunState(), Done(Observe(), snap))
    assert not isinstance(act, Lift)


def test_5298_a_snapshot_recorded_before_the_lifts_existed_has_none():
    snap = run_decide.snapshot("running", False, [], [])
    snap.pop("lifts")
    assert run_decide.Snapshot.of(snap).lifts is False
