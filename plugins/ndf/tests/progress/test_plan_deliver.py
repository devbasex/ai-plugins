"""返送の部品（#4304 の詳細設計の「返送」）: 対象の選び方・回答の 1 行・ラッパーへの受け渡し・渡した記録と閉じ方。"""

from __future__ import annotations

import json
import subprocess

import pytest

from ndf.contracts import result
from ndf.progress import lane, model, plan, store
from ndf.progress.lane import launch
from ndf.progress.plan import deliver
from plan_decls import REPO, doc
from plan_decls import decl as _decl
from plan_rows import answer_without_row, start_row_sprint

_WRAPPER = launch.wrapper_name(REPO, "p", "a")


def _planned(st):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, doc(_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",))), True)


def _running(conn, pid, name="a"):
    """レーン `name` の最初の行を実行中にして、スプリントの ID を返す。"""
    _view, rows = lane.read_view(conn, pid)
    return start_row_sprint(conn, pid, name, rows[name][0].key)


def _question(conn, pid, name="a", **body):
    return plan.open_request(conn, pid, {"lane": name, "kind": plan.QUESTION_KIND, **body}, "質問", "workflow")


def _answer(conn, pid, key, result="A 案", reason="推奨", by="human"):
    plan.answer_request(conn, pid, key, plan.RequestAnswer(result, reason, by))


def _pending(conn, pid):
    view, rows = lane.read_view(conn, pid)
    return deliver.pending(view, rows)


def _row(conn, pid, name="a"):
    _, rows = lane.read_view(conn, pid)
    return rows[name][0]


# --- pending --------------------------------------------------------------------------------------------


def test_pending_returns_the_open_answered_requests_in_the_order_of_the_plan(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        _running(conn, pid, "a")
        _running(conn, pid, "b")
        on_b = _question(conn, pid, "b", tool_use_id="t-b")
        on_a = _question(conn, pid, "a", tool_use_id="t-a")
        _question(conn, pid, "a", tool_use_id="t-unanswered")
        _answer(conn, pid, on_b)
        _answer(conn, pid, on_a)
        got = _pending(conn, pid)
        row_a = _row(conn, pid, "a").key
    assert [d.request for d in got] == [on_a, on_b]
    assert got[0] == deliver.Delivery(on_a, "a", row_a, delivered=False, resumed=False, failed_open=False)


def test_pending_leaves_out_closed_requests(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        _running(conn, pid)
        key = _question(conn, pid)
        _answer(conn, pid, key)
        plan.close_request(conn, pid, key, "閉じた")
        assert _pending(conn, pid) == []


def test_pending_keeps_an_answer_whose_row_is_unknown_with_an_empty_row(opened):
    # レーンに実行中の作業が無い回答は、レーンの作業を特定できない。row を空にして載せる
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        key = _question(conn, pid)
        answer_without_row(conn, pid, key, "returned", "戻す", "organizer")
        (got,) = _pending(conn, pid)
    assert got.row == "" and not got.resumed


def test_pending_reads_delivered_resumed_and_an_open_delivery_failure(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        sid = _running(conn, pid)
        key = _question(conn, pid)
        _answer(conn, pid, key)
        assert deliver.record_delivered(conn, pid, key, deliver.VIA_SCREEN) is True
        lane.record_resumed(conn, sid, "conductor")
        body = {"lane": "a", "kind": deliver.DELIVERY_FAILED, deliver.DELIVERY_FIELD: key, "detail": "渡せない"}
        plan.open_request(conn, pid, body, "返送できない", model.WORKFLOW_ACTOR)
        (got,) = _pending(conn, pid)
    assert (got.delivered, got.resumed, got.failed_open) == (True, True, True)


# --- answer_line ----------------------------------------------------------------------------------------


def _answered(conn, pid, result="A 案", reason="推奨", by="human"):
    sid = _running(conn, pid)
    key = _question(conn, pid)
    _answer(conn, pid, key, result, reason, by)
    view, rows = lane.read_view(conn, pid)
    return view.requests[key], rows["a"][0], sid


def test_answer_line_of_a_sprint_names_the_answer_then_row_resumed_then_progress_next(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        request, row, sid = _answered(conn, pid)
    line = deliver.answer_line("p", request, row, None)
    assert "\n" not in line and not line.startswith("-")
    answer_at = line.index("A 案")
    resumed_at = line.index(f"ndf lanes row resumed {sid}")
    next_at = line.index(f"ndf progress next {sid}")
    assert request.key in line and answer_at < resumed_at < next_at


def test_answer_line_of_a_loop_continues_with_loop_get_and_folds_a_reason_of_many_lines(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        request, row, sid = _answered(conn, pid, "returned", "1 行目\n2 行目", "organizer")
    line = deliver.answer_line("p", request, row, "a")
    assert "\n" not in line and "1 行目 2 行目" in line
    assert "ndf loop get a" in line and "ndf progress next" not in line
    assert f"ndf lanes row resumed {sid}" in line


def test_answer_line_without_a_row_carries_only_the_answer(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        key = _question(conn, pid)
        answer_without_row(conn, pid, key, "A 案", "推奨", "human")
        view, _ = lane.read_plan(conn, pid)
    line = deliver.answer_line("p", view.requests[key], None, None)
    assert key in line and "A 案" in line and "ndf lanes row resumed" not in line


def test_answer_line_of_a_release_result_names_the_version_and_the_release_record():
    request = lane.Request(
        "q1",
        "a",
        {"kind": plan.RELEASE_KIND},
        "承認",
        release={"result": "released", "version": "1.2.3", "release": "https://example.invalid/pull/9", "batch": ["q1"]},
    )
    row = lane.LaneRow("r1", {"kind": "sprint", "issues": [1]}, lane.RUNNING, sprint_id="s1")
    line = deliver.answer_line("p", request, row, None)
    assert "1.2.3" in line and "https://example.invalid/pull/9" in line
    assert line.index("1.2.3") < line.index("ndf lanes row resumed s1")


# --- to_wrapper -----------------------------------------------------------------------------------------


class _Runner:
    def __init__(self, stdout="", raises=None):
        self.stdout, self.raises, self.calls = stdout, raises, []

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        if self.raises is not None:
            raise self.raises
        return subprocess.CompletedProcess(argv, 0, self.stdout, "")


def _result(status, kind=None):
    out = {"status": status, "summary": f"{status} の結果"}
    if kind is not None:
        out["cause"] = {"kind": kind}
    return json.dumps(out)


def test_to_wrapper_passes_the_line_to_the_wrapper_of_the_lane_and_reads_ok():
    run = _Runner(stdout="前の行\n" + _result("ok"))
    got = deliver.to_wrapper(_WRAPPER, "t-1", "回答の 1 行", run)
    assert got["ok"] is True
    ((argv, kw),) = run.calls
    assert argv[1:] == ["relay", "answer", launch.wrapper_name(REPO, "p", "a"), "--tool-use-id", "t-1", "--line", "回答の 1 行"]
    assert kw["timeout"] > deliver.answer_seconds()


@pytest.mark.parametrize("kind", ["no_question", "not_entered"])
def test_to_wrapper_returns_a_stopped_answer_as_not_ok_with_its_cause(kind):
    got = deliver.to_wrapper(_WRAPPER, "t-1", "l", _Runner(stdout=_result("stopped", kind)))
    assert got["ok"] is False and kind in got["detail"]


@pytest.mark.parametrize(
    "run",
    [
        _Runner(raises=subprocess.TimeoutExpired(["ndf"], 1)),
        _Runner(raises=OSError("打てない")),
        _Runner(stdout="JSON でない行"),
    ],
)
def test_to_wrapper_returns_a_timeout_or_an_unreadable_result_as_not_ok(run):
    got = deliver.to_wrapper(_WRAPPER, "t-1", "l", run)
    assert got["ok"] is False and got["detail"]


# --- record_delivered・close_delivered -------------------------------------------------------------------


def _events(conn, pid, kind):
    return [e.draft for e in store.read_events(conn, pid) if e.draft.kind == kind]


def test_record_delivered_writes_once_per_way(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        _running(conn, pid)
        key = _question(conn, pid)
        _answer(conn, pid, key)
        first = deliver.record_delivered(conn, pid, key, deliver.VIA_SCREEN)
        again = deliver.record_delivered(conn, pid, key, deliver.VIA_SCREEN)
        launched = deliver.record_delivered(conn, pid, key, deliver.VIA_LAUNCH)
        written = _events(conn, pid, "answer_delivered")
        view, _ = lane.read_plan(conn, pid)
    assert (first, again, launched) == (True, False, True)
    assert [d.payload["via"] for d in written] == ["screen", "launch"]
    assert view.requests[key].delivered == "launch"


def test_close_delivered_closes_only_after_the_lane_resumed(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        sid = _running(conn, pid)
        key = _question(conn, pid)
        _answer(conn, pid, key)
        deliver.record_delivered(conn, pid, key, deliver.VIA_SCREEN)
        before = deliver.close_delivered(conn, pid, key)
        lane.record_resumed(conn, sid, "conductor")
        after = deliver.close_delivered(conn, pid, key)
        (closed,) = _events(conn, pid, "request_closed")
        again = deliver.close_delivered(conn, pid, key)
    assert (before, after, again) == (False, True, None)
    assert closed.actor == model.WORKFLOW_ACTOR


def test_close_delivered_of_an_answer_without_a_row_closes_on_the_delivered_record(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        key = _question(conn, pid)
        answer_without_row(conn, pid, key, "returned", "戻す", "organizer")
        before = deliver.close_delivered(conn, pid, key)
        deliver.record_delivered(conn, pid, key, deliver.VIA_SCREEN)
        after = deliver.close_delivered(conn, pid, key)
    assert (before, after) == (False, True)


def test_record_and_close_on_a_closed_request_write_nothing(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        key = _question(conn, pid)
        plan.close_request(conn, pid, key, "閉じた")
        assert deliver.record_delivered(conn, pid, key, deliver.VIA_SCREEN) is None
        assert deliver.close_delivered(conn, pid, key) is None
        assert _events(conn, pid, "answer_delivered") == []


def test_answer_line_with_takeover_puts_the_loop_takeover_before_row_resumed():
    # 再開の指示を受けた開発ループの行の起動し直しは、消えた会話のキーを row resumed より前に引き継ぐ（#4575 の決定 8）
    request = lane.Request("q1", "a", {}, "質問", answer={"result": "A 案", "reason": "推奨", "row": "r1"})
    row = lane.LaneRow("r1", {"kind": "loop"}, lane.RUNNING, sprint_id="s1", recovery_seq=5)
    line = deliver.answer_line("p", request, row, "a", takeover=True)
    assert "\n" not in line
    takeover_at = line.index("ndf loop start a --row s1 --takeover --session <session>")
    assert takeover_at < line.index("ndf lanes row resumed s1") < line.index("ndf loop get a")
    assert "ndf loop start" not in deliver.answer_line("p", request, row, "a")


# --- 前処理（錠・動いている計画の開いたリクエスト）の振る舞い（I-004）-----------------------------------------


def test_record_and_close_on_an_unknown_request_write_nothing(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        assert deliver.record_delivered(conn, pid, "no-such-request", deliver.VIA_SCREEN) is None
        assert deliver.close_delivered(conn, pid, "no-such-request") is None
        assert _events(conn, pid, "answer_delivered") == []
        assert _events(conn, pid, "request_closed") == []


def test_record_and_close_take_the_plan_lock_before_reading(opened, monkeypatch):
    pid = _planned(opened)
    calls = []
    monkeypatch.setattr(lane, "lock_plan", lambda conn, plan_id: calls.append(plan_id))
    with store.transaction(opened) as conn:
        deliver.record_delivered(conn, pid, "no-such-request", deliver.VIA_SCREEN)
        deliver.close_delivered(conn, pid, "no-such-request")
    assert calls == [pid, pid]


def test_record_and_close_work_on_a_paused_plan(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        key = _question(conn, pid)
        answer_without_row(conn, pid, key, "returned", "戻す", "organizer")
        plan.pause_plan(conn, pid, "区切り")
        recorded = deliver.record_delivered(conn, pid, key, deliver.VIA_SCREEN)
        closed = deliver.close_delivered(conn, pid, key)
    assert (recorded, closed) == (True, True)


def test_record_and_close_on_a_stopped_plan_write_nothing(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        key = _question(conn, pid)
        answer_without_row(conn, pid, key, "returned", "戻す", "organizer")
        plan.stop_plan(conn, pid, "止める")
        view, _ = lane.read_plan(conn, pid)
        assert view.state not in (lane.RUNNING, lane.PAUSED)
        before = len(_events(conn, pid, "answer_delivered"))
        assert deliver.record_delivered(conn, pid, key, deliver.VIA_SCREEN) is None
        assert deliver.close_delivered(conn, pid, key) is None
        assert len(_events(conn, pid, "answer_delivered")) == before


@pytest.mark.parametrize(
    ("row", "delivered", "resumed", "expected"),
    [("r1", False, True, True), ("r1", True, False, False), ("", True, False, True), ("", False, True, False)],
    ids=["row-resumed", "row-only-delivered", "no-row-delivered", "no-row-not-delivered"],
)
def test_5550_received_reads_resumed_for_a_row_and_delivered_without_one(row, delivered, resumed, expected):
    """受け取りの記録は、作業があれば `resumed`、無ければ渡した記録 `delivered` で見る（`close_delivered` と `run.deliver` が共用）。"""
    assert deliver.acknowledged(deliver.Delivery("request-1", "a", row, delivered, resumed, False)) is expected


# --- 再開の受領（#5151 の決定 4）: row resumed の --act・--answered と、受領でだけ閉じる ---------------------------


def test_row_resumed_takes_one_act_and_repeated_answered_and_records_them(opened):
    from ndf.progress.plan import cli

    args = cli.parser().parse_args(["row", "resumed", "s1", "--act", "K", "--answered", "A", "--answered", "B"])
    assert (args.act, args.answered) == ("K", ["A", "B"])
    plain = cli.parser().parse_args(["row", "resumed", "s1"])
    assert (plain.act, plain.answered) == (None, [])
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        sid = _running(conn, pid)
        lane.record_resumed(conn, sid, "conductor")
        lane.record_resumed(conn, sid, "conductor", "K", ["A", "B"])
        first, second = _lane_events(conn, pid, "row_resumed")
        row = _row(conn, pid)
    assert first.payload in (None, {}) and second.payload == {"act": "K", "answered": ["A", "B"]}
    assert row.resumed_acts == (("K", ("A", "B")),)


def test_row_resumed_refuses_values_lined_up_after_one_answered():
    from ndf.progress.plan import cli

    with pytest.raises(SystemExit):
        cli.parser().parse_args(["row", "resumed", "s1", "--act", "K", "--answered", "A", "B"])


def test_resume_commands_pass_act_and_one_answered_for_each_request():
    mark, _ = launch.resume_commands("s1", act="K", answered=("A", "B"))
    assert mark["argv"][1:] == ["lanes", "row", "resumed", "s1", "--act", "K", "--answered", "A", "--answered", "B"]
    plain, _ = launch.resume_commands("s1")
    assert plain["argv"][1:] == ["lanes", "row", "resumed", "s1"]


def _lane_events(conn, pid, kind):
    view, _ = lane.read_view(conn, pid)
    machine = view.lanes["a"].machine_id
    return [e.draft for e in store.read_events(conn, machine) if e.draft.kind == kind]


def _two_answered(conn, pid):
    sid = _running(conn, pid)
    first, second = _question(conn, pid), _question(conn, pid)
    _answer(conn, pid, first, "A 案", "一つ目")
    _answer(conn, pid, second, "B 案", "二つ目")
    return sid, first, second


def _reserve(conn, pid, act, keys, kind="standby_left", **extra):
    row = _row(conn, pid)
    body = {"lane": "a", "row": row.key, "act": act, "covers": [{"reason": "approval", "key": k} for k in keys], **extra}
    plan._append(conn, pid, [model.EventDraft(kind, model.WORKFLOW_ACTOR, "a", payload=body)])


def test_leave_line_lists_every_answer_then_resumes_once_with_act_and_each_answered(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        sid, first, second = _two_answered(conn, pid)
        view, rows = lane.read_view(conn, pid)
    requests = [view.requests[first], view.requests[second]]
    line = deliver.leave_line("p", requests, rows["a"][0], None, "K", False)
    assert "\n" not in line
    resumed = f"ndf lanes row resumed {sid} --act K --answered {first} --answered {second}"
    assert line.index("A 案") < line.index("B 案") < line.index(resumed) < line.index(f"ndf progress next {sid}")
    assert line.count("ndf lanes row resumed") == 1 and line.count("ndf progress next") == 1


def test_leave_line_of_one_answer_is_the_answer_line_with_the_act(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        request, row, sid = _answered(conn, pid)
    line = deliver.leave_line("p", [request], row, None, "K", False)
    assert line == deliver.answer_line("p", request, row, None, act="K")
    assert f"ndf lanes row resumed {sid} --act K --answered {request.key}" in line


def test_close_delivered_closes_only_the_requests_named_by_the_resumed_of_the_reservation(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        sid, first, second = _two_answered(conn, pid)
        _reserve(conn, pid, "K", [first, second])
        lane.record_resumed(conn, sid, "conductor", "OLD", [first, second])
        earlier = (deliver.close_delivered(conn, pid, first), deliver.close_delivered(conn, pid, second))
        lane.record_resumed(conn, sid, "conductor", "K", [first])
        later = (deliver.close_delivered(conn, pid, first), deliver.close_delivered(conn, pid, second))
        view, _ = lane.read_plan(conn, pid)
    assert earlier == (False, False)
    assert later == (True, False)
    assert view.requests[first].closed is not None and view.requests[second].closed is None


def test_close_delivered_records_the_receipt_of_a_reserved_request_before_closing_it(opened):
    # 続きの起動で全件を受領すると、待機を出る手は予約を写しから落とす。閉じる側が受領の証拠で `answer_delivered` を補う（#5151 の r1-5）
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        sid, first, second = _two_answered(conn, pid)
        _reserve(conn, pid, "K", [first, second])
        lane.record_resumed(conn, sid, "conductor", "K", [first, second])
        assert (deliver.close_delivered(conn, pid, first), deliver.close_delivered(conn, pid, second)) == (True, True)
        got = [e.draft.payload for e in store.read_events(conn, pid) if e.draft.kind == "answer_delivered"]
    assert got == [{"via": "reconcile"}, {"via": "reconcile"}]


def test_close_delivered_keeps_a_request_given_back_after_a_partial_receipt_open(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        sid, first, second = _two_answered(conn, pid)
        _reserve(conn, pid, "K", [first, second])
        lane.record_resumed(conn, sid, "conductor", "K", [first])
        _reserve(conn, pid, "K", [second], kind="standby_returned", cause="partial")
        closed = deliver.close_delivered(conn, pid, second)
        _reserve(conn, pid, "K2", [second])
        before = deliver.close_delivered(conn, pid, second)
        lane.record_resumed(conn, sid, "conductor", "K2", [second])
        after = deliver.close_delivered(conn, pid, second)
    assert (closed, before, after) == (False, False, True)


def test_close_delivered_keeps_a_given_back_request_open_across_a_whole_resume_for_another_question(opened):
    # 予約から戻した回答は、同じ行の別の質問の返送で打たれた行全体の再開では閉じず、次の予約の受領で閉じる
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        sid, first, second = _two_answered(conn, pid)
        _reserve(conn, pid, "K", [first, second])
        lane.record_resumed(conn, sid, "conductor", "K", [first])
        _reserve(conn, pid, "K", [second], kind="standby_returned", cause="partial")
        other = _question(conn, pid)
        _answer(conn, pid, other, "C 案", "三つ目")
        lane.record_resumed(conn, sid, "conductor")
        whole = (deliver.close_delivered(conn, pid, other), deliver.close_delivered(conn, pid, second))
        _reserve(conn, pid, "K2", [second])
        lane.record_resumed(conn, sid, "conductor", "K2", [second])
        after = deliver.close_delivered(conn, pid, second)
    assert whole == (True, False)
    assert after is True


def test_close_delivered_reads_a_reserved_request_on_the_row_of_the_reservation_not_by_the_delivery(opened):
    # 作業を特定できない回答を渡した後に予約が覆ったら、渡した記録では閉じず、予約の行の受領を待つ
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        key = _question(conn, pid)
        answer_without_row(conn, pid, key, "returned", "戻す", "organizer")
        assert deliver.record_delivered(conn, pid, key, deliver.VIA_SCREEN) is True
        _reserve(conn, pid, "K", [key])
        (got,) = _pending(conn, pid)
        before = deliver.close_delivered(conn, pid, key)
        sid = _running(conn, pid)
        lane.record_resumed(conn, sid, "conductor", "K", [key])
        after = deliver.close_delivered(conn, pid, key)
        row = _row(conn, pid).key
    assert (got.row, got.resumed) == (row, False)
    assert (before, after) == (False, True)


def test_close_delivered_does_not_take_a_resumed_of_a_reservation_as_the_receipt_of_an_answer_outside_it(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        sid, first, second = _two_answered(conn, pid)
        _reserve(conn, pid, "K", [first])
        lane.record_resumed(conn, sid, "conductor", "K", [first])
        outside = deliver.close_delivered(conn, pid, second)
        lane.record_resumed(conn, sid, "conductor")
        whole = deliver.close_delivered(conn, pid, second)
    assert (outside, whole) == (False, True)


def test_a_resumed_of_a_reservation_keeps_the_row_awaiting_an_answer_outside_it(opened):
    # 予約に載せた回答だけの受領では、予約の外の回答を待つ行のまま（再起動の判断が回答の後の再開経路を選べる）
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        sid, first, second = _two_answered(conn, pid)
        _reserve(conn, pid, "K", [first])
        lane.record_resumed(conn, sid, "conductor", "K", [first])
        outside = _row(conn, pid).awaiting_next
        lane.record_resumed(conn, sid, "conductor", "K2", [second])
        both = _row(conn, pid).awaiting_next
    assert (outside, both) == (True, False)


# --- to_wrapper の結果の分け方と withdraw（#5151 の決定 2・8）------------------------------------------------


# `ndf relay answer` の結果は共通の結果生成関数で組む（試行の ID は `cause.instance`、取り下げの結果は `metrics.withdraw`）。停止理由の種類
# `pending`・`cache_expired`・`unsupported` を表へ足すのは relay の CLI の側なので、`cause` は `result.result` へ直に渡す
_RELAY = "relay"


def _stopped(kind, instance=None):
    cause = {"kind": kind, "detail": "s", **({"instance": instance} if instance else {})}
    return json.dumps(result.result(_RELAY, result.STOPPED, "s", cause=cause))


def _withdrawn(outcome):
    return json.dumps(result.result(_RELAY, result.OK, "s", metrics={"withdraw": outcome}))


def test_to_wrapper_with_require_cache_passes_the_flag():
    run = _Runner(stdout=_result("ok"))
    assert deliver.to_wrapper(_WRAPPER, "t-1", "l", run, require_cache=True)["ok"] is True
    ((argv, _),) = run.calls
    assert argv[-1] == "--require-cache"
    plain = _Runner(stdout=_result("ok"))
    deliver.to_wrapper(_WRAPPER, "t-1", "l", plain)
    assert "--require-cache" not in plain.calls[0][0]


@pytest.mark.parametrize("kind", ["cache_expired", "unsupported", "no_question", "not_entered"])
def test_to_wrapper_returns_an_answer_that_will_never_enter_as_settled(kind):
    got = deliver.to_wrapper(_WRAPPER, "t-1", "l", _Runner(stdout=_stopped(kind)), require_cache=True)
    assert got["ok"] is False and got["settled"] is True and got["cause"] == kind and "pending" not in got


def test_to_wrapper_returns_a_result_past_its_wait_as_pending_with_the_attempt():
    got = deliver.to_wrapper(_WRAPPER, "t-1", "l", _Runner(stdout=_stopped("pending", instance="at1")), require_cache=True)
    assert got["ok"] is False and got["pending"] is True and got["attempt"] == "at1" and "settled" not in got


@pytest.mark.parametrize("outcome", ["withdrawn", "taken", "settled", "busy"])
def test_withdraw_passes_the_attempt_to_the_wrapper_and_reads_the_outcome(outcome):
    run = _Runner(stdout=_withdrawn(outcome))
    assert deliver.withdraw_attempt(_WRAPPER, "t-1", "at1", run) == outcome
    ((argv, _),) = run.calls
    assert argv[1:] == ["relay", "answer", launch.wrapper_name(REPO, "p", "a"), "--tool-use-id", "t-1", "--withdraw", "at1"]


@pytest.mark.parametrize(
    "run",
    [
        _Runner(raises=subprocess.TimeoutExpired(["ndf"], 1)),
        _Runner(raises=OSError("打てない")),
        _Runner(stdout="JSON でない行"),
        _Runner(stdout=_withdrawn("知らない値")),
    ],
)
def test_withdraw_reads_an_unreadable_result_as_busy(run):
    # 取り下げたか分からないときは、入らないとみなさない（次の周で確かめ直す）
    assert deliver.withdraw_attempt(_WRAPPER, "t-1", "at1", run) == "busy"


# --- 実際の `ndf relay answer` が出す結果で読む（#5151 の r1-1）------------------------------------------------
# 試行の ID は `cause.instance`、取り下げの結果は `metrics.withdraw` に載る。relay の CLI の結果を作る関数の出力をそのまま読ませる


_ATTEMPT = "0123456789abcdef0123456789abcdef"


def test_to_wrapper_reads_the_attempt_of_a_pending_answer_from_the_relay_cli_output():
    from ndf.domains.relay import cli as relay_cli

    out = json.dumps(relay_cli._answer_outcome("t-1", _ATTEMPT, None))
    got = deliver.to_wrapper(_WRAPPER, "t-1", "l", _Runner(stdout=out), require_cache=True)
    assert got["pending"] is True and got["attempt"] == _ATTEMPT


@pytest.mark.parametrize("outcome", ["withdrawn", "taken", "settled", "busy"])
def test_withdraw_reads_the_outcome_from_the_relay_cli_output(outcome, monkeypatch, tmp_path, capsys):
    from ndf.domains.relay import cli as relay_cli
    from ndf.domains.relay import signals_attempts

    monkeypatch.setattr(relay_cli, "_answer_features", lambda directory: [signals_attempts.WITHDRAW])
    monkeypatch.setattr(signals_attempts, "withdraw_answer", lambda directory, tool_use_id, attempt, wait: outcome)
    relay_cli._withdraw_request(tmp_path, "t-1", _ATTEMPT)
    printed = capsys.readouterr().out
    assert deliver.withdraw_attempt(_WRAPPER, "t-1", _ATTEMPT, _Runner(stdout=printed)) == outcome
