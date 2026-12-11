"""耐久ワークフローの回答の返送（#4304 の受け入れ条件 2・I1）。

判断（`run_decide`）は DB を使わずに確かめる。写しと耐久ステップ `run.deliver` は `opened`（SQLite と PostgreSQL）で確かめ、
`ndf relay answer` と起動し直しは差し替える。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ndf import identity
from ndf.core import durable
from ndf.core.actors import TURN_END
from ndf.progress import lane, model, plan, store
from ndf.progress.lane import launch
from ndf.progress.plan import leave_probe, run, run_decide, run_leave, run_standby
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
    # 渡した後、受け取った記録が無い間（猶予の内）は実行し直さない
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
    # 同じ読み直しでは実行し直さない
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

    def to_wrapper(wrapper, tool_use_id, line, run=None, require_cache=False):
        seen["answer"].append((wrapper, tool_use_id, line))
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

    return SimpleNamespace(pid=pid, seen=seen, step=step, plan_name=view.name, entry=entry, spec=spec)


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
    ((wrapper, tool_use_id, line),) = delivering.seen["answer"]
    assert (wrapper, tool_use_id) == (
        launch.wrapper_name(REPO, delivering.plan_name, "a"),
        "t-1",
    ) and f"ndf lanes row resumed {sid}" in line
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
def _deliver_flow(spec: dict, request: str, row: str) -> dict:
    return run._perform(spec, Deliver(request, "a", row)).value


def test_5550_a_busy_write_after_delivering_is_not_resent_and_record_delivery_writes_it_once(opened, delivering, dbos_session, monkeypatch):
    """送った後の書き込みの `StoreBusy` は `unrecorded` として返り、送る関数は 1 回だけで起動し直さない。`record_delivery` の書き込みの
    `StoreBusy` はステップのリトライで繰り返し、記録は 1 件だけ書く（I6）。"""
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
    got = durable.start(_deliver_flow, "wf-5550-deliver", delivering.spec, key, row)
    assert durable.status("wf-5550-deliver") == "SUCCESS"
    assert got["ok"] is True and got["via"] == "screen" and got["unrecorded"] is True
    # 1 回目は `deliver` の中で受け止め、2 回目は `record_delivery` のリトライで流し直して 3 回目で書けた
    assert calls == ["screen"] * 3
    assert len(delivering.seen["answer"]) == 1 and delivering.seen["replace"] == []
    assert _request(opened, delivering.pid, key)[0].delivered == "screen"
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


# --- 待機を出る手 leave_standby（#5151 の受け入れ条件 5・9・10） -------------------------------------------------------


def _gate(conn, pid, tool_use_id):
    """承認ゲートの質問を開いて回答を記録し、リクエストのキーを返す。"""
    key = plan.open_request(
        conn, pid, {"lane": "a", "kind": plan.QUESTION_KIND, "source": "ndf-gate:1", "tool_use_id": tool_use_id}, "承認", "workflow"
    )
    plan.answer_request(conn, pid, key, plan.RequestAnswer("A 案", "推奨", "human"))
    return key


def _events(st, pid, kind):
    with store.transaction(st) as conn:
        return [e.draft.payload for e in store.read_events(conn, pid) if e.draft.kind == kind]


@pytest.fixture
def leaving(opened, progress_url, root, tmp_path, monkeypatch):
    """`leave_standby` を、偽の `ndf relay answer`・起動・ラッパーの状態で打つ。承認 1 件（`t-1`）を回答済みの実行中のレーン a。
    2 件目（`t-2`）は `add_second` で開いて回答する（予約は覆われていない待ちのすべてを覆うときだけ書く）。"""
    seen = {"answer": [], "replace": [], "admitted": 0, "withdraw": [], "answer_result": OK, "replace_results": []}
    probe = {"alive": False, "child": None, "request": None, "attempt": None, "entered": set(), "hub": False, "withdraw": "withdrawn"}

    def to_wrapper(wrapper, tool_use_id, line, run=None, require_cache=False):
        seen["answer"].append((tool_use_id, require_cache))
        return seen["answer_result"]

    def replace(repo, plan_name, lane_name, cwd, first, seat):
        seen["replace"].append(seat)
        return seen["replace_results"].pop(0) if seen["replace_results"] else {"ok": True, "detail": "起動した"}

    def withdraw(wrapper, tool_use_id, attempt, run=None):
        seen["withdraw"].append(attempt)
        return probe["withdraw"]

    real = run.machine.admitted
    monkeypatch.setattr(run.machine, "admitted", lambda *a, **k: (seen.__setitem__("admitted", seen["admitted"] + 1), real(*a, **k))[1])
    monkeypatch.setattr(run.delivery, "to_wrapper", to_wrapper)
    monkeypatch.setattr(run.delivery, "withdraw_attempt", withdraw)
    monkeypatch.setattr(launch, "replace", replace)
    monkeypatch.setattr(launch, "installed_entry", lambda cwd: tmp_path / "bin" / "ndf")
    fake = leave_probe.Probe(
        lambda wrapper: probe["alive"],
        lambda wrapper: None if probe["child"] is None else leave_probe.WrapperState(*probe["child"]),
        lambda wrapper: probe["request"],
        lambda wrapper, tuid, attempt: probe["attempt"],
        lambda wrapper, tuid: tuid in probe["entered"],
        lambda wrapper: probe["hub"],
        lambda wrapper, state: False,
    )
    monkeypatch.setattr(leave_probe, "_installed", [fake])
    pid = _create(opened, _doc(_decl("a", [[1]])))
    with store.transaction(opened) as conn:
        sid = _start(conn, pid, "a", "r1")
        first = _gate(conn, pid, "t-1")
        view, _ = lane.read_plan(conn, pid)
    spec = {"url": progress_url, "root": str(root), "plan_id": pid, "plan": view.name, "repo": REPO, "cwd": str(tmp_path)}

    def leave(keys=None, **extra):
        keys = keys or (first,)
        body = {"lane": "a", "row": "r1", "sprint": sid, "seq": 7, "covers": tuple(("approval", k) for k in keys), "requests": tuple(keys)}
        return run_decide.Leave(**{**body, **extra})

    def step(act):
        import dataclasses

        return run.leave_standby.__wrapped__(spec, dataclasses.asdict(act))

    out = SimpleNamespace(pid=pid, sid=sid, first=first, second=None, seen=seen, probe=probe, leave=leave, step=step, spec=spec)

    def add_second():
        with store.transaction(opened) as conn:
            out.second = _gate(conn, pid, "t-2")
        return out.second

    out.add_second = add_second
    return out


def test_5151_leave_reserves_then_puts_the_answer_on_the_screen_and_records_it_once_entered(opened, leaving):
    act = leaving.leave(route="deliver")
    got = leaving.step(act)
    assert got["ok"] is True and got["sent"] is True and got["received"] == [leaving.first]
    assert leaving.seen["answer"] == [("t-1", True)] and leaving.seen["replace"] == [] and leaving.seen["admitted"] == 1
    (left,) = _events(opened, leaving.pid, "standby_left")
    assert left["act"] == act.key and left["covers"] == [{"reason": "approval", "key": leaving.first}]
    assert _events(opened, leaving.pid, "answer_delivered") == [{"via": "screen"}]
    assert _events(opened, leaving.pid, "standby_returned") == []


def test_5151_a_settled_refusal_continues_on_the_same_reservation_without_recording_a_receipt(opened, leaving):
    leaving.seen["answer_result"] = {"ok": False, "detail": "cache_expired: 失効", "settled": True, "cause": "cache_expired"}
    act = leaving.leave(route="deliver")
    got = leaving.step(act)
    assert got["ok"] is True and got["launched"] is True and got["sent"] is True
    assert len(leaving.seen["replace"]) == 1 and len(_events(opened, leaving.pid, "standby_left")) == 1
    # 起動の成功は受領の証拠にしない。起動を頼む前に launching を書く
    assert _events(opened, leaving.pid, "answer_delivered") == []
    (tried,) = _events(opened, leaving.pid, "standby_tried")
    assert tried["outcome"] == "launching" and tried["act"] == act.key and got["tried"] > 0
    assert _events(opened, leaving.pid, "standby_returned") == []


def test_5151_a_pending_attempt_that_cannot_be_withdrawn_keeps_the_reservation_and_does_not_launch(opened, leaving):
    leaving.seen["answer_result"] = {"ok": False, "detail": "pending", "pending": True, "attempt": "k1"}
    leaving.probe["withdraw"] = "taken"
    got = leaving.step(leaving.leave(route="deliver"))
    assert got["waiting"] == {"reason": "in-flight"} and got["sent"] is True and leaving.seen["replace"] == []
    (tried,) = _events(opened, leaving.pid, "standby_tried")
    assert (tried["outcome"], tried["attempt"]) == ("pending", "k1")
    assert _events(opened, leaving.pid, "standby_returned") == []
    # 取り下げられれば続きの起動へ進む
    leaving.probe["withdraw"] = "withdrawn"
    again = leaving.step(leaving.leave(route="deliver", reserved=leaving.leave(route="deliver").key))
    assert again["launched"] is True


def test_5151_no_seat_retry_reuses_the_counted_seats_and_does_not_admit_again(leaving):
    leaving.seen["replace_results"] = [{"ok": False, "no_seat": True, "detail": "席が無い"}]
    got = leaving.step(leaving.leave())
    assert got["ok"] is True and got["no_seat"] is True and leaving.seen["admitted"] == 1
    first, second = leaving.seen["replace"]
    assert (first.seated, second.seated) == (True, False) and (first.held, first.standby) == (second.held, second.standby)


def test_5151_the_last_failed_attempt_returns_only_the_unreceived_keys(opened, leaving):
    leaving.add_second()
    leaving.seen["replace_results"] = [{"ok": False, "detail": "ハブの断り"}]
    got = leaving.step(leaving.leave((leaving.first, leaving.second), left=1))
    assert got["ok"] is False and got["sent"] is True
    (back,) = _events(opened, leaving.pid, "standby_returned")
    assert back["cause"] == "spent" and {c["key"] for c in back["covers"]} == {leaving.first, leaving.second}


def test_5151_a_failed_attempt_with_attempts_left_keeps_the_reservation(opened, leaving):
    leaving.seen["replace_results"] = [{"ok": False, "detail": "ハブの断り"}]
    got = leaving.step(leaving.leave(left=2))
    assert got["ok"] is False and _events(opened, leaving.pid, "standby_returned") == []


def test_5151_an_admission_wait_writes_no_reservation(opened, leaving, monkeypatch):
    monkeypatch.setattr(run.machine, "admitted", lambda *a, **k: run.machine.waiting(run.machine.RULE, None, 3))
    got = leaving.step(leaving.leave())
    assert got["waiting"]["reason"] == run.machine.RULE and got["sent"] is False
    assert _events(opened, leaving.pid, "standby_left") == []


def _reserved(opened, leaving, keys=None, **extra):
    """予約だけを書いた状態（`_reserve` の直後に途切れた計画）の `Leave`（`reserved` が立つ）。"""
    act = leaving.leave(keys, **extra)
    with store.transaction(opened) as conn:
        assert run_leave._reserve(conn, leaving.pid, act, "w") is True
    return leaving.leave(keys, reserved=act.key, **extra)


def test_5151_a_reservation_cut_off_right_after_it_is_written_is_resumed_on_the_same_reservation(opened, leaving):
    act = _reserved(opened, leaving, route="deliver")
    snap = _snapshot(opened, leaving.pid)
    (item,) = snap["standby"]
    assert item["reserved"] == act.key and item["covers"] == [["approval", leaving.first]] and item["requests"] == [leaving.first]
    assert item["route"] == "deliver" and snap["waiting"] == []
    got = leaving.step(act)
    assert got["ok"] is True and got["received"] == [leaving.first] and len(_events(opened, leaving.pid, "standby_left")) == 1
    assert leaving.seen["admitted"] == 0


def test_5151_a_launch_that_succeeded_but_was_never_received_is_retried_and_counted_once(opened, leaving):
    act = _reserved(opened, leaving, left=2)
    first = leaving.step(act)
    assert len(leaving.seen["replace"]) == 1
    # 子が受領せずに終わった（受領の記録も生きた子も無い）: 失敗に 1 回数えて、残りの 1 回で再実行する
    got = leaving.step(act)
    assert got["unreceived"] > 0 and got["unreceived"] == first["tried"] and got["launched"] is True and len(leaving.seen["replace"]) == 2


def test_5151_an_attempt_already_counted_by_the_decision_is_not_counted_again(opened, leaving):
    act = _reserved(opened, leaving, left=1)
    first = leaving.step(act)
    # 判断が同じ試行を失敗に数え済み（`counted`）なら、残りが 1 回でも打つ
    counted = leaving.leave(reserved=act.key, left=1, counted=first["tried"])
    got = leaving.step(counted)
    assert got["launched"] is True and len(leaving.seen["replace"]) == 2 and _events(opened, leaving.pid, "standby_returned") == []


def test_5151_an_unreceived_launch_with_one_attempt_left_returns_the_reservation_without_launching(opened, leaving):
    act = _reserved(opened, leaving, left=1)
    leaving.step(act)
    sent = len(leaving.seen["replace"])
    got = leaving.step(act)
    assert got["ok"] is False and got["sent"] is False and got["unreceived"] > 0 and len(leaving.seen["replace"]) == sent
    (back,) = _events(opened, leaving.pid, "standby_returned")
    assert back["cause"] == "spent"


def test_5151_a_partial_receipt_returns_only_the_unreceived_key(opened, leaving):
    leaving.add_second()
    act = _reserved(opened, leaving, (leaving.first, leaving.second))
    with store.transaction(opened) as conn:
        lane.record_resumed(conn, leaving.sid, "conductor", act.key, [leaving.first])
    got = leaving.step(act)
    assert got["partial"] is True and leaving.seen["replace"] == [] and leaving.seen["answer"] == []
    (back,) = _events(opened, leaving.pid, "standby_returned")
    assert back["cause"] == "partial" and back["covers"] == [{"reason": "approval", "key": leaving.second}]
    # 受領した承認には、予約の `act` を持つ `row_resumed` を証拠に渡した記録を補う（r1-5）
    assert _events(opened, leaving.pid, "answer_delivered") == [{"via": "reconcile"}]


def test_5151_a_full_receipt_by_the_resumed_of_the_reservation_records_the_delivery(opened, leaving):
    act = _reserved(opened, leaving)
    with store.transaction(opened) as conn:
        lane.record_resumed(conn, leaving.sid, "conductor", act.key, [leaving.first])
    got = leaving.step(act)
    assert got["ok"] is True and got["sent"] is False and leaving.seen["replace"] == []
    assert _events(opened, leaving.pid, "answer_delivered") == [{"via": "reconcile"}]


def test_5151_an_entered_answer_is_recorded_by_reconcile_and_not_sent_again(opened, leaving):
    act = _reserved(opened, leaving, route="deliver")
    leaving.probe["entered"] = {"t-1"}
    got = leaving.step(act)
    assert got["ok"] is True and got["sent"] is False and leaving.seen["answer"] == [] and leaving.seen["replace"] == []
    assert _events(opened, leaving.pid, "answer_delivered") == [{"via": "reconcile"}]


def test_5151_a_running_wrapper_with_an_open_answer_request_is_in_flight_and_nothing_is_sent(opened, leaving):
    act = _reserved(opened, leaving, route="deliver")
    leaving.probe.update(alive=True, request={"tool_use_id": "t-1", "line": "x"})
    got = leaving.step(act)
    assert got["waiting"] == {"reason": "in-flight"} and got["sent"] is False and leaving.seen["replace"] == []


def test_5151_a_child_that_was_already_there_at_the_reservation_is_not_in_flight(opened, leaving):
    leaving.probe.update(alive=True, child=(10, 11))
    with store.transaction(opened) as conn:
        act = leaving.leave()
        assert run_leave._reserve(conn, leaving.pid, act, "w") is True
    act = leaving.leave(reserved=act.key)
    got = leaving.step(act)
    assert got["launched"] is True and len(leaving.seen["replace"]) == 1
    # 予約の後に別の子が起動していれば処理中
    leaving.probe.update(alive=True, child=(10, 12))
    again = leaving.step(act)
    assert again["waiting"] == {"reason": "in-flight"} and len(leaving.seen["replace"]) == 1


def test_5151_a_late_settled_pending_attempt_continues_with_the_launch_only(opened, leaving):
    leaving.seen["answer_result"] = {"ok": False, "detail": "pending", "pending": True, "attempt": "k1"}
    leaving.probe["withdraw"] = "taken"
    act = _reserved(opened, leaving, route="deliver")
    leaving.step(act)
    assert leaving.seen["replace"] == []
    leaving.probe["attempt"] = "cache-expired"
    sent = len(leaving.seen["answer"])
    got = leaving.step(act)
    assert got["launched"] is True and len(leaving.seen["answer"]) == sent


def test_5151_the_snapshot_keeps_a_lane_with_an_unresolved_wait_out_of_standby(opened, leaving):
    with store.transaction(opened) as conn:
        plan.open_request(
            conn, leaving.pid, {"lane": "a", "kind": plan.QUESTION_KIND, "source": "ndf-gate:1", "tool_use_id": "t-3"}, "承認", "workflow"
        )
    snap = _snapshot(opened, leaving.pid)
    assert snap["standby"] == [] and snap["waiting"] == [leaving.sid]


def test_5151_a_reservation_is_not_written_when_an_unanswered_approval_opened_after_the_snapshot(opened, leaving):
    # 写しを読んだ後に未回答の承認が開いた: 前のキーが解けたままでも予約しない（r1-2）
    with store.transaction(opened) as conn:
        plan.open_request(
            conn, leaving.pid, {"lane": "a", "kind": plan.QUESTION_KIND, "source": "ndf-gate:1", "tool_use_id": "t-3"}, "承認", "workflow"
        )
    got = leaving.step(leaving.leave(route="deliver"))
    assert got["stale"] is True and got["sent"] is False and leaving.seen["answer"] == [] and leaving.seen["replace"] == []
    assert _events(opened, leaving.pid, "standby_left") == []


def test_5151_a_reservation_must_cover_every_released_wait(opened, leaving):
    leaving.add_second()
    with store.transaction(opened) as conn:
        assert run_leave._reserve(conn, leaving.pid, leaving.leave(), "w") is False
        assert run_leave._reserve(conn, leaving.pid, leaving.leave((leaving.first, leaving.second)), "w") is True


def test_5151_an_attempt_the_wrapper_took_but_has_not_settled_is_in_flight(opened, leaving, monkeypatch, tmp_path):
    # 実際のラッパーの記録: 状態（`wrapper.json`）の `taking` に質問と試行の ID を書き、試行の記録へ `taken` を書き、`answer.json` を消し、
    # 同じプロセスのまま子を起動し直す。起動し直した子の `child_pid` を状態に書くまでは、要求も子の違いも見えない。
    # 予約の後に返送の結果を耐久ステップへ残す前に途切れても、同じ回答をもう一度送らない（r1-3）
    import dataclasses

    from ndf.domains.relay import leave_probe as relay_probe
    from ndf.domains.relay import registry, signals_attempts

    directory = tmp_path / "wrapper"
    directory.mkdir()
    monkeypatch.setattr(relay_probe, "wrapper_directory", lambda wrapper: directory)
    real = dataclasses.replace(relay_probe.PROBE, alive=lambda wrapper: True, hub_pending=lambda w: False)
    monkeypatch.setattr(leave_probe, "_installed", [real])
    registry.write_state(directory, {"pid": 10, registry.CHILD_PID: None, registry.TAKING: None})  # 予約のときの状態
    act = _reserved(opened, leaving, route="deliver")
    attempt = "0123456789abcdef0123456789abcdef"
    registry.write_state(directory, {"pid": 10, registry.CHILD_PID: None, registry.TAKING: {"tool_use_id": "t-1", "attempt": attempt}})
    signals_attempts.write_attempt(directory, "t-1", attempt, "taken")
    got = leaving.step(act)
    assert got["waiting"] == {"reason": "in-flight"} and leaving.seen["answer"] == [] and leaving.seen["replace"] == []
    # ラッパーが結果 `entered` を書けば受領として記録し、何も打たない
    signals_attempts.write_answer_result(directory, "t-1", "entered", "", attempt)
    done = leaving.step(act)
    assert done["ok"] is True and done["sent"] is False and leaving.seen["answer"] == [] and leaving.seen["replace"] == []
    assert _events(opened, leaving.pid, "answer_delivered") == [{"via": "reconcile"}]


def test_5151_a_pending_attempt_that_entered_during_the_check_is_recorded_and_not_relaunched(opened, leaving):
    # 先の受領の確かめ（質問ごとの最新の結果）の後に、同じ試行の結果が `entered` になった（r1-4）
    leaving.seen["answer_result"] = {"ok": False, "detail": "pending", "pending": True, "attempt": "k1"}
    leaving.probe["withdraw"] = "taken"
    act = _reserved(opened, leaving, route="deliver")
    leaving.step(act)
    # ラッパーは試行の SSOT を先に書く。質問ごとの最新の結果（`answer-result.json`）はまだ入力済みでなくても受領とする（r2-1）
    leaving.probe["attempt"] = "entered"
    assert leaving.probe["entered"] == set()
    got = leaving.step(act)
    assert got["ok"] is True and got["sent"] is False and leaving.seen["replace"] == []
    assert _events(opened, leaving.pid, "answer_delivered") == [{"via": "reconcile"}]


def test_5151_an_inherited_reservation_of_a_stopped_plan_sends_nothing(opened, leaving):
    # 予約を引き継ぐ途中で計画が中止された: 返送も続きの起動も打たない（r1-6）
    deliver_act = _reserved(opened, leaving, route="deliver")
    with store.transaction(opened) as conn:
        plan.stop_plan(conn, leaving.pid, "中止")
    assert leaving.step(deliver_act)["stale"] is True
    assert leaving.step(leaving.leave(reserved=deliver_act.key))["stale"] is True
    assert leaving.seen["answer"] == [] and leaving.seen["replace"] == [] and _events(opened, leaving.pid, "standby_tried") == []


def test_5151_the_answer_is_sent_outside_the_machine_admission_lock(leaving, monkeypatch):
    # 返送の結果を待つ間は、マシンの起動の排他を持たない（r1-7）
    held = []

    def to_wrapper(wrapper, tool_use_id, line, run=None, require_cache=False):
        held.append(run_leave.machine.lock_free())
        return OK

    monkeypatch.setattr(run.delivery, "to_wrapper", to_wrapper)
    got = leaving.step(leaving.leave(route="deliver"))
    assert got["ok"] is True and held == [True] and leaving.seen["admitted"] == 1


def test_5151_a_new_approval_opened_after_the_reservation_returns_it_instead_of_launching(opened, leaving):
    # 予約と起動が別の排他になったので、起動の直前に覆われていない待ちを確かめる（r2-3）
    act = _reserved(opened, leaving)
    with store.transaction(opened) as conn:
        plan.open_request(
            conn, leaving.pid, {"lane": "a", "kind": plan.QUESTION_KIND, "source": "ndf-gate:1", "tool_use_id": "t-3"}, "承認", "workflow"
        )
    got = leaving.step(act)
    assert got["stale"] is True and got["sent"] is False and leaving.seen["replace"] == []
    (back,) = _events(opened, leaving.pid, "standby_returned")
    assert back["cause"] == "new_wait" and back["covers"] == [{"reason": "approval", "key": leaving.first}]


def test_5151_a_new_launch_only_leave_counts_the_machine_once(leaving, monkeypatch):
    # 返送を挟まない新しい続きの起動は、予約を書いた admitted の数え上げのまま起動する（r2-4）
    listed = []
    monkeypatch.setattr(launch, "wrappers", lambda run=None, activity=False: listed.append(1))
    recounted = []
    monkeypatch.setattr(run_leave.machine, "recounted", lambda *a, **k: recounted.append(1) or {"ok": False})
    got = leaving.step(leaving.leave())
    assert got["launched"] is True and leaving.seen["admitted"] == 1 and len(listed) == 1 and recounted == []


# --- 待機レーンの返送を待機を出る手へ回す（#5151 の Task 14。受け入れ条件 3・9） ---------------------------------


def _standby_snap(deliveries, standby=(), waiting=(), running=(("b", "r1", "sb"),)):
    snap = run_decide.snapshot("running", False, [], [list(r) for r in running])
    snap = run_decide.with_halts(run_decide.with_stalls(snap, []), [])
    snap = run_decide.with_progress(snap, deliveries, [])
    item = {"lane": "b", "row": "r1", "sid": "sb", "seq": 4, "covers": [["approval", "q1"]], "requests": ["q1"], "reserved": None}
    standby_items = [{**item, "spent": [], "vanished": False, "route": "launch"}] if standby else []
    return run_decide.with_standby(snap, standby_items, list(waiting))


def test_5151_a_standby_lane_gets_a_leave_and_no_delivery_while_the_close_of_an_answered_request_stays():
    """待機レーンの回答は返送せず待機を出る手が引き取る。レーンが受け取った（`resumed`）リクエストを閉じる手は今のまま作る。"""
    sending = [["q1", "b", "r1", False, False, False]]
    act, _, _ = _step(RunState(), Done(Observe(), _standby_snap(sending, standby=True)))
    assert isinstance(act, run_decide.Leave) and not isinstance(act, Deliver)
    closing = [["q1", "b", "r1", True, True, False]]
    act, _, _ = _step(RunState(), Done(Observe(), _standby_snap(closing, standby=True)))
    assert act == Deliver("q1", "b", "r1", close=True)


def test_5151_a_standby_lane_with_a_wait_left_is_not_delivered_to_either():
    """待ちが残る待機レーン（`waiting`）への返送は作らない。待機のままで、待ちが解けるまで何も打たない。"""
    sending = [["q1", "b", "r1", False, False, False]]
    act, _, _ = _step(RunState(), Done(Observe(), _standby_snap(sending, waiting=["sb"])))
    assert act == Sleep(30.0)
    act, _, _ = _step(RunState(), Done(Observe(), _standby_snap(sending)))
    assert act == Deliver("q1", "b", "r1")


def test_5151_the_lane_waiting_for_a_phase_goes_out_of_the_count_and_comes_back_as_a_leave_when_the_wait_resolves(opened):
    """受け入れ条件 3: a が実装を進め、b が a を待つ待機レーンなら、数えるレーンは a だけで、待ちが解ければ判断が b の待機を出る手を出す。"""
    from ndf.progress.lane import machine
    from plan_rows import run_sprint

    with store.transaction(opened) as conn:
        pid = plan.create_plan(
            conn, REPO, _doc(_decl("a", [[1]]), _decl("b", [[2]], after=("a",)), _decl("c", [[3]], touches=("src/c",))), True
        )
    a = run_sprint(opened, pid, "a", "r1", "sa", outcome=None)
    b = run_sprint(opened, pid, "b", "r1", "sb", outcome=None)
    with store.transaction(opened) as conn:
        lane.hold_phases(conn, b, [lane.HoldItem("実装", "implement", ("a",))])
        view, rows = lane.read_view(conn, pid)
    own = machine.lanes_of(view, rows)
    assert [name for name, _ in own.standby] == [launch.view_wrapper(view, "b")]
    assert machine.count([own], {}, "").total == 1
    snap = run.snapshot_of(view, rows)
    assert run_decide.Snapshot.of(snap).waiting == [b] and run_decide.Snapshot.of(snap).standby == []
    with store.transaction(opened) as conn:
        lane.end_row(conn, a, "completed", "workflow")
        view, rows = lane.read_view(conn, pid)
    snap = run_decide.Snapshot.of(run.snapshot_of(view, rows))
    assert snap.waiting == [] and [(i["lane"], i["sid"]) for i in snap.standby] == [("b", b)]
    act, _, _ = _step(RunState(), Done(Observe(), run.snapshot_of(view, rows)))
    assert isinstance(act, run_decide.Leave) and (act.lane, act.sprint) == ("b", b)


# --- 画面へ返送した後に row_resumed の無いまま消えたラッパー（#5151 の r2-4・r2-5） ----------------------------------------


def _vanished_targets(opened, pid):
    """ラッパーの一覧を読めて、どのラッパーも動いていない写しの待機を出る手の対象。"""
    found = SimpleNamespace(wrappers=lambda: {}, wrapper_name=lambda name: f"w-{name}")
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, pid)
    return run_standby.leave_targets(view, rows, found)[0]


def _leave_of(item, **extra):
    """写しの 1 件から判断と同じ形の `Leave` を作る（`run_decide._leave_acts` と同じ組み立て）。"""
    import dataclasses

    fields = {f.name: run_decide.tupled(item[f.name]) for f in dataclasses.fields(run_decide.Leave) if f.name in item}
    return run_decide.Leave(sprint=item["sid"], **{**fields, **extra})


def _screen_answered_then_vanished(opened, leaving):
    """画面へ返送して `answer_delivered` を書いた後、`row_resumed` の無いままラッパーが消えた予約を戻す。戻した後の写しの 1 件を返す。"""
    act = leaving.leave(route="deliver")
    assert leaving.step(act)["received"] == [leaving.first]
    (held,) = _vanished_targets(opened, leaving.pid)
    assert held["reserved"] == act.key and held["route"] == "launch"
    got = leaving.step(_leave_of(held))
    assert got["ok"] is True and got["sent"] is False and leaving.seen["replace"] == []
    (back,) = _events(opened, leaving.pid, "standby_returned")
    assert back["cause"] == "vanished" and back["act"] == act.key and back["covers"] == [{"reason": "approval", "key": leaving.first}]
    (item,) = _snapshot(opened, leaving.pid)["standby"]
    assert item["reserved"] is None and item["route"] == "launch" and _leave_of(item).key != act.key
    return item


def test_5151_a_screen_answer_whose_wrapper_vanished_before_resumed_is_returned_and_recovered_by_a_launch(opened, leaving):
    _screen_answered_then_vanished(opened, leaving)
    # ラッパーの一覧を読めて動いていない写しから作る（判断が組み立てる `Leave` と同じ `vanished`）
    (item,) = _vanished_targets(opened, leaving.pid)
    assert item["reserved"] is None and item["vanished"] is True
    again = _leave_of(item)
    got = leaving.step(again)
    assert got["launched"] is True and len(leaving.seen["replace"]) == 1 and leaving.seen["admitted"] == 2
    # 消えたラッパーの回復は、ハブが処理する時に利用者が手で戻した conductor を置き換えない（#5151 の r8-2）
    assert leaving.seen["replace"][0].absent is True
    assert [e["act"] for e in _events(opened, leaving.pid, "standby_left")][-1] == again.key
    with store.transaction(opened) as conn:
        lane.record_resumed(conn, leaving.sid, "conductor", again.key, [leaving.first])
        assert run.delivery.close_delivered(conn, leaving.pid, leaving.first) is True
    assert _vanished_targets(opened, leaving.pid) == []


def test_5151_a_recovery_whose_attempts_run_out_returns_the_seat_and_reports(opened, leaving):
    _screen_answered_then_vanished(opened, leaving)
    policy = Policy(poll=30.0, attempts=1)
    nxt = run_decide.decide(policy, RunState(), Done(Observe(), _snapshot(opened, leaving.pid)))
    assert isinstance(nxt.act, run_decide.Leave) and nxt.act.left == 1 and nxt.act.route == "launch"
    leaving.seen["replace_results"] = [{"ok": False, "detail": "ハブの断り"}]
    got = leaving.step(nxt.act)
    assert got["ok"] is False and got["sent"] is True
    spent = _events(opened, leaving.pid, "standby_returned")[-1]
    assert spent["cause"] == "spent" and spent["act"] == nxt.act.key
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, leaving.pid)
    assert lane.waits.standby_of(view, rows, "a").waits == (lane.Wait("approval", leaving.first),)
    after = run_decide.decide(policy, nxt.state, Done(nxt.act, got))
    assert [(u.kind, u.key) for u in after.state.unreported] == [("launch_failed", nxt.act.key)]


def test_5151_an_answer_delivered_before_the_reservation_is_not_a_receipt(opened, leaving):
    with store.transaction(opened) as conn:
        run.delivery.record_delivered(conn, leaving.pid, leaving.first, run.delivery.VIA_SCREEN)
    act = _reserved(opened, leaving)
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, leaving.pid)
    assert lane.waits.standby_of(view, rows, "a").reserved.act == act.key
    got = leaving.step(act)
    assert got["launched"] is True and len(leaving.seen["replace"]) == 1 and leaving.seen["replace"][0].absent is False


def test_5151_a_resumed_with_the_act_of_the_reservation_is_a_receipt_and_no_leave_is_made(opened, leaving):
    act = leaving.leave(route="deliver")
    leaving.step(act)
    with store.transaction(opened) as conn:
        lane.record_resumed(conn, leaving.sid, "conductor", act.key, [leaving.first])
        view, rows = lane.read_view(conn, leaving.pid)
    assert lane.waits.standby_of(view, rows, "a").reserved is None
    assert _vanished_targets(opened, leaving.pid) == []
    got = leaving.step(leaving.leave(route="deliver", reserved=act.key))
    assert got["ok"] is True and got["sent"] is False and len(leaving.seen["answer"]) == 1 and leaving.seen["replace"] == []
    assert _events(opened, leaving.pid, "standby_returned") == []


# --- 待機を出る続きの起動の席（cross-refactoring I-001 の前に現状を固定する） -------------------------------------------------


@pytest.mark.parametrize("vanished", [False, True])
def test_i001_leave_launch_without_a_seat_keeps_the_entry_and_absent_on_both_tries(leaving, tmp_path, vanished):
    """待機を出る続きの起動は、席の指定付きの 1 回目と席を外した実行し直しに、同じ席の値・導入先と `absent`（`vanished`）を渡す。"""
    leaving.seen["replace_results"] = [{"ok": False, "no_seat": True, "detail": "席が無い"}]
    got = leaving.step(leaving.leave(vanished=vanished))
    assert got["no_seat"] is True and got["sent"] is True and got["launched"] is True
    first, again = leaving.seen["replace"]
    assert first.seat == again.seat and first.seat.endswith(":r1")
    assert first.entry == again.entry == tmp_path / "bin" / "ndf"
    assert first.absent is again.absent is vanished


def test_i001_leave_launch_whose_retry_fails_is_sent_but_not_launched(leaving):
    """席の無い実行し直しも失敗すれば、起動は打った（`sent`）が起動できていない（`launched` が偽）で、`no_seat` を付けて返す。"""
    leaving.seen["replace_results"] = [{"ok": False, "no_seat": True, "detail": "席が無い"}, {"ok": False, "detail": "失敗"}]
    got = leaving.step(leaving.leave())
    assert got["ok"] is False and got["no_seat"] is True and got["sent"] is True and got["launched"] is False
    assert [s.seated for s in leaving.seen["replace"]] == [True, False] and leaving.seen["admitted"] == 1


def test_i001_leave_launch_that_fails_for_another_reason_is_not_retried(leaving):
    """席以外の理由で断られた待機を出る続きの起動は、実行し直さずに返す。"""
    leaving.seen["replace_results"] = [{"ok": False, "detail": "別の失敗"}]
    got = leaving.step(leaving.leave())
    assert got["ok"] is False and "no_seat" not in got and got["sent"] is True and got["launched"] is False
    assert len(leaving.seen["replace"]) == 1
