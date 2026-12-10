"""耐久ワークフローの回答の返送（#4304 の受け入れ条件 2・I1）。

判断（`run_decide`）は DB を使わずに確かめる。写しと耐久ステップ `run.deliver` は `opened`（SQLite と PostgreSQL）で確かめ、
`ndf relay answer` と起動し直しは差し替える。
"""

from __future__ import annotations

import contextlib
from types import SimpleNamespace

import pytest

from ndf import identity
from ndf.core import durable
from ndf.core.actors import TURN_END
from ndf.progress import lane, model, plan, store
from ndf.progress.lane import launch
from ndf.progress.plan import run, run_decide
from ndf.progress.plan.run_decide import Deliver, Done, Launch, Observe, Policy, Report, RunState, Sleep
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc

POLICY = Policy(poll=30.0, attempts=2)
GOAL_HEAD = f"/goal /ndf:development-workflow #1 -- {launch.GOAL_END}。"


@pytest.fixture(autouse=True)
def _no_liveness_probes(monkeypatch):
    """生死の判定の材料（`ndf relay ls`・`ndf progress wait`）を打たない。"""
    monkeypatch.setattr(launch, "wrappers", lambda run=None, activity=False: None)
    monkeypatch.setattr(launch, "sprint_wait", lambda sprint_id, run=None: None)


def _snap(state="running", running=()):
    snap = run_decide.snapshot(state, False, [], list(running))
    return run_decide.with_halts(run_decide.with_stalls(snap, []), [])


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


DELIVER = Policy(poll=30.0, attempts=2, deliver_attempts=2, deliver_grace=60.0)
OK = {"ok": True, "detail": "渡した"}


def _dsnap(*deliveries, state="running", running=(("a", "r1", "s1"),)):
    """返送の対象（リクエスト, レーン, 作業, 渡したか, 受け取ったか, delivery_failed が開いているか）を持つ写し。"""
    return run_decide.with_progress(_snap(state=state, running=list(running)), list(deliveries))


def _dstep(state, done):
    nxt = run_decide.decide(DELIVER, state, done)
    return nxt.act, nxt.state


def test_4304_an_answered_request_is_delivered_once_and_closed_after_the_lane_takes_it():
    act, state = _dstep(RunState(), Done(Observe(), _dsnap(("q1", "a", "r1", False, False, False))))
    assert act == Deliver("q1", "a", "r1")
    act, state = _dstep(state, Done(act, OK))
    assert act == Sleep(30.0)
    # 渡した後、受け取った記録が無い間（猶予の内）は打ち直さない
    act, state = _dstep(state, Done(Observe(), _dsnap(("q1", "a", "r1", True, False, False))))
    assert act == Sleep(30.0)
    # 受け取った記録の後に閉じる
    act, state = _dstep(state, Done(Observe(), _dsnap(("q1", "a", "r1", True, True, False))))
    assert act == Deliver("q1", "a", "r1", close=True)
    act, state = _dstep(state, Done(act, {"ok": True, "closed": True, "stale": False}))
    assert act == Sleep(30.0)
    act, state = _dstep(state, Done(Observe(), _dsnap()))
    assert act == Sleep(30.0) and state.delivered == ()


def test_4304_a_delivered_request_is_not_redelivered_until_the_grace_is_over():
    """猶予の最後の観測では手が出ず、次の観測で出る。猶予を過ぎたのは失敗の 1 回に数える。"""
    act, state = _dstep(RunState(), Done(Observe(), _dsnap(("q1", "a", "r1", False, False, False))))
    act, state = _dstep(state, Done(act, OK))
    delivered = _dsnap(("q1", "a", "r1", True, False, False))
    act, state = _dstep(state, Done(Observe(), delivered))
    assert act == Sleep(30.0) and state.delivery("q1") == (0, 1)
    act, state = _dstep(state, Done(Observe(), delivered))
    assert act == Deliver("q1", "a", "r1") and state.delivery("q1") == (1, 2)
    act, state = _dstep(state, Done(act, OK))
    assert act == Sleep(30.0) and state.delivery("q1") == (1, 0)


def test_4304_failed_deliveries_open_one_delivery_failed_and_retry_after_it_is_closed():
    pending = _dsnap(("q1", "a", "r1", False, False, False))
    state, reports = RunState(), []
    act, state = _dstep(state, Done(Observe(), pending))
    assert act == Deliver("q1", "a", "r1")
    act, state = _dstep(state, Done(act, {"ok": False, "detail": "no_question: 質問が無い"}))
    # 同じ読み直しでは打ち直さない
    assert act == Sleep(30.0)
    act, state = _dstep(state, Done(Observe(), pending))
    act, state = _dstep(state, Done(act, {"ok": False, "detail": "起動できない"}))
    assert isinstance(act, Report) and (act.lane, act.key, act.kind) == ("a", "q1", run_decide.DELIVERY_FAILED)
    reports.append(act)
    act, state = _dstep(state, Done(act, "request-9"))
    assert act == Sleep(30.0)
    # 知らせが開いている間は返送しない
    act, state = _dstep(state, Done(Observe(), _dsnap(("q1", "a", "r1", False, False, True))))
    assert act == Sleep(30.0)
    # 知らせを閉じた後の観測で返送し直す（回数は戻る）
    act, state = _dstep(state, Done(Observe(), pending))
    assert act == Deliver("q1", "a", "r1") and state.delivery("q1") == (0, 0)
    assert len(reports) == 1


def test_4304_a_request_without_a_lane_row_is_closed_once_it_is_on_the_screen():
    act, state = _dstep(RunState(), Done(Observe(), _dsnap(("q1", "a", "", False, False, False), running=())))
    assert act == Deliver("q1", "a", "")
    act, state = _dstep(state, Done(act, OK))
    act, state = _dstep(state, Done(Observe(), _dsnap(("q1", "a", "", True, False, False), running=())))
    assert act == Deliver("q1", "a", "", close=True)


def test_4304_a_request_without_a_lane_row_opens_delivery_failed_after_the_attempts():
    pending = _dsnap(("q1", "a", "", False, False, False), running=())
    state = RunState()
    for _ in range(DELIVER.deliver_attempts):
        act, state = _dstep(state, Done(Observe(), pending))
        assert act == Deliver("q1", "a", "")
        act, state = _dstep(state, Done(act, {"ok": False, "detail": "画面へ渡す質問が無い。続ける作業が無いので起動し直せない"}))
    assert isinstance(act, Report) and act.kind == run_decide.DELIVERY_FAILED


def test_4304_a_paused_plan_delivers_and_a_stopped_plan_does_not():
    act, _ = _dstep(RunState(), Done(Observe(), _dsnap(("q1", "a", "r1", False, False, False), state="paused")))
    assert act == Deliver("q1", "a", "r1")
    act, _ = _dstep(RunState(), Done(Observe(), _dsnap(("q1", "a", "r1", False, False, False), state="cancelled")))
    assert act == Launch("a", "r1", cancel="s1")


def test_4304_a_stale_delivery_leads_to_reading_the_plan_again_without_counting():
    act, state = _dstep(RunState(), Done(Observe(), _dsnap(("q1", "a", "r1", False, False, False))))
    act, state = _dstep(state, Done(act, {"ok": False, "stale": True, "detail": "閉じていた"}))
    assert act == Observe() and state.delivery("q1") == (0, 0)


def test_4304_a_snapshot_recorded_before_deliveries_existed_is_read_with_none():
    old = {k: v for k, v in _snap().items() if k != "deliveries"}
    assert run_decide.Snapshot.of(old).deliveries == []


def _question(conn, pid, name="a", tool_use_id="t-1"):
    return plan.open_request(conn, pid, {"lane": name, "kind": plan.QUESTION_KIND, "tool_use_id": tool_use_id}, "質問", "workflow")


def _answered_question(conn, pid):
    sid = _start(conn, pid, "a", "r1")
    key = _question(conn, pid)
    plan.answer_request(conn, pid, key, plan.RequestAnswer("A 案", "推奨", "human"))
    return sid, key


def test_4304_a_row_with_an_answered_request_is_delivered_instead_of_launched_to_continue(opened):
    """回答を記録したレーンの作業は `answered` に無く、`deliveries` にある。判断は回答の後の起動でなく返送を出す。"""
    pid = _create(opened, _doc(_decl("a", [[1]])))
    with store.transaction(opened) as conn:
        _sid, key = _answered_question(conn, pid)
        _, rows = lane.read_view(conn, pid)
    snap = _snapshot(opened, pid)
    assert snap["answered"] == [] and snap["deliveries"] == [[key, "a", rows["a"][0].key, False, False, False]]
    act, _, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Deliver(key, "a", rows["a"][0].key)
    # delivery_failed が開いても、回答の後の起動の候補へ戻らない
    with store.transaction(opened) as conn:
        assert run.write_report(conn, pid, Report("a", key, "渡せない", run_decide.DELIVERY_FAILED)) is not None
    snap = _snapshot(opened, pid)
    assert snap["answered"] == [] and snap["deliveries"][0][5] is True and snap["reported"] == [key]


@pytest.fixture
def delivering(opened, progress_url, root, tmp_path, monkeypatch, plugin_entry):
    """返送の耐久ステップを、偽の `ndf relay answer`（`seen["answer"]`）と偽の起動し直し（`seen["replace"]`）で打つ関数。"""
    seen = {"answer": [], "replace": [], "answer_result": OK, "replace_result": {"ok": True, "detail": "起動した"}}

    def to_wrapper(repo, plan_name, lane_name, tool_use_id, line, run=None):
        seen["answer"].append((lane_name, tool_use_id, line))
        return seen["answer_result"]

    def replace(repo, plan_name, lane_name, cwd, first, seat):
        seen["replace"].append((lane_name, first, seat.seated))
        return seen["replace_result"]

    monkeypatch.setattr(run.delivery, "to_wrapper", to_wrapper)
    monkeypatch.setattr(launch, "replace", replace)
    entry = plugin_entry(tmp_path / "cache" / "1.0.0")
    monkeypatch.setattr(launch, "installed_entry", lambda cwd: entry)
    pid = _create(opened, _doc(_decl("a", [[1]])))
    with store.transaction(opened) as conn:
        view, _ = lane.read_plan(conn, pid)
    spec = {"url": progress_url, "root": str(root), "plan_id": pid, "plan": view.name, "repo": REPO, "cwd": str(tmp_path)}

    def step(request, row, close=False):
        return run.deliver.__wrapped__(spec, request, "a", row, close)

    return SimpleNamespace(pid=pid, seen=seen, step=step, entry=entry, spec=spec)


def _request(st, pid, key):
    with store.transaction(st) as conn:
        view, rows = lane.read_view(conn, pid)
    return view.requests[key], rows["a"][0]


def test_4304_a_wrapper_with_the_question_open_gets_the_answer_on_the_screen_and_is_not_relaunched(opened, delivering):
    with store.transaction(opened) as conn:
        sid, key = _answered_question(conn, delivering.pid)
    row = _request(opened, delivering.pid, key)[1].key
    got = delivering.step(key, row)
    assert got["ok"] is True and got["via"] == "screen"
    ((lane_name, tool_use_id, line),) = delivering.seen["answer"]
    assert (lane_name, tool_use_id) == ("a", "t-1") and f"ndf lanes row resumed {sid}" in line
    assert delivering.seen["replace"] == []
    assert not line.startswith("/goal")
    assert _request(opened, delivering.pid, key)[0].delivered == "screen"


def test_4304_a_lane_without_the_question_open_is_relaunched_with_the_answer(opened, delivering):
    delivering.seen["answer_result"] = {"ok": False, "detail": "no_question: 質問が開いていない"}
    with store.transaction(opened) as conn:
        sid, key = _answered_question(conn, delivering.pid)
    row = _request(opened, delivering.pid, key)[1].key
    got = delivering.step(key, row)
    assert got["ok"] is True and got["via"] == "launch"
    ((lane_name, first, seated),) = delivering.seen["replace"]
    assert lane_name == "a" and seated is True and f"ndf lanes row resumed {sid}" in first and "A 案" in first
    assert first.startswith(GOAL_HEAD) and "/goal" not in first[len(GOAL_HEAD) :]
    assert TURN_END in first[: len(GOAL_HEAD)]
    assert _request(opened, delivering.pid, key)[0].delivered == "launch"


def test_4261_a_batched_release_result_relaunches_the_lane_with_the_goal_line(opened, delivering):
    """まとめたリリースの結果は質問への回答ではないので画面へ渡せず、起動し直しの入力が `/goal` コマンドの行で始まる。"""
    with store.transaction(opened) as conn:
        sid = _start(conn, delivering.pid, "a", "r1")
        key = plan.open_request(conn, delivering.pid, {"lane": "a", "kind": "release"}, "リリースしたい", "workflow")
        done = {"result": "released", "version": "10.28.0", "release": "https://github.com/o/r/pull/900", "batch": [key]}
        store.append_latest(conn, delivering.pid, [model.EventDraft("release_recorded", "workflow", key, payload=done)])
    row = _request(opened, delivering.pid, key)[1].key
    got = delivering.step(key, row)
    assert got["ok"] is True and got["via"] == "launch" and delivering.seen["answer"] == []
    ((_, first, _),) = delivering.seen["replace"]
    assert first.startswith(GOAL_HEAD) and "まとめたリリースの結果" in first and f"ndf lanes row resumed {sid}" in first
    # 条件 7（#5350）: 起動し直しの入力の終わりの条件も、ターンを終える文を含む新しい条件である
    assert TURN_END in first[: len(GOAL_HEAD)]


def test_4261_a_relaunch_takes_the_prefix_from_the_chosen_entry_or_does_not_launch(opened, delivering, monkeypatch):
    """自分のバージョンの定義が読めなくても、起動先の導入先の定義から前置きを組む。起動先の名前も読めなければ起動せずに `ok` が偽。"""

    def broken():
        raise identity.IdentityError("消えた")

    monkeypatch.setattr(launch.identity, "load", broken)
    delivering.seen["answer_result"] = {"ok": False, "detail": "no_question: 質問が開いていない"}
    with store.transaction(opened) as conn:
        _sid, key = _answered_question(conn, delivering.pid)
    row = _request(opened, delivering.pid, key)[1].key
    identity.manifest_path(delivering.entry.parent.parent).rename(delivering.entry.parent.parent / "gone.json")
    got = delivering.step(key, row)
    assert got["ok"] is False and delivering.seen["replace"] == []
    (delivering.entry.parent.parent / "gone.json").rename(identity.manifest_path(delivering.entry.parent.parent))
    assert delivering.step(key, row)["ok"] is True
    ((_, first, _),) = delivering.seen["replace"]
    assert first.startswith("/goal /ndf:development-workflow #1 -- ")


def test_4304_an_answer_put_on_the_screen_once_is_redelivered_by_relaunching(opened, delivering):
    """画面へ渡して猶予を過ぎた回答は、もう一度画面へ渡さずに起動し直す。"""
    with store.transaction(opened) as conn:
        _sid, key = _answered_question(conn, delivering.pid)
    row = _request(opened, delivering.pid, key)[1].key
    assert delivering.step(key, row)["via"] == "screen"
    assert delivering.step(key, row)["via"] == "launch"
    assert len(delivering.seen["answer"]) == 1 and len(delivering.seen["replace"]) == 1


def test_4304_an_answer_without_a_lane_row_is_not_relaunched_when_the_screen_refuses(opened, delivering):
    delivering.seen["answer_result"] = {"ok": False, "detail": "not_entered: 入力できなかった"}
    with store.transaction(opened) as conn:
        key = _question(conn, delivering.pid)
        plan.answer_request(conn, delivering.pid, key, plan.RequestAnswer("returned", "戻す", "organizer"))
    got = delivering.step(key, "")
    assert got["ok"] is False and "not_entered" in got["detail"]
    assert delivering.seen["replace"] == [] and _request(opened, delivering.pid, key)[0].delivered is None
    # 閉じる手は、渡した記録が無いので閉じない
    assert delivering.step(key, "", close=True)["closed"] is False


def test_4304_a_failed_relaunch_writes_no_delivered_record(opened, delivering):
    delivering.seen["answer_result"] = {"ok": False, "detail": "no_question: 無い"}
    delivering.seen["replace_result"] = {"ok": False, "detail": "ハブの上限"}
    with store.transaction(opened) as conn:
        _sid, key = _answered_question(conn, delivering.pid)
    row = _request(opened, delivering.pid, key)[1].key
    assert delivering.step(key, row) == {"ok": False, "detail": "ハブの上限"}
    assert _request(opened, delivering.pid, key)[0].delivered is None


def test_4304_the_request_is_closed_only_after_the_lane_marks_it_resumed(opened, delivering):
    with store.transaction(opened) as conn:
        sid, key = _answered_question(conn, delivering.pid)
    row = _request(opened, delivering.pid, key)[1].key
    delivering.step(key, row)
    assert delivering.step(key, row, close=True)["closed"] is False
    assert _request(opened, delivering.pid, key)[0].closed is None
    with store.transaction(opened) as conn:
        lane.record_resumed(conn, sid, "conductor")
    assert delivering.step(key, row, close=True)["closed"] is True
    assert _request(opened, delivering.pid, key)[0].closed is not None
    # 閉じた後の手は写しが古いとして読み直しへ回す
    assert delivering.step(key, row)["stale"] is True


def test_4304_policy_reads_the_delivery_limits_and_the_spec_carries_them(monkeypatch, tmp_path):
    monkeypatch.delenv(run.POLL_ENV, raising=False)
    pol = run.policy()
    assert (pol.deliver_attempts, pol.deliver_grace) == (3, 600.0)
    where = run.Where(tmp_path, "sqlite://", REPO, tmp_path)
    spec = run.spec_of(where, "plan:x", "p", pol)
    assert (spec["deliver_attempts"], spec["deliver_grace"]) == (3, 600.0)
    assert run.spec_of(where, "plan:x", "p", Policy(poll=1.0, attempts=1))["deliver_grace"] is None


# --- 耐久ステップの StoreBusy のリトライ（#5550 の受け入れ条件 6・I6） ------------------------------------------


def _busy() -> store.StoreBusy:
    return store.StoreBusy("書き込みが 30 秒を超えて待った: database is locked")


@durable.workflow
def _launch_flow(spec: dict) -> dict:
    return run.launch_lane(spec, "a", "r1", {})


@durable.workflow
def _deliver_flow(spec: dict, request: str, row: str) -> dict:
    return run._perform(spec, Deliver(request, "a", row)).value


@pytest.fixture
def dbos_session(tmp_path):
    """耐久ワークフローを流す DBOS のセグメント（リトライの間隔はテストの設定で 0 秒）。"""
    root = tmp_path / "dbos"
    with durable.session(root, "test-5550-deliver"):
        yield
    durable.release_store(root)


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

    monkeypatch.setattr(run, "_conn", conn)
    got = durable.start(_launch_flow, "wf-5550-launch", {"repo": REPO, "plan": "p6", "plan_id": "x"})
    assert durable.status("wf-5550-launch") == "SUCCESS"
    assert got["final"] is True and len(opened_count) == 2


def test_5550_a_busy_write_after_delivering_is_not_resent_and_record_delivery_writes_it(opened, delivering, dbos_session, monkeypatch):
    """送った後の書き込みの `StoreBusy` は `unrecorded` として返り、送る関数は 1 回だけ。`record_delivery` が記録を書く（I6）。"""
    with store.transaction(opened) as conn:
        _sid, key = _answered_question(conn, delivering.pid)
    row = _request(opened, delivering.pid, key)[1].key
    real = run.delivery.record_delivered
    failed = []

    def busy_once(conn, plan_id, request, via):
        if not failed:
            failed.append(via)
            raise _busy()
        return real(conn, plan_id, request, via)

    monkeypatch.setattr(run.delivery, "record_delivered", busy_once)
    got = durable.start(_deliver_flow, "wf-5550-deliver", delivering.spec, key, row)
    assert durable.status("wf-5550-deliver") == "SUCCESS"
    assert got["ok"] is True and got["via"] == "screen" and got["unrecorded"] is True
    assert len(delivering.seen["answer"]) == 1 and delivering.seen["replace"] == []
    assert failed == ["screen"]
    assert _request(opened, delivering.pid, key)[0].delivered == "screen"


def test_5550_record_delivery_retries_a_store_busy_and_writes_once(opened, delivering, dbos_session, monkeypatch):
    """`record_delivery` の書き込みの `StoreBusy` はステップのリトライで繰り返し、記録は 1 件だけ書く。"""
    with store.transaction(opened) as conn:
        _sid, key = _answered_question(conn, delivering.pid)
    row = _request(opened, delivering.pid, key)[1].key
    real = run.delivery.record_delivered
    calls = []

    def busy_twice(conn, plan_id, request, via):
        calls.append(via)
        if len(calls) <= 2:
            raise _busy()
        return real(conn, plan_id, request, via)

    monkeypatch.setattr(run.delivery, "record_delivered", busy_twice)
    got = durable.start(_deliver_flow, "wf-5550-record", delivering.spec, key, row)
    assert durable.status("wf-5550-record") == "SUCCESS"
    # 1 回目は `deliver` の中で受け止め、2 回目は `record_delivery` のリトライで流し直して 3 回目で書けた
    assert got["unrecorded"] is True and len(calls) == 3 and len(delivering.seen["answer"]) == 1
    with store.transaction(opened) as conn:
        events = [e for e in store.read_events(conn, delivering.pid) if e.draft.kind == "answer_delivered"]
    assert len(events) == 1


def test_5550_deliver_does_not_send_when_the_lane_already_received_the_answer(opened, delivering):
    """送る前の読みで、対象のリクエストがレーンの受け取りの記録を持てば送らない。"""
    with store.transaction(opened) as conn:
        sid, key = _answered_question(conn, delivering.pid)
        lane.record_resumed(conn, sid, "conductor")
    row = _request(opened, delivering.pid, key)[1].key
    got = delivering.step(key, row)
    assert got["stale"] is True and delivering.seen["answer"] == [] and delivering.seen["replace"] == []


def test_5550_deliver_does_not_send_a_request_that_is_no_longer_a_delivery_target(opened, delivering):
    """`pending` に対象が無い（回答も結果も無い）リクエストは、送らずに `stale` を返す。"""
    with store.transaction(opened) as conn:
        _start(conn, delivering.pid, "a", "r1")
        key = _question(conn, delivering.pid)
    row = _request(opened, delivering.pid, key)[1].key
    got = delivering.step(key, row)
    assert got == {"ok": False, "stale": True, "detail": f"リクエスト {key} は返送の対象でなくなった"}
    assert delivering.seen["answer"] == [] and delivering.seen["replace"] == []


def test_5550_the_planned_steps_retry_store_busy_and_the_release_steps_do_not():
    """決定 3 の表で「付ける」とした 14 個のステップだけが `StoreBusy` でリトライする。"""
    retrying = durable.retrying_names("store_busy")
    planned = {
        "observe", "observe_touches", "launch_lane", "report", "withdraw", "release_touches", "order_overlap", "lift_order",
        "deliver", "record_delivery", "complete", "assign_idle", "give_up_assembly", "give_up_settlement",
    }  # fmt: skip
    assert planned <= retrying
    assert not {"assemble_release", "settle_release"} & retrying
