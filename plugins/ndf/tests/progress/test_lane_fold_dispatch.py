"""計画の事象の振り分け（`fold._fold_plan_event`）の今の振る舞いを、公開の `fold.fold_plan` から固定する（I-003）。

事象の種類ごとに、畳み込みが計画のどの欄を変えるかを確かめる。振り分けを表へ変えても、ここは変わらない。
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest

from ndf.progress import model
from ndf.progress.lane import fold
from ndf.progress.lane.types import Checked, DefaultAfter, ScopeChange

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


def test_touches_released_and_restored_change_the_released_rows():
    released = _fold(_draft("touches_released", "a", {"row": "r1"}))
    assert released.released == frozenset({("a", "r1")}) and released.release_seqs == {("a", "r1"): 2}
    restored = _fold(_draft("touches_released", "a", {"row": "r1"}), _draft("touches_restored", "a", {"row": "r1"}))
    assert restored.released == frozenset() and restored.release_seqs == {("a", "r1"): 3}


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
