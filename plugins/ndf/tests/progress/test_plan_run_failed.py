"""失敗した実行の記録の判定と要約（#5550 の決定 3・4・6）: `judge` の分岐の表・`unreceived`・`failure_of`・`RunStopped`。"""

from __future__ import annotations

import contextlib
import json

import pytest
from jsonschema import Draft202012Validator

from ndf import contracts
from ndf.contracts import causes, result
from ndf.core import durable, durable_retry
from ndf.progress import lane, model, plan, store
from ndf.progress.lane import launch
from ndf.progress.plan import run as plan_run
from ndf.progress.plan import deliver, run_failed
from ndf.progress.plan import cli as plan_cli
from ndf.progress.plan.run_failed import FORK, STOP
from plan_decls import REPO, doc
from plan_decls import decl as _decl
from result_json import last_result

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


@pytest.mark.parametrize(("resumed", "expected"), [(NONE, STOP), (FAILED, FORK), (RERUN, FORK)], ids=["no-start", "plain-start", "rerun"])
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
@pytest.mark.parametrize(("resumed", "expected"), [(NONE, STOP), (FAILED, FORK), (RERUN, FORK)], ids=["no-start", "plain-start", "rerun"])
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


# --- unreceived -----------------------------------------------------------------------------------------------


def _view(*requests):
    """レーン a・b の計画と、開いたリクエストの読み込み済みの値。"""
    lanes = {name: lane.LaneSpec(name, f"m-{name}", "sprint", ()) for name in ("a", "b")}
    return lane.PlanView("m", "p", lane.RUNNING, (), {}, None, lanes=lanes, requests={r.key: r for r in requests})


def _answered(key, name, row=None, delivered=None):
    answer = {"result": "A 案", "reason": "推奨", "by": "human", **({"row": row} if row else {})}
    return lane.Request(key, name, {"lane": name, "kind": plan.QUESTION_KIND}, "質問", answer=answer, delivered=delivered)


def _row(key, answered_seq=5, resumed_seq=0):
    """行全体の再開（`act` の無い `row_resumed`）は、再開の番号と行全体の再開の番号を同じ値で進める（#5151）。"""
    return lane.LaneRow(
        key,
        {"kind": "sprint"},
        lane.RUNNING,
        sprint_id=f"s-{key}",
        answered_seq=answered_seq,
        resumed_seq=resumed_seq,
        resumed_whole_seq=resumed_seq,
    )


def test_unreceived_returns_only_the_requests_without_a_receipt_in_plan_order():
    view = _view(_answered("q-b", "b", row="rb"), _answered("q-a", "a", row="ra"))
    rows = {"a": [_row("ra")], "b": [_row("rb")]}
    assert run_failed.unreceived(view, rows) == [("q-a", "a"), ("q-b", "b")]


def test_unreceived_leaves_out_a_request_whose_row_resumed_after_the_answer():
    view = _view(_answered("q-a", "a", row="ra"), _answered("q-b", "b", row="rb"))
    rows = {"a": [_row("ra", answered_seq=5, resumed_seq=5)], "b": [_row("rb")]}
    assert run_failed.unreceived(view, rows) == [("q-b", "b")]


def test_unreceived_reads_delivered_for_a_request_without_a_row():
    """作業の無いレーンへの回答は、渡した記録 `delivered` で受け取りを見る（行が無い）。"""
    rows = {"a": [], "b": []}
    assert run_failed.unreceived(_view(_answered("q-a", "a")), rows) == [("q-a", "a")]
    assert run_failed.unreceived(_view(_answered("q-a", "a", delivered=deliver.VIA_SCREEN)), rows) == []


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


# --- advance: 失敗した実行の記録からの続き（#5550 の決定 3・4・6、受け入れ条件 7・8・9） ----------------------------------


class Runs:
    """耐久の層の偽。実行の ID ごとの状態と結果・失敗の記録を持ち、`start`・`fork` は台本の結果を返すか例外を投げる。

    台本 `script[ID]` は、結果の辞書か、実行の例外。例外を投げたら実行は `ERROR` になり、`failures[ID]` が `failure` の戻り値になる。
    """

    def __init__(self, monkeypatch):
        self.status_of: dict[str, str] = {}
        self.done: dict[str, dict] = {}
        self.failures: dict[str, durable_retry.Failure] = {}
        self.script: dict[str, object] = {}
        self.calls: list[tuple] = []
        self.asked: list[str] = []
        for name in ("status", "failure", "result", "start", "fork"):
            monkeypatch.setattr(plan_run.durable, name, getattr(self, f"_{name}"))
        self.held_at_launch: bool | None = None
        monkeypatch.setattr(plan_run.durable, "session", self._session)

    @contextlib.contextmanager
    def _session(self, root, key, before=None, revision=0):
        """本物と同じく、キーのロックを取った後・DBOS を起動する前に `before` を打つ。起動の時点の保持の目印の有無を残す。"""
        if before is not None:
            before()
        self.held_at_launch = (root / durable.DBOS_DIR / f"{durable.run_name(key)}{durable.HOLD_SUFFIX}").exists()
        yield

    def finished(self, wid, outcome="completed"):
        self.status_of[wid] = "SUCCESS"
        self.done[wid] = {"outcome": outcome, "launched": [], "failed": [], "errors": []}

    def errored(self, wid, step="launch_lane", kind=None, retried=False, function_id=3, error_type="AttributeError"):
        self.status_of[wid] = "ERROR"
        self.failures[wid] = durable_retry.Failure(wid, function_id, step, error_type, kind, retried)

    def _status(self, wid):
        self.asked.append(wid)
        return self.status_of.get(wid)

    def _failure(self, wid):
        return self.failures.get(wid) if self.status_of.get(wid) == "ERROR" else None

    def _result(self, wid):
        self.calls.append(("result", wid))
        return self._play(wid)

    def _start(self, fn, wid, spec):
        self.calls.append(("start", wid))
        return self._play(wid)

    def _fork(self, wid, step, new_id):
        self.calls.append(("fork", wid, step, new_id))
        return self._play(new_id)

    def _play(self, wid):
        got = self.script.get(wid)
        if isinstance(got, BaseException):
            self.status_of[wid] = "ERROR"
            raise got
        if wid in self.done:
            return self.done[wid]
        self.finished(wid, **({"outcome": got} if isinstance(got, str) else {}))
        return self.done[wid]

    def forked(self):
        return [c for c in self.calls if c[0] == "fork"]


@pytest.fixture
def runs(monkeypatch):
    return Runs(monkeypatch)


@pytest.fixture
def opened(root):
    """SQLite だけの計画の DB。耐久の層は偽で、ここの分岐・実行の ID・終了コードは DB の種類で変わらないので、PostgreSQL では流さない。"""
    with store.open_store(store.default_url(root), root) as st:
        yield st


@pytest.fixture
def running(opened, root):
    """動いている計画 p6 と、その場所。計画の ID・場所・再開の記録を書く関数を返す。"""
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, doc(_decl("a", [[1]]), rules=["develop へ出す"]), True)
        plan.start_plan(conn, pid)

    def resume(failed=(), rerun=()):
        with store.transaction(opened) as conn:
            plan.start_plan(conn, pid, failed=failed, rerun=rerun)

    where = plan_run.Where(root, opened.url, REPO, root)
    return where, resume


WID = plan_run.workflow_id("p6")
WID2 = plan_run.workflow_id("p6", 2)
WID3 = plan_run.workflow_id("p6", 3)


def _advance(where):
    return plan_run.advance(where, "p6", plan_run.policy())


def _held(where):
    """失敗の記録を片付けで移さない保持の目印（`durable.hold_name`）が計画 p6 のキーにあるか。"""
    return (where.root / durable.DBOS_DIR / f"{durable.run_name(plan_run.durable_key('p6'))}{durable.HOLD_SUFFIX}").exists()


def test_advance_stops_with_workflow_failed_for_a_code_exception_instead_of_raising_the_recorded_one(runs, running):
    """再現: リトライを使い切った `ERROR` の実行から起動しても、記録した例外を返し直さず、人へ戻す止まりで終わる。"""
    where, _ = running
    runs.errored(WID, kind=None)
    runs.script[WID] = AttributeError(SECRET)
    with pytest.raises(run_failed.RunStopped) as stopped:
        _advance(where)
    assert stopped.value.kind == "workflow_failed"
    assert stopped.value.failure["workflow"] == WID and stopped.value.failure["step"] == "launch_lane"
    assert runs.forked() == [] and ("start", WID2) not in runs.calls and ("result", WID) not in runs.calls


@pytest.mark.parametrize("retried", [True, False], ids=["exhausted", "11.3.x-record"])
def test_advance_forks_a_busy_failure_from_the_failed_step_without_any_start(runs, running, retried):
    where, _ = running
    runs.errored(WID, kind=BUSY, retried=retried, function_id=7, error_type="StoreBusy")
    out = _advance(where)
    assert runs.forked() == [("fork", WID, 7, WID2)] and out["outcome"] == "completed"
    assert runs.status_of[WID] == "ERROR"  # 元の記録は書き換えない（I1）


def test_advance_forks_a_code_exception_only_after_a_start_that_names_the_failed_run(runs, running):
    where, resume = running
    runs.errored(WID, kind=None, function_id=4)
    resume(failed=["wf-of-another-run"])
    with pytest.raises(run_failed.RunStopped):
        _advance(where)
    assert runs.forked() == []
    # 止まっている間は、片付けが失敗の記録を移さないよう保持の目印を置き、続けられたら外す
    assert _held(where)
    resume(failed=[WID])
    assert _advance(where)["outcome"] == "completed"
    assert runs.forked() == [("fork", WID, 4, WID2)]
    assert not _held(where)


def test_advance_does_not_fork_a_failure_that_happened_after_the_start(runs, running):
    """時刻は比べない。`start` が失敗した実行の ID を載せていなければ、後に失敗した実行は流し直さない。"""
    where, resume = running
    resume(failed=[])
    runs.errored(WID, kind=None)
    with pytest.raises(run_failed.RunStopped):
        _advance(where)
    assert runs.forked() == []


def test_advance_starts_the_next_run_from_the_beginning_when_no_step_was_recorded(runs, running):
    where, _ = running
    runs.errored(WID, kind=BUSY, retried=True, function_id=None, error_type="StoreBusy")
    assert _advance(where)["outcome"] == "completed"
    assert runs.forked() == [] and ("start", WID2) in runs.calls


def test_advance_never_forks_when_the_next_run_exists_and_waits_for_it(runs, running):
    """次の実行が既にあれば（別のプロセスが fork した後）、もう 1 本 fork せず、その実行の結果を待つ（I2）。"""
    where, _ = running
    runs.errored(WID, kind=BUSY, retried=True, function_id=7, error_type="StoreBusy")
    runs.status_of[WID2] = "PENDING"
    out = _advance(where)
    assert runs.forked() == [] and ("result", WID2) in runs.calls and out["outcome"] == "completed"


def test_advance_skips_every_errored_run_that_has_a_successor_and_forks_the_last_one(runs, running):
    where, _ = running
    runs.errored(WID, kind=BUSY, retried=True, function_id=2, error_type="StoreBusy")
    runs.errored(WID2, kind=BUSY, retried=True, function_id=5, error_type="StoreBusy")
    _advance(where)
    assert runs.forked() == [("fork", WID2, 5, WID3)]
    # 次の番号の有無を調べた状態をそのまま使い、同じ ID の状態を読み直さない
    assert runs.asked[:3] == [WID, WID2, WID3]


def test_advance_returns_the_recorded_result_of_a_run_that_is_not_an_error(runs, running):
    where, _ = running
    runs.finished(WID, "stopped")
    assert _advance(where)["outcome"] == "stopped"
    assert runs.calls == [("result", WID)]


def test_advance_returns_a_restartable_outcome_of_the_run_it_just_started(runs, running):
    """今回始めた実行が区切りで終われば、そのまま返す（次の ID で始め直さない）。"""
    where, _ = running
    runs.script[WID] = plan_run.run_decide.OUTCOME_PAUSED
    assert _advance(where)["outcome"] == plan_run.run_decide.OUTCOME_PAUSED
    assert runs.calls == [("start", WID)]


def test_advance_goes_on_to_the_next_id_after_a_restartable_outcome(runs, running):
    where, _ = running
    runs.finished(WID, plan_run.run_decide.OUTCOME_PAUSED)
    assert _advance(where)["outcome"] == "completed" and ("start", WID2) in runs.calls


def test_advance_stops_with_store_busy_when_this_run_used_up_its_retries(runs, running):
    """今回の実行（fork したもの）がリトライを使い切れば、`store_busy`（75）。見守りプロセスが間隔を広げて起動し直す。"""
    where, _ = running
    runs.errored(WID, kind=BUSY, retried=True, function_id=7, error_type="StoreBusy")
    runs.script[WID2] = store.StoreBusy("書き込みが待った " + SECRET)
    runs.failures[WID2] = durable_retry.Failure(WID2, 7, "launch_lane", "StoreBusy", BUSY, True)
    with pytest.raises(run_failed.RunStopped) as stopped:
        _advance(where)
    assert stopped.value.kind == BUSY and stopped.value.failure["workflow"] == WID2
    assert runs.forked() == [("fork", WID, 7, WID2)]  # 今回の実行をもう 1 本 fork しない
    assert _held(where)
    out = plan_cli._stopped(stopped.value)
    assert causes.exit_code(out["cause"]["kind"]) == 75
    assert "FAKE" not in json.dumps(out, ensure_ascii=False)


def test_advance_stops_with_store_busy_when_a_new_run_used_up_its_retries(runs, running):
    where, _ = running
    runs.script[WID] = store.StoreBusy("待った")
    runs.failures[WID] = durable_retry.Failure(WID, 2, "observe", "StoreBusy", BUSY, True)
    with pytest.raises(run_failed.RunStopped) as stopped:
        _advance(where)
    assert stopped.value.kind == BUSY and runs.calls == [("start", WID)]


def test_advance_stops_with_workflow_failed_when_this_run_ended_on_a_code_exception(runs, running):
    where, _ = running
    runs.errored(WID, kind=BUSY, retried=True, function_id=7, error_type="StoreBusy")
    runs.script[WID2] = AttributeError(SECRET)
    runs.failures[WID2] = durable_retry.Failure(WID2, 9, "launch_lane", "AttributeError", None, False)
    with pytest.raises(run_failed.RunStopped) as stopped:
        _advance(where)
    assert stopped.value.kind == "workflow_failed" and stopped.value.failure["workflow"] == WID2
    assert causes.exit_code(plan_cli._stopped(stopped.value)["cause"]["kind"]) == 1
    assert "FAKE" not in json.dumps(stopped.value.failure, ensure_ascii=False)


def test_advance_stops_with_workflow_failed_when_this_run_ended_on_a_busy_release_step(runs, running):
    """GitHub を変えるリリースのステップは、リトライを付けない。混雑で終わっても人へ戻す（外の操作の済んだかが分からない）。"""
    where, _ = running
    runs.script[WID] = store.StoreBusy("待った")
    runs.failures[WID] = durable_retry.Failure(WID, 6, "assemble_release", "StoreBusy", BUSY, False)
    with pytest.raises(run_failed.RunStopped) as stopped:
        _advance(where)
    assert stopped.value.kind == "workflow_failed" and stopped.value.failure["rerun"] is True


def test_advance_reraises_an_exception_that_left_no_failed_run(runs, running):
    """実行が `ERROR` になっていない例外（記録を読めないなど）は、これまでどおりそのまま上へ出す。"""
    where, _ = running

    class Unreachable(Exception):
        pass

    def start(fn, wid, spec):
        raise Unreachable()

    runs._start = start
    plan_run.durable.start = start
    with pytest.raises(Unreachable):
        _advance(where)
    assert _held(where)  # 例外で抜けたので、保持の目印は流す前に置いたまま残る


def test_advance_keeps_the_hold_when_the_process_ends_right_after_the_failure_was_recorded(runs, running):
    """DBOS が `ERROR` を記録した直後にプロセスが終わっても（止まりの判定まで進まない）、保持の目印は流す前に置いてあるので残る。"""
    where, _ = running
    runs.script[WID] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        _advance(where)
    assert runs.status_of[WID] == "ERROR" and _held(where)


def test_advance_holds_the_records_before_dbos_launches_and_recovers_old_runs(runs, running):
    """保持の目印は DBOS の起動（途中の実行の回復）より前に置く。旧版の途中の実行が回復で失敗した直後に終わっても残る。"""
    where, _ = running
    assert _advance(where)["outcome"] == "completed"
    assert runs.held_at_launch is True


def test_advance_drops_the_hold_when_the_plan_ends_without_an_exception(runs, running):
    where, _ = running
    assert _advance(where)["outcome"] == "completed"
    assert not _held(where)


def test_advance_reports_the_unreceived_requests_of_a_deliver_failure(runs, running):
    """`deliver` の失敗の判定に、計画の返送待ちを読む。返送待ちが無ければ `requests` は空で、`--rerun` は必要ない。"""
    where, _ = running
    runs.errored(WID, step="deliver", kind=None, function_id=5)
    with pytest.raises(run_failed.RunStopped) as stopped:
        _advance(where)
    assert stopped.value.failure["requests"] == [] and stopped.value.failure["rerun"] is False


def test_advance_keeps_a_deliver_failure_for_a_rerun_when_the_plan_cannot_be_read(runs, running, monkeypatch):
    where, resume = running
    runs.errored(WID, step="deliver", kind=None, function_id=5)
    resume(failed=[WID])
    real = plan_run.lane.read_view

    def broken(conn, pid):
        raise store.StoreBusy("待った")

    monkeypatch.setattr(plan_run.lane, "read_view", broken)
    with pytest.raises(run_failed.RunStopped) as stopped:
        _advance(where)
    assert stopped.value.failure["requests"] is None and stopped.value.failure["rerun"] is True and runs.forked() == []
    monkeypatch.setattr(plan_run.lane, "read_view", real)


def test_run_stopped_is_stoppable_and_the_result_carries_the_failure_and_passes_the_schema(runs, running, capsys, monkeypatch):
    """`ndf lanes run` は、人へ戻す止まりを終了コード 1 の結果 JSON（`metrics.failure`）にして出す。"""
    where, _ = running
    runs.errored(WID, step="deliver", kind=None, function_id=5)
    monkeypatch.setattr(plan_cli, "_where", lambda cwd: where)
    code = plan_cli.main(["run", "p6", "--instructed"])
    out = last_result(capsys.readouterr().out)
    assert code == 1 and out["status"] == "stopped" and out["cause"]["kind"] == "workflow_failed"
    assert out["metrics"]["failure"]["workflow"] == WID and out["metrics"]["failure"]["requests"] == []
    # 結果のスキーマの `metrics` は閉じている。`failure` の項目が通る形で定義されていることを、定義から確かめる
    declared = contracts.load_json(contracts.schema_path("io/lanes.result"))["properties"]["metrics"]["properties"]["failure"]
    assert set(out["metrics"]["failure"]) <= set(declared["properties"]) and set(declared["required"]) <= set(out["metrics"]["failure"])
    Draft202012Validator(declared).validate(out["metrics"]["failure"])


# --- 耐久ステップの StoreBusy のリトライ（#5550 の受け入れ条件 6・I6）。返送の場合は test_plan_run_deliver.py ------------


def _busy() -> store.StoreBusy:
    return store.StoreBusy("書き込みが 30 秒を超えて待った: database is locked")


@durable.workflow
def _launch_flow(spec: dict) -> dict:
    return plan_run.launch_lane(spec, "a", "r1", {})


def test_5550_a_launch_step_retries_a_store_busy_before_launching_and_the_workflow_goes_on(dbos_session, monkeypatch):
    """起動の前の読みが 1 回 `StoreBusy` を受けても、ステップの中でリトライし、耐久ワークフローは `ERROR` で終わらない。"""
    opened_count = []

    @contextlib.contextmanager
    def conn(spec):
        opened_count.append(spec["plan"])
        if len(opened_count) == 1:
            raise _busy()
        raise launch.Unsupported("起動する入力を組めない")
        yield

    monkeypatch.setattr(plan_run, "_conn", conn)
    got = durable.start(_launch_flow, "wf-5550-launch", {"repo": REPO, "plan": "p6", "plan_id": "x"})
    assert durable.status("wf-5550-launch") == "SUCCESS"
    assert got["final"] is True and len(opened_count) == 2


@durable.workflow
def _touches_flow(spec: dict) -> dict:
    return plan_run.observe_touches(spec)


def test_5550_a_busy_first_read_of_the_touches_cycle_is_retried_by_the_step(dbos_session, monkeypatch):
    """観測の周の最初の DB 読みが 1 回 `StoreBusy` を受けると、周もステップも受け止めずにリトライし、周をやり直す。"""
    reads = []

    def own_db(ctx, body):
        reads.append(ctx.pid)
        if len(reads) == 1:
            raise _busy()
        raise model.Refused("計画は動いていない")

    monkeypatch.setattr(plan_run.touches, "_on_own_db", own_db)
    spec = {"url": "sqlite:///unused", "root": "unused", "plan_id": "x-5550", "plan": "p6", "repo": REPO, "cwd": "unused", "poll": 60}
    got = durable.start(_touches_flow, "wf-5550-touches", spec)
    assert durable.status("wf-5550-touches") == "SUCCESS"
    assert reads == ["x-5550", "x-5550"] and got["completable"] is False


def test_5550_the_planned_steps_retry_store_busy_and_the_release_steps_do_not():
    """決定 3 の表で「付ける」とした 14 個のステップだけが `StoreBusy` でリトライする。"""
    retrying = durable.retrying_names("store_busy")
    planned = {
        "observe", "observe_touches", "launch_lane", "report", "withdraw", "release_touches", "order_overlap", "lift_order",
        "deliver", "record_delivery", "complete", "assign_idle", "give_up_assembly", "give_up_settlement",
    }  # fmt: skip
    assert planned <= retrying
    assert not {"assemble_release", "settle_release"} & retrying
