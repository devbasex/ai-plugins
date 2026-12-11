"""失敗した実行の記録の判定と要約（#5550 の決定 3・4・6）: `judge` の分岐の表・`unreceived`・`failure_of`・`RunStopped`。"""

from __future__ import annotations

import json

import pytest

from ndf.contracts import causes, result
from ndf.core import durable, durable_retry
from ndf.progress import lane, plan, store
from ndf.progress.plan import run as plan_run  # noqa: F401  耐久ステップの登録（`retrying_names`）に必要
from ndf.progress.plan import deliver, run_failed
from ndf.progress.plan.run_failed import FORK, STOP
from plan_decls import REPO, doc
from plan_decls import decl as _decl

BUSY = store.StoreBusy.kind
NONE = plan.Resumed(failed=False, rerun=False)
FAILED = plan.Resumed(failed=True, rerun=False)
RERUN = plan.Resumed(failed=True, rerun=True)
ONE = [("request-1", "a")]
SECRET = "ghp_FAKE0123456789abcdefTOKEN https://user:hunter2@example.invalid/x"


def _failure(step, kind=None, retried=False, error_type="AttributeError"):
    return durable_retry.Failure("wf-1", 3, step, error_type, kind, retried)


# --- judge: リトライを付けたステップ -----------------------------------------------------------------------


@pytest.mark.parametrize("step", ["launch_lane", "order_overlap", "observe"])
@pytest.mark.parametrize("retried", [True, False], ids=["exhausted", "11.3.x-record"])
@pytest.mark.parametrize("resumed", [NONE, FAILED, RERUN], ids=["none", "failed", "rerun"])
def test_judge_forks_a_busy_failure_of_a_retrying_step_without_any_human_action(step, retried, resumed):
    """混雑の記録は、リトライを使い切ったものも 11.3.x のそのままの `StoreBusy` も、`start` を待たずに流し直す。"""
    assert step in durable.retrying_names(BUSY)
    assert run_failed.judge(_failure(step, BUSY, retried), resumed, None) == FORK


@pytest.mark.parametrize(
    ("resumed", "expected"),
    [(NONE, STOP), (FAILED, FORK), (RERUN, FORK)],
    ids=["no-start", "start-after-failure", "rerun"],
)
@pytest.mark.parametrize("retried", [True, False])
def test_judge_waits_for_start_when_a_retrying_step_failed_with_a_code_exception(resumed, expected, retried):
    """リトライを付けたステップのコードの例外は、その実行の ID を `failed` に持つ `plan_resumed` があるときだけ流し直す。"""
    assert run_failed.judge(_failure("launch_lane", None, retried), resumed, None) == expected


# --- judge: deliver（11.3.x の記録の 2 つの場合を含む） ------------------------------------------------------


@pytest.mark.parametrize("unreceived", [[], ONE, None], ids=["empty", "pending", "unread"])
def test_judge_forks_a_deliver_that_exhausted_its_retries_whatever_the_plan_holds(unreceived):
    """このバージョンの `deliver` が使い切った `StoreBusy` は、送る前の読みのものだけなので、計画の状態を問わず流し直す。"""
    assert run_failed.judge(_failure("deliver", BUSY, True), NONE, unreceived) == FORK


def test_judge_forks_a_bare_store_busy_of_deliver_when_every_request_was_received():
    """11.3.x の記録（そのままの `StoreBusy`）でも、返送待ちのすべてが受け取りの記録を持てば、流し直しても送らないので続ける。"""
    assert run_failed.judge(_failure("deliver", BUSY, False), NONE, []) == FORK


@pytest.mark.parametrize("unreceived", [ONE, None], ids=["pending", "unread"])
@pytest.mark.parametrize("kind", [BUSY, None], ids=["bare-store-busy", "code-exception"])
@pytest.mark.parametrize(
    ("resumed", "expected"),
    [(NONE, STOP), (FAILED, STOP), (RERUN, FORK)],
    ids=["no-start", "plain-start", "rerun"],
)
def test_judge_needs_rerun_for_a_deliver_whose_receipt_cannot_be_confirmed(resumed, expected, kind, unreceived):
    """受け取りを確かめられない `deliver` は、汎用の `start` では STOP、`--rerun` の後だけ FORK。"""
    assert run_failed.judge(_failure("deliver", kind, False), resumed, unreceived) == expected


@pytest.mark.parametrize(
    ("resumed", "expected"), [(NONE, STOP), (FAILED, FORK), (RERUN, FORK)], ids=["no-start", "plain-start", "rerun"]
)
def test_judge_treats_a_deliver_code_exception_like_any_step_when_every_request_was_received(resumed, expected):
    assert run_failed.judge(_failure("deliver", None, False), resumed, []) == expected


# --- judge: GitHub を変えるリリースの 2 つ --------------------------------------------------------------------


@pytest.mark.parametrize("step", ["assemble_release", "settle_release"])
@pytest.mark.parametrize("kind", [BUSY, None], ids=["store-busy", "code-exception"])
@pytest.mark.parametrize("retried", [True, False])
@pytest.mark.parametrize(
    ("resumed", "expected"),
    [(NONE, STOP), (FAILED, STOP), (RERUN, FORK)],
    ids=["no-start", "plain-start", "rerun"],
)
def test_judge_needs_rerun_for_the_release_steps_whatever_the_exception(resumed, expected, retried, kind, step):
    """リリースのステップは外の操作の済んだかが分からないので、例外の種類を問わず汎用の `start` では流し直さない。"""
    assert step not in durable.retrying_names(BUSY)
    assert run_failed.judge(_failure(step, kind, retried), resumed, None) == expected


# --- judge: それ以外 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("step", ["", "some_step"], ids=["outside-a-step", "other-step"])
@pytest.mark.parametrize("kind", [BUSY, None], ids=["store-busy", "code-exception"])
@pytest.mark.parametrize(
    ("resumed", "expected"), [(NONE, STOP), (FAILED, FORK), (RERUN, FORK)], ids=["no-start", "plain-start", "rerun"]
)
def test_judge_waits_for_start_for_a_failure_outside_the_retrying_steps(resumed, expected, kind, step):
    assert run_failed.judge(_failure(step, kind, False), resumed, None) == expected


# --- needs_pending / needs_rerun ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("step", "kind", "retried", "expected"),
    [
        ("deliver", None, False, True),
        ("deliver", BUSY, False, True),
        ("deliver", None, True, True),
        ("deliver", BUSY, True, False),
        ("launch_lane", None, False, False),
        ("assemble_release", BUSY, False, False),
    ],
)
def test_needs_pending_reads_the_plan_only_for_a_deliver_failure_other_than_exhausted_store_busy(step, kind, retried, expected):
    assert run_failed.needs_pending(_failure(step, kind, retried)) is expected


@pytest.mark.parametrize(
    ("failure", "unreceived", "expected"),
    [
        (_failure("deliver", BUSY, False), ONE, True),
        (_failure("deliver", BUSY, False), None, True),
        (_failure("deliver", BUSY, False), [], False),
        (_failure("deliver", BUSY, True), ONE, False),
        (_failure("deliver", None, False), [], False),
        (_failure("assemble_release", None), None, True),
        (_failure("settle_release", BUSY), [], True),
        (_failure("launch_lane", None), ONE, False),
    ],
)
def test_needs_rerun_matches_the_rows_of_judge_that_ask_for_a_rerun(failure, unreceived, expected):
    assert run_failed.needs_rerun(failure, unreceived) is expected
    if expected:
        assert run_failed.judge(failure, FAILED, unreceived) == STOP
        assert run_failed.judge(failure, RERUN, unreceived) == FORK


# --- unreceived -----------------------------------------------------------------------------------------------


def _planned(st):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, doc(_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",))), True)


def _running(conn, pid, name):
    view, rows = lane.read_view(conn, pid)
    sid = store.create_machine(conn, ("sprint", REPO, f"{name}-1"), view.lanes[name].machine_id, None, [])
    lane.start_row(conn, pid, name, rows[name][0].key, sid)


def _answered(conn, pid, name, tool_use_id):
    key = plan.open_request(conn, pid, {"lane": name, "kind": plan.QUESTION_KIND, "tool_use_id": tool_use_id}, "質問", "workflow")
    plan.answer_request(conn, pid, key, plan.RequestAnswer("A 案", "推奨", "human"))
    return key


def test_unreceived_returns_only_the_requests_without_a_receipt_in_plan_order(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        _running(conn, pid, "a")
        _running(conn, pid, "b")
        on_b = _answered(conn, pid, "b", "t-b")
        on_a = _answered(conn, pid, "a", "t-a")
        view, rows = lane.read_view(conn, pid)
    assert run_failed.unreceived(view, rows) == [(on_a, "a"), (on_b, "b")]


def test_unreceived_leaves_out_a_request_whose_row_resumed_after_the_answer(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        _running(conn, pid, "a")
        key = _answered(conn, pid, "a", "t-a")
        view, rows = lane.read_view(conn, pid)
        row = rows["a"][0]
        rows = {**rows, "a": [row.__class__(**{**row.__dict__, "resumed_seq": row.answered_seq})]}
    assert key not in [k for k, _ in run_failed.unreceived(view, rows)]


def test_unreceived_reads_delivered_for_a_request_without_a_row(opened):
    pid = _planned(opened)
    with store.transaction(opened) as conn:
        key = _answered(conn, pid, "a", "t-a")
        view, rows = lane.read_view(conn, pid)
        assert run_failed.unreceived(view, rows) == [(key, "a")]
    # 作業の無いレーンへの回答は、渡した記録 `delivered` で受け取りを見る（行が無い）
    with store.transaction(opened) as conn:
        assert deliver.record_delivered(conn, pid, key, deliver.VIA_SCREEN) is not None
        view, rows = lane.read_view(conn, pid)
    assert run_failed.unreceived(view, rows) == []


# --- failure_of / RunStopped ----------------------------------------------------------------------------------


def _leaky_failure(step="launch_lane", error=None):
    """例外の本文に作り物の資格情報を入れた実行の失敗を、記録から要約する道（`summarize_failure`）で作る。"""
    last = {"function_id": 4, "function_name": step, "error": error or AttributeError(SECRET)}
    return durable_retry.summarize_failure("wf-1", last, None)


def test_failure_of_carries_the_identifiers_and_the_fixed_summary():
    got = run_failed.failure_of(_leaky_failure(), None)
    assert got == {
        "workflow": "wf-1",
        "step": "launch_lane",
        "error": {"type": "AttributeError", "summary": run_failed.NO_SUMMARY},
        "rerun": False,
    }


def test_failure_of_uses_the_meaning_of_the_kind_the_exception_carries():
    got = run_failed.failure_of(_failure("launch_lane", BUSY, True, "StoreBusy"), None)
    assert got["error"] == {"type": "StoreBusy", "summary": causes.row(BUSY).meaning}


def test_failure_of_falls_back_to_the_fixed_sentence_for_a_kind_outside_the_table():
    got = run_failed.failure_of(_failure("launch_lane", "no_such_kind_" + SECRET[:10]), None)
    assert got["error"]["summary"] == run_failed.NO_SUMMARY


@pytest.mark.parametrize("pending", [ONE, None, []], ids=["pending", "unread", "empty"])
def test_failure_of_adds_the_requests_only_for_deliver_and_keeps_none_apart_from_empty(pending):
    got = run_failed.failure_of(_failure("deliver", None), pending)
    assert got["requests"] == (None if pending is None else [{"request": k, "lane": name} for k, name in pending])
    assert "requests" not in run_failed.failure_of(_failure("launch_lane", None), pending)


@pytest.mark.parametrize(
    ("failure", "pending", "rerun"),
    [
        (_failure("assemble_release"), None, True),
        (_failure("deliver", BUSY), ONE, True),
        (_failure("deliver", None), [], False),
        (_failure("launch_lane"), None, False),
    ],
)
def test_failure_of_rerun_follows_needs_rerun(failure, pending, rerun):
    assert run_failed.failure_of(failure, pending)["rerun"] is rerun


def test_failure_of_never_carries_the_exception_text():
    """資格情報を本文に持つ例外の記録から作った要約の全体に、本文も資格情報も無い。"""
    for step in ("launch_lane", "deliver", "assemble_release"):
        text = json.dumps(run_failed.failure_of(_leaky_failure(step), ONE), ensure_ascii=False)
        assert "ghp_" not in text and "hunter2" not in text and "FAKE" not in text


@pytest.mark.parametrize("kind", ["workflow_failed", "store_busy"])
def test_run_stopped_builds_a_stopped_result_from_fixed_sentences_only(kind):
    failure = run_failed.failure_of(_leaky_failure(), None)
    exc = run_failed.RunStopped(kind, failure)
    out = result.stopped("lanes", exc.kind, exc.summary, metrics={"failure": exc.failure})
    assert out["cause"]["kind"] == kind
    text = json.dumps(out, ensure_ascii=False)
    assert "ghp_" not in text and "hunter2" not in text and "FAKE" not in text
    assert str(exc) == exc.summary


def test_run_stopped_summary_of_workflow_failed_names_the_step_and_the_error_type():
    failure = run_failed.failure_of(_leaky_failure(), None)
    summary = run_failed.RunStopped("workflow_failed", failure).summary
    assert summary == f"{causes.row('workflow_failed').meaning}（ステップ launch_lane・AttributeError）"


def test_run_stopped_summary_of_store_busy_is_the_meaning_of_the_kind():
    failure = run_failed.failure_of(_failure("launch_lane", BUSY, True, "StoreBusy"), None)
    assert run_failed.RunStopped(BUSY, failure).summary == causes.row(BUSY).meaning


def test_run_stopped_refuses_a_kind_other_than_the_two_stops():
    with pytest.raises(ValueError):
        run_failed.RunStopped("invalid", {})


def test_workflow_failed_is_a_human_stop_with_exit_code_one():
    row = causes.row("workflow_failed")
    assert (row.exit, row.route) == (1, "human")
