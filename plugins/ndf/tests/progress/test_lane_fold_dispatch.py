"""計画の事象の振り分け（`fold._fold_plan_event`）の今の振る舞いを、公開の `fold.fold_plan` から固定する（I-003）。

事象の種類ごとに、畳み込みが計画のどの欄を変えるかを確かめる。振り分けを表へ変えても、ここは変わらない。
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest

from ndf.progress import model
from ndf.progress.lane import fold
from ndf.progress.lane import waits
from ndf.progress.lane.types import Checked, DefaultAfter, ScopeChange, Standby, StandbyMark, Wait

AT = datetime(2026, 11, 1, tzinfo=UTC)


def _draft(kind, row_key=None, payload=None, reason=None, actor="workflow"):
    return model.EventDraft(kind, actor, row_key, reason=reason, payload=payload)


def _lane_body(after=(), touches=("src/a",)):
    return {"machine_id": "m-a", "kind": "sprint", "touches": list(touches), "after": list(after)}


def _fold(*drafts):
    """計画の行の後ろに `drafts` を書いた事象の並び（番号は 1 から）を畳み込む。"""
    head = [model.EventDraft("created", "organizer", fold.PLAN_ROW, payload={"name": "p", "rules": [], "formats": {}})]
    return fold.fold_plan("m1", [model.Event(i, AT, d) for i, d in enumerate([*head, *drafts], 1)])


def _base():
    return _fold()


def test_lane_added_puts_the_spec_and_the_scope_change():
    view = _fold(_draft("lane_added", "a", _lane_body(after=["x/r1"])))
    spec = view.lanes["a"]
    assert (spec.machine_id, spec.kind, spec.touches, spec.after) == ("m-a", "sprint", ("src/a",), ("x/r1",))
    assert view.scope_log == (ScopeChange(2, "a", files=("src/a",), after=("x/r1",), batch=None),)


def test_lane_changed_changes_the_spec_and_logs_only_the_written_fields():
    view = _fold(_draft("lane_added", "a", _lane_body()), _draft("lane_changed", "a", {"touches": ["src/b"]}))
    assert view.lanes["a"].touches == ("src/b",) and view.lanes["a"].after == ()
    assert view.scope_log[-1] == ScopeChange(3, "a", files=("src/b",), after=None, batch=None)


def test_lane_changed_with_the_default_order_records_the_pair():
    body = {"after": ["x/r1"], "rule": "default_order", "ref": "x/r1", "row": "r2"}
    view = _fold(_draft("lane_added", "a", _lane_body()), _draft("lane_changed", "a", body))
    assert view.lanes["a"].default_after == (DefaultAfter("r2", "x/r1"),)


def test_lane_changed_on_the_plan_row_does_not_change_the_plan():
    before = _fold(_draft("lane_added", "a", _lane_body()))
    after = _fold(_draft("lane_added", "a", _lane_body()), _draft("lane_changed", fold.PLAN_ROW, {"max_lanes": 3}))
    assert after.lanes == before.lanes and after.scope_log == before.scope_log


def test_touches_found_from_the_design_and_the_diff_go_to_the_row():
    design = {"source": "design", "row": "r1", "files": ["src/a.py"]}
    diff = {"source": "diff", "row": "r1", "files": ["src/b.py"], "final": True}
    view = _fold(_draft("lane_added", "a", _lane_body()), _draft("touches_found", "a", design), _draft("touches_found", "a", diff))
    got = view.touches[("a", "r1")]
    assert (got.design, got.design_seq, got.changed, got.final_seq, got.seq) == (("src/a.py",), 3, {"src/b.py"}, 4, 4)
    # 設計の記録だけが scope_log に積まれ、判定の入力の番号を進める
    assert view.scope_log[-1] == ScopeChange(3, "a", row="r1", files=("src/a.py",))
    assert view.input_seqs.get("m1") == 3


def test_touches_retry_records_the_failures():
    view = _fold(_draft("touches_retry", "a", {"row": "r1", "source": "design", "failures": 2, "design_pr": 7}))
    assert view.retries == {("a", "r1", "design"): (2, 7)}


def test_touches_compared_replaces_the_comparison():
    body = {"seen": {"m2": 5}, "fresh": True, "design_overlaps": [{"x": 1}], "places": [{"p": "q"}], "owed": [{"plan_id": "m3", "b": 1}]}
    view = _fold(_draft("touches_compared", None, body))
    assert (view.seen, view.fresh_seen, view.design_overlaps, view.places) == ({"m2": 5}, {"m2": 5}, ({"x": 1},), ({"p": "q"},))
    assert view.owed == {"m3": {"plan_id": "m3", "b": 1}}


def test_plan_completed_with_unverified_keeps_it():
    view = _fold(_draft("plan_completed", None, {"unverified": [{"plan_id": "m3"}]}))
    assert view.unverified == ({"plan_id": "m3"},)


@pytest.mark.parametrize("payload", [None, {}, {"other": 1}])
def test_plan_completed_without_unverified_does_not_change_the_plan(payload):
    assert _fold(_draft("plan_completed", None, payload)) == _base()


def test_request_opened_and_the_request_events_fill_the_request():
    release = {"result": "released"}
    view = _fold(
        _draft("request_opened", "q1", {"lane": "a", "body": {"kind": "release"}}, reason="出したい"),
        _draft("request_answered", "q1", {"result": "ok"}),
        _draft("answer_delivered", "q1", {"via": "tmux"}),
        _draft("release_recorded", "q1", release),
        _draft("release_dispatched", "q1", {"step": "merge", "run": 1}),
        _draft("request_closed", "q1", {"level": "patch", "rule": "kept"}, reason="閉じた"),
    )
    r = view.requests["q1"]
    assert (r.lane, r.body, r.answer, r.delivered, r.release) == ("a", {"kind": "release"}, {"result": "ok"}, "tmux", release)
    assert (r.dispatched, r.closed, r.level, r.closed_rule) == ({"step": "merge", "run": 1}, "閉じた", "patch", "kept")


def test_merge_files_set_keeps_the_last_list_and_its_seq():
    view = _fold(
        _draft("merge_files_set", None, {"files": ["a.lock"]}), _draft("merge_files_set", None, {"files": ["b.lock"], "invalid": "x"})
    )
    assert (view.merge_files.lines, view.merge_files_invalid, view.merge_files_seq) == (("b.lock",), "x", 3)


def test_default_order_kept_records_the_reason_on_the_pair_with_the_ref():
    body = {"after": ["x/r1", "y/r1"], "rule": "default_order", "ref": "x/r1", "row": "r2"}
    body2 = {"after": ["x/r1", "y/r1"], "rule": "default_order", "ref": "y/r1", "row": "r3"}
    view = _fold(
        _draft("lane_added", "a", _lane_body()),
        _draft("lane_changed", "a", body),
        _draft("lane_changed", "a", body2),
        _draft("default_order_kept", "a", {"ref": "x/r1"}, reason="最初"),
        _draft("default_order_kept", "a", {"ref": "x/r1"}, reason="最後"),
    )
    assert view.lanes["a"].default_after == (DefaultAfter("r2", "x/r1", "最後"), DefaultAfter("r3", "y/r1"))
    assert view.checked == _base().checked


def test_default_order_checked_replaces_the_last_check():
    view = _fold(
        _draft("default_order_checked", None, {"basis": {"m1": 2}, "refused": [["a", "r1", "x/r1"]]}),
        _draft("default_order_checked", None, {"basis": {"m1": 3}, "refused": []}),
    )
    assert view.checked == Checked({"m1": 3}, ())


def test_default_order_checked_keeps_the_lanes():
    head = (_draft("lane_added", "a", _lane_body()),)
    before = _fold(*head)
    after = _fold(*head, _draft("default_order_checked", None, {"basis": {"m1": 2}, "refused": [["a", "r1", "x/r1"]]}))
    assert after.lanes == before.lanes and after.checked == Checked({"m1": 2}, (("a", "r1", "x/r1"),))


def test_lane_decided_and_the_assembly_records_are_appended():
    view = _fold(
        _draft("lane_decided", "a", {"q": "x"}),
        _draft("release_assembly_started", None, {"generation": 1}),
        _draft("release_assembly_started", None, {"generation": 2}),
        _draft("release_dispatched", None, {"step": "assemble", "generation": 2, "run": 9}),
    )
    assert view.decided == ({"lane": "a", "q": "x"},)
    assert view.assemblies == ({"generation": 1}, {"generation": 2, "dispatched": {"step": "assemble", "generation": 2, "run": 9}})


def test_an_unknown_kind_does_not_change_the_plan():
    assert _fold(_draft("no_such_kind", "a", {"x": 1})) == _base()


def test_the_fold_does_not_change_the_given_view():
    view = _fold(_draft("lane_added", "a", _lane_body()))
    copy = dataclasses.replace(view)
    fold._fold_plan_event(view, model.Event(9, AT, _draft("touches_released", "a", {"row": "r1"})))
    assert view == copy


# --- 待機を出た記録と受領の記録の畳み込み（#5151） ---------------------------------------------------------


def _standby(kind, act, covers, lane="a", row="r1", **extra):
    body = {"lane": lane, "row": row, "act": act, "covers": [{"reason": r, "key": k} for r, k in covers], **extra}
    return _draft(kind, lane, body)


def _marks(view):
    return {key: (m.kind, m.act, m.seq) for key, m in view.standby_marks.items()}


def test_standby_left_writes_one_mark_for_each_covered_key():
    view = _fold(_standby("standby_left", "K1", [("approval", "req-1"), ("phase", "4")]))
    assert _marks(view) == {("a", "approval", "req-1"): ("left", "K1", 2), ("a", "phase", "4"): ("left", "K1", 2)}
    mark = view.standby_marks[("a", "phase", "4")]
    assert mark == StandbyMark("left", "K1", "r1", 2, AT, (Wait("approval", "req-1"), Wait("phase", "4")))


def test_the_last_mark_of_a_key_wins_and_a_repeated_left_is_one_mark():
    twice = _fold(_standby("standby_left", "K1", [("approval", "x")]), _standby("standby_left", "K1", [("approval", "x")]))
    assert _marks(twice) == {("a", "approval", "x"): ("left", "K1", 3)}
    back = _fold(_standby("standby_left", "K1", [("approval", "x")]), _standby("standby_returned", "K1", [("approval", "x")]))
    assert _marks(back) == {("a", "approval", "x"): ("returned", "K1", 3)}


def test_a_returned_mark_of_one_key_leaves_the_other_covered_key_as_it_was():
    view = _fold(
        _standby("standby_left", "K1", [("approval", "A"), ("approval", "B")]),
        _standby("standby_returned", "K1", [("approval", "B")], cause="partial"),
    )
    assert _marks(view) == {("a", "approval", "A"): ("left", "K1", 2), ("a", "approval", "B"): ("returned-partial", "K1", 3)}
    assert view.standby_marks[("a", "approval", "A")].covers == (Wait("approval", "A"), Wait("approval", "B"))
    assert view.standby_marks[("a", "approval", "B")].covers == (Wait("approval", "B"),)


def test_a_spent_return_and_the_child_of_a_reservation_are_kept():
    view = _fold(
        _standby("standby_left", "K1", [("phase", "4")], child={"pid": 10, "child_pid": 11}),
        _standby("standby_returned", "K1", [("phase", "4")], cause="spent"),
    )
    assert view.standby_marks[("a", "phase", "4")].kind == "returned-spent"
    kept = _fold(_standby("standby_left", "K1", [("phase", "4")], child={"pid": 10, "child_pid": None}))
    assert kept.standby_marks[("a", "phase", "4")].child == (10, None)


def test_a_covers_entry_of_a_wrong_shape_is_skipped():
    body = {
        "lane": "a",
        "row": "r1",
        "act": "K1",
        "covers": [{"reason": "weird", "key": "1"}, {"reason": "approval"}, "x", {"reason": "phase", "key": "4"}],
    }
    view = _fold(_draft("standby_left", "a", body))
    assert set(view.standby_marks) == {("a", "phase", "4")}


def _lane_events(*drafts):
    return [model.Event(i, AT, d) for i, d in enumerate(drafts, 1)]


def _lane_draft(kind, payload=None, state=None):
    return model.EventDraft(kind, "conductor", "r1", state=state, payload=payload)


def _row_a(*drafts):
    added = _lane_draft("row_added", {"input": {"kind": "sprint", "issues": [1]}})
    started = _lane_draft("row_started", {"sprint_id": "s1", "gated": True}, state="running")
    (row,) = fold.fold_lane(_lane_events(added, started, *drafts))
    return row


def test_row_resumed_with_an_act_adds_the_act_and_the_answered_keys():
    row = _row_a(
        _lane_draft("row_resumed", {"act": "K", "answered": ["A", "B"]}), _lane_draft("row_resumed", {"act": "K2", "answered": ["C"]})
    )
    assert row.resumed_acts == (("K", ("A", "B")), ("K2", ("C",)))
    assert row.resumed_seq == 4


def test_row_resumed_without_an_act_keeps_the_acts_and_only_moves_the_mark():
    row = _row_a(_lane_draft("row_resumed"), _lane_draft("row_resumed", {}))
    assert row.resumed_acts == () and row.resumed_seq == 4


def test_row_resumed_with_answered_that_is_not_a_list_has_no_keys():
    row = _row_a(_lane_draft("row_resumed", {"act": "K", "answered": "A"}))
    assert row.resumed_acts == (("K", ()),)


# --- 待機の判定 `standby_of`（#5151） -----------------------------------------------------------------------


def _plan(*drafts, after=()):
    """レーン a（`after` を持つ）と b を持つ計画の畳み込み。"""
    return _fold(
        _draft("lane_added", "a", _lane_body(after=after)),
        _draft("lane_added", "b", {**_lane_body(), "machine_id": "m-b"}),
        *drafts,
    )


def _gate(key, source="ndf-gate:1", lane="a"):
    body = {"lane": lane, "body": {"kind": "lane_question", "lane": lane, "source": source}}
    return _draft("request_opened", key, body, reason="質問")


def _release(key, lane="a"):
    return _draft("request_opened", key, {"lane": lane, "body": {"kind": "lane-release", "lane": lane}}, reason="リリース")


def _held(*phases):
    return _lane_draft("row_held", {"phase": list(phases)})


def _lanes(row_a_drafts=(), after_done=False):
    """a の行は実行中。b の行は未着手（`after_done` なら完了）。"""
    rows_a = fold.fold_lane(
        _lane_events(
            _lane_draft("row_added", {"input": {"kind": "sprint", "issues": [1]}}),
            _lane_draft("row_started", {"sprint_id": "s1", "gated": True}, state="running"),
            *row_a_drafts,
        )
    )
    b = [_lane_draft("row_added", {"input": {"kind": "sprint", "issues": [2]}})]
    if after_done:
        b += [_lane_draft("row_started", {"sprint_id": "s2"}, state="running"), _lane_draft("row_ended", None, state="completed")]
    return {"a": rows_a, "b": fold.fold_lane(_lane_events(*b))}


def _standby_of(view, lanes):
    return waits.standby_of(view, lanes, "a")


def test_a_phase_wait_newer_than_the_last_entry_is_one_wait_keyed_by_the_held_number():
    view, lanes = _plan(after=("b",)), _lanes([_held("implement")])
    got = _standby_of(view, lanes)
    assert got.waits == (Wait("phase", "3"),) and got.released == () and got.reserved is None


def test_a_phase_wait_is_released_when_what_it_waits_for_has_ended():
    view, lanes = _plan(after=("b",)), _lanes([_held("implement")], after_done=True)
    got = _standby_of(view, lanes)
    assert got.waits == (Wait("phase", "3"),) and got.released == (Wait("phase", "3"),)


def test_a_row_entered_after_the_held_has_no_wait_and_a_row_never_held_is_not_unreadable():
    entered = _lane_draft("row_entered", {"phase": "implement"})
    assert _standby_of(_plan(), _lanes([_held("implement"), entered])) == Standby((), (), None)
    assert _standby_of(_plan(), _lanes()) == Standby((), (), None)


def test_an_approval_gate_question_stays_a_wait_after_its_answer_and_is_released():
    view = _plan(_gate("q1"))
    open_only = _standby_of(view, _lanes())
    assert open_only.waits == (Wait("approval", "q1"),) and open_only.released == ()
    answered = _standby_of(_plan(_gate("q1"), _draft("request_answered", "q1", {"result": "ok"})), _lanes())
    assert answered.waits == (Wait("approval", "q1"),) and answered.released == (Wait("approval", "q1"),)


def test_a_release_request_is_released_by_the_recorded_release_and_not_by_an_answer():
    answered = _plan(_release("r-1"), _draft("request_answered", "r-1", {"result": "ok"}))
    assert _standby_of(answered, _lanes()).released == ()
    recorded = _plan(_release("r-1"), _draft("release_recorded", "r-1", {"result": "released"}))
    got = _standby_of(recorded, _lanes())
    assert got.waits == (Wait("approval", "r-1"),) and got.released == (Wait("approval", "r-1"),)


def test_a_row_never_held_and_waiting_for_an_approval_has_only_the_approval_wait():
    got = _standby_of(_plan(_gate("q1")), _lanes())
    assert got.waits == (Wait("approval", "q1"),)


def test_a_lane_with_two_waits_releases_only_the_one_that_resolved():
    view = _plan(_gate("q1"), _draft("request_answered", "q1", {"result": "ok"}), after=("b",))
    got = _standby_of(view, _lanes([_held("implement")]))
    assert set(got.waits) == {Wait("approval", "q1"), Wait("phase", "3")} and got.released == (Wait("approval", "q1"),)


def test_a_covered_key_is_left_out_of_the_waits_until_it_is_returned():
    view = _plan(_gate("q1"), _standby("standby_left", "K1", [("approval", "q1")]))
    assert _standby_of(view, _lanes()).waits == ()
    back = _plan(
        _gate("q1"), _standby("standby_left", "K1", [("approval", "q1")]), _standby("standby_returned", "K1", [("approval", "q1")])
    )
    assert _standby_of(back, _lanes()).waits == (Wait("approval", "q1"),)


@pytest.mark.parametrize(
    "opened",
    [_gate("q1", source=None), _gate("q1", source="ndf-ask:cost"), _gate("q1", lane="b")],
    ids=["no-source", "ask", "other-lane"],
)
def test_a_question_that_is_not_an_approval_gate_of_the_lane_is_no_wait(opened):
    assert _standby_of(_plan(opened), _lanes()) == Standby((), (), None)


def test_a_closed_request_is_no_wait():
    view = _plan(_gate("q1"), _draft("request_closed", "q1", None, reason="取消"))
    assert _standby_of(view, _lanes()).waits == ()


def test_a_lane_without_a_running_sprint_row_or_with_a_loop_row_has_no_standby():
    ended = _lane_draft("row_ended", None, state="completed")
    assert _standby_of(_plan(_gate("q1")), _lanes([ended])) == Standby((), (), None)
    rows = fold.fold_lane(
        _lane_events(
            _lane_draft("row_added", {"input": {"kind": "loop", "loop": "a"}}),
            _lane_draft("row_started", {"sprint_id": "s1"}, state="running"),
        )
    )
    assert _standby_of(_plan(_gate("q1")), {"a": rows, "b": []}) == Standby((), (), None)


def test_a_phase_wait_that_cannot_be_read_makes_the_lane_not_a_standby_even_with_an_approval():
    view = _plan(_gate("q1"))
    assert _standby_of(view, _lanes([_held()])) == Standby((), (), None)
    assert _standby_of(view, _lanes([_held("no-such-phase")])) == Standby((), (), None)


def test_an_unreceived_reservation_is_returned_apart_from_the_waits():
    view = _plan(_gate("q1"), _standby("standby_left", "K1", [("approval", "q1")]))
    got = _standby_of(view, _lanes())
    assert got.waits == () and got.reserved == view.standby_marks[("a", "approval", "q1")]


def test_a_reservation_is_received_by_a_delivered_answer_or_by_a_resumed_row_of_the_same_act():
    left = _standby("standby_left", "K1", [("approval", "q1")])
    delivered = _plan(_gate("q1"), left, _draft("answer_delivered", "q1", {"via": "relay"}))
    assert _standby_of(delivered, _lanes()).reserved is None
    resumed = _lanes([_lane_draft("row_resumed", {"act": "K1", "answered": ["q1"]})])
    assert _standby_of(_plan(_gate("q1"), left), resumed).reserved is None
    other_act = _lanes([_lane_draft("row_resumed", {"act": "K0", "answered": ["q1"]})])
    assert _standby_of(_plan(_gate("q1"), left), other_act).reserved is not None
    other_key = _lanes([_lane_draft("row_resumed", {"act": "K1", "answered": ["q2"]})])
    assert _standby_of(_plan(_gate("q1"), left), other_key).reserved is not None


def test_a_phase_reservation_is_received_by_a_resumed_row_of_the_same_act():
    left = _standby("standby_left", "K1", [("phase", "3")])
    held = [_held("implement")]
    assert _standby_of(_plan(left), _lanes(held)).reserved is not None
    got = _standby_of(_plan(left), _lanes([*held, _lane_draft("row_resumed", {"act": "K1", "answered": []})]))
    assert got.reserved is None


def test_a_phase_reservation_stays_after_the_row_entered_the_phase_until_the_row_resumed():
    left = _standby("standby_left", "K1", [("phase", "3")])
    entered = [_held("implement"), _lane_draft("row_entered", {"phase": "implement"})]
    got = _standby_of(_plan(left), _lanes(entered))
    assert got.waits == () and got.reserved == _plan(left).standby_marks[("a", "phase", "3")]
    received = _lanes([*entered, _lane_draft("row_resumed", {"act": "K1", "answered": []})])
    assert _standby_of(_plan(left), received).reserved is None


def test_a_reservation_of_another_row_is_not_returned():
    left = _standby("standby_left", "K1", [("approval", "q1")], row="r0")
    assert _standby_of(_plan(_gate("q1"), left), _lanes()).reserved is None


def _plan_draft(kind, payload):
    return _draft(kind, "a", payload)


@pytest.mark.parametrize(
    "payload",
    [
        {"lane": "a", "row": "r1", "act": "K1", "covers": []},
        {"lane": "a", "row": "r1", "act": "K1", "covers": [{"reason": "weird", "key": "1"}]},
        {"lane": "a", "row": "r1", "covers": [{"reason": "phase", "key": "1"}]},
        {"lane": "a", "row": "r1", "act": "K1", "covers": [{"reason": "phase", "key": "1"}], "child": {"pid": "x", "child_pid": None}},
    ],
)
def test_a_standby_left_of_a_wrong_shape_is_refused_before_it_is_written(payload):
    with pytest.raises(model.Refused, match="コントラクトの形と違う"):
        model.check_event("plan", {}, "running", _plan_draft("standby_left", payload))


def test_a_standby_returned_needs_a_cause_of_partial_or_spent():
    body = {"lane": "a", "row": "r1", "act": "K1", "covers": [{"reason": "approval", "key": "q1"}]}
    model.check_event("plan", {}, "running", _plan_draft("standby_left", {**body, "child": {"pid": 1, "child_pid": None}}))
    model.check_event("plan", {}, "running", _plan_draft("standby_returned", {**body, "cause": "spent"}))
    for bad in ({**body}, {**body, "cause": "other"}):
        with pytest.raises(model.Refused, match="コントラクトの形と違う"):
            model.check_event("plan", {}, "running", _plan_draft("standby_returned", bad))


def test_the_left_index_keeps_only_keys_whose_last_mark_is_left_under_the_lane_and_row():
    view = _fold(
        _standby("standby_left", "K1", [("approval", "A"), ("approval", "B")]),
        _standby("standby_returned", "K1", [("approval", "B")], cause="partial"),
        _standby("standby_left", "K2", [("phase", "4")], row="r2"),
    )
    assert {k: {w: m.act for w, m in v.items()} for k, v in view.standby_left.items()} == {
        ("a", "r1"): {("approval", "A"): "K1"},
        ("a", "r2"): {("phase", "4"): "K2"},
    }
