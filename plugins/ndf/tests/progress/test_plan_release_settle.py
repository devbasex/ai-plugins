"""まとめたリリースの承認の後（#4304 の詳細設計の「まとめたリリースの組み立て」）: 手 `Settle`・`advance_settle`・リリース記録の読み。

git・GitHub・workflow の呼び出しは `Ports` で差し替える。
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace

import pytest
from plan_decls import REPO
from release_fakes import (
    OWN_RUN,
    POLICY,
    PRESENTED,
    STEPS,
    VALUES,
    BUMP,
    FakeReleasePorts,
    assembled,
    close_request,
    decide_release,
    open_request,
    place,
    read_plan,
    ready_to_ask,
    release_request,
    snapshot_with_release,
)

from ndf.progress import lane, plan, store
from ndf.progress.gate import release as release_gate
from ndf.progress.plan import RELEASE_KIND
from ndf.progress.plan import release_assemble as ra
from ndf.progress.plan import release_settle as rs
from ndf.progress.plan import release_ports, run, run_assemble, run_decide
from ndf.progress.plan.run_decide import Done, Observe


@pytest.fixture
def where(progress_url, root, opened):
    return place(progress_url, root, opened)


# --- 手 Settle（判断。純粋） ---------------------------------------------------------------------------


def _answered_release(phase="answered"):
    return {"phase": phase, "batch": ["request-1"], "ready": "request-2"}


@pytest.mark.parametrize("now", ["answered", "settling"])
@pytest.mark.parametrize("plan_state", ["running", "paused"])
def test_4304_settle_follows_the_answer_once_per_read(now, plan_state):
    snap = snapshot_with_release(_answered_release(now), state=plan_state)
    act, state = decide_release(run_decide.RunState(), Done(Observe(), snap))
    assert act == run_decide.Settle("request-2")
    act, _ = decide_release(state, Done(act, {"ok": True, "step": "merge"}))
    assert not isinstance(act, run_decide.Settle)


def test_5119_settle_also_watches_the_question_while_it_waits_for_the_answer():
    # 質問の間も、まとめた PR の HEAD が動いていないかを観測のたびに照らす（I6）
    waiting = {"phase": "ready", "batch": ["request-1"], "ready": "request-2", "watched": True}
    act, _ = decide_release(run_decide.RunState(), Done(Observe(), snapshot_with_release(waiting)))
    assert act == run_decide.Settle("request-2")


def test_5119_no_settle_while_the_question_waits_in_a_generation_without_pinned_prs():
    # 照らす PR が無い世代では、質問の間は外へ接続する手（`Settle`）を出さない（r1-7）
    waiting = {"phase": "ready", "batch": ["request-1"], "ready": "request-2", "watched": False}
    act, _ = decide_release(run_decide.RunState(), Done(Observe(), snapshot_with_release(waiting)))
    assert not isinstance(act, run_decide.Settle)


def test_4304_no_settle_in_a_cancelled_plan():
    snap = snapshot_with_release(_answered_release(), state="cancelled")
    act, _ = decide_release(run_decide.RunState(), Done(Observe(), snap))
    assert not isinstance(act, run_decide.Settle)


def test_4304_settle_failures_in_a_row_end_in_telling():
    failed = {"ok": False, "step": "record", "detail": "GitHub を読めない"}
    state = run_decide.RunState()
    for _ in range(POLICY.attempts):
        act, state = decide_release(state, Done(Observe(), snapshot_with_release(_answered_release())))
        act, state = decide_release(state, Done(act, failed))
    assert act == run_decide.Settle("request-2", failure=failed)
    act, state = decide_release(state, Done(act, {"ok": True, "step": "waiting"}))
    assert state.assemble_fails == 0 and not isinstance(act, run_decide.Settle)
    assert state.errors == ("release: GitHub を読めない",)


def test_4304_perform_hands_the_settle_act_to_the_durable_step(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(run_assemble, "settle_release", lambda spec, ready, base: seen.append(ready) or {"ok": True, "step": "wait"})
    monkeypatch.setattr(run, "record_dir", lambda cwd, plan: tmp_path / plan)
    done = run._perform({"cwd": str(tmp_path), "plan": "p"}, run_decide.Settle("request-2"))
    assert seen == ["request-2"] and done.value == {"ok": True, "step": "wait"}


# --- advance_settle（承認の後のマージの起動・結果の記録・片付け） -----------------------------------------------


def _sprint_lane(st, pid, extra=None):
    """レーン a の最初の行を実行中にして、そのスプリントを指すレーンのリリースのリクエストを開く。（リクエスト, スプリントの ID）。
    `extra` はリクエストの中身へ足す値（`prs`・`heads`）。"""
    with store.transaction(st) as conn:
        view, rows = lane.read_view(conn, pid)
        sid = store.create_machine(conn, ("sprint", REPO, "a-1"), view.lanes["a"].machine_id, None, [])
        lane.start_row(conn, pid, "a", rows["a"][0].key, sid)
    body = {"kind": RELEASE_KIND, "lane": "a", "pr": 10, "id": "lane-release-1", "sprint_state": sid, **(extra or {})}
    return open_request(st, pid, body, "organizer"), sid


def _answered(st, where, hub, result="approved", level=None, extra=None):
    """組み立てて承認の質問を開き、回答を記録したところまで進める。（リクエスト, `release_ready`, スプリントの ID）。"""
    pid = where["plan_id"]
    first, sid = _sprint_lane(st, pid, extra)
    ready = ready_to_ask(st, where, hub, first)
    with store.transaction(st) as conn:
        plan.answer_request(conn, pid, ready, plan.RequestAnswer(result, "利用者の回答", "human"))
    hub.calls.clear()
    # 組み立ての版上げの PR を片付けた形にして、実行の一覧は指定した分だけを返す
    hub.bump, hub.runs, hub.latest = None, [], 20
    return first, ready, sid


def _settle_hub():
    return FakeReleasePorts(pulls={900: {"state": "open", "head": "c1"}}, branches={"release/v1.0.1": "c1"})


def _land(hub):
    hub.pulls[900] = {"state": "merged", "head": "c1"}
    hub.records[900] = {"version": "1.0.1", "release": 11}


def _row_a(st, pid):
    with store.transaction(st) as conn:
        return lane.read_view(conn, pid)[1]["a"][0]


def test_4304_settle_dispatches_the_merge_once_then_records_and_closes(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    first, ready, sid = _answered(opened, where, hub)
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    assert hub.calls == [("dispatch", "merge", 900)]
    assert read_plan(opened, pid).requests[ready].dispatched == {"step": "merge", "after": 20, "at": "t1"}
    # 起動の記録の後は、実行の結果を待つ。実行の一覧はマージの起動の記録の `after` より後に絞る
    hub.runs = [{**OWN_RUN, "status": "in_progress", "conclusion": None}]
    hub.listed_after.clear()
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "wait"
    assert hub.listed_after == [20] and len(hub.calls) == 1
    # マージされても記録がそろうまでは `released` と記録しない
    hub.pulls[900] = {"state": "merged", "head": "c1"}
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "wait"
    assert read_plan(opened, pid).requests[first].release is None
    _land(hub)
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"
    view = read_plan(opened, pid)
    recorded = {"result": "released", "version": "1.0.1", "release": "11", "batch": [first], "store": "unknown"}
    # I1: 結果を記録してもリクエストは開いたまま。回答はレーンの作業へ載る
    assert view.requests[first].release == recorded and view.requests[first].closed is None
    assert view.requests[ready].closed is None and ra.phase(view)["phase"] == "settling"
    assert _row_a(opened, pid).answered_seq > 0
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "close"
    view = read_plan(opened, pid)
    assert view.requests[ready].closed is not None and view.requests[first].closed is None
    assert rs.advance_settle(where, ready, hub.ports())["stale"] is True
    assert len(hub.calls) == 1


def test_4304_a_release_merged_by_the_approval_comment_is_recorded_without_dispatching(opened, where):
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    _land(hub)
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"
    assert hub.calls == []


def test_4304_a_release_landed_by_squash_is_recorded_from_the_closed_pull(opened, where):
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    _land(hub)
    hub.pulls[900] = {"state": "closed", "head": "c1"}
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"


@pytest.mark.parametrize(("head", "left"), [("c1", {}), ("c9", {"release/v1.0.1": "c9"})])
def test_4304_the_branch_of_a_release_landed_by_squash_is_deleted_only_on_the_recorded_head(opened, where, head, left):
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    _land(hub)
    hub.pulls[900] = {"state": "closed", "head": "c1"}
    hub.branches["release/v1.0.1"] = head
    while rs.advance_settle(where, ready, hub.ports()).get("stale") is not True:
        pass
    assert hub.branches == left
    hub.calls.clear()
    second = release_request(opened, pid)
    assert ra.advance_assembly(where, [second], hub.ports())["step"] == "start"
    # 残ったブランチは、次の組み立てで消さず、止めもしない
    assert hub.calls == [("dispatch", "assemble", None)] and hub.branches == left


def test_4304_a_rejected_release_is_recorded_then_cleaned_up_then_closed(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    first, ready, _sid = _answered(opened, where, hub, "rejected")
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"
    view = read_plan(opened, pid)
    assert view.requests[first].release == {"result": "rejected", "version": None, "release": None, "batch": [first]}
    assert hub.calls == [] and view.requests[ready].closed is None
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "cleanup"
    assert hub.calls == [("close", 900), ("delete", "release/v1.0.1", "c1")]
    view = read_plan(opened, pid)
    assert view.requests[ready].closed is not None
    # 却下したリリースは組み立て直さない（返送を待つ間のリクエストは開いたまま）
    assert view.requests[first].closed is None and ra.phase(view) == {"phase": "none", "batch": [], "ready": None}


def test_4304_a_branch_left_after_the_rejection_opens_release_leftover(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    first, ready, _sid = _answered(opened, where, hub, "rejected")
    rs.advance_settle(where, ready, hub.ports())
    hub.branches["release/v1.0.1"] = "c9"
    got = rs.advance_settle(where, ready, hub.ports())
    view = read_plan(opened, pid)
    left = view.requests[got["request"]]
    assert left.body["kind"] == ra.RELEASE_LEFTOVER
    shown = ("batch", "ready", "pr", "branch", "recorded_head", "current_head")
    assert [left.body[k] for k in shown] == [[first], ready, 900, "release/v1.0.1", "c1", "c9"]
    assert view.requests[ready].closed is not None and ra.phase(view)["phase"] == "leftover"
    # 閉じた後も、却下したリリースは組み立ての対象にならない
    close_request(opened, pid, got["request"])
    assert ra.phase(read_plan(opened, pid)) == {"phase": "none", "batch": [], "ready": None}


def test_4304_merge_runs_that_ended_without_the_records_open_release_stuck_and_closing_it_dispatches_again(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    hub.runs = [{**OWN_RUN, "conclusion": "failure"}]
    got = rs.advance_settle(where, ready, hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert (stuck.body["kind"], stuck.body["step"], stuck.body["ready"], stuck.body["batch"]) == (
        ra.RELEASE_STUCK,
        "merge",
        ready,
        [first],
    )
    assert ra.phase(read_plan(opened, pid))["phase"] == "stuck"
    assert rs.advance_settle(where, ready, hub.ports())["stale"] is True
    close_request(opened, pid, got["request"])
    hub.runs = []
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "wait"
    assert [c for c in hub.calls if c[0] == "dispatch"] == [("dispatch", "merge", 900)] * 2


def test_4304_a_merge_that_cannot_be_dispatched_opens_release_stuck(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)

    def down(inputs):
        raise ra.PortError("workflow を起動できない")

    got = rs.advance_settle(where, ready, hub.ports()._replace(dispatch=down))
    body = read_plan(opened, pid).requests[got["request"]].body
    assert (body["kind"], body["reason"], body["ready"]) == (ra.RELEASE_STUCK, "workflow を起動できない", ready)


def test_4304_unreadable_records_write_nothing_and_are_told_after_giving_up(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    first, ready, _sid = _answered(opened, where, hub)
    hub.pulls[900] = {"state": "merged", "head": "c1"}

    def down(number):
        raise ra.PortError("リリース記録を読めない")

    got = rs.advance_settle(where, ready, hub.ports()._replace(release_record=down))
    assert got == {"ok": False, "step": "settle", "detail": "リリース記録を読めない"}
    assert read_plan(opened, pid).requests[first].release is None
    told = rs.give_up_settle(where, ready, got)["request"]
    assert rs.give_up_settle(where, ready, got)["request"] == told
    assert read_plan(opened, pid).requests[told].body["kind"] == ra.RELEASE_WAITING
    # 読めて進んだら、知らせを閉じる
    _land(hub)
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"
    assert read_plan(opened, pid).requests[told].closed is not None


def test_4304_a_dispatched_merge_that_stays_unlisted_is_told(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    hub.late = True
    told = rs.advance_settle(where, ready, hub.ports())["request"]
    assert read_plan(opened, pid).requests[told].body["kind"] == ra.RELEASE_WAITING
    assert ra.phase(read_plan(opened, pid))["phase"] == "answered"


def test_4304_nothing_is_done_before_the_answer(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    first = release_request(opened, pid)
    ready = ready_to_ask(opened, where, hub, first)
    hub.calls.clear()
    # 質問の間も手は出る（HEAD の確かめ）が、回答の前はマージも記録もしない。照らす PR が無ければ何も読まない
    assert rs.advance_settle(where, ready, hub.ports()) == {"ok": True, "step": "wait"}
    assert hub.calls == [] and hub.pull_batches == [] and read_plan(opened, pid).requests[first].release is None


def test_4304_the_gate_takes_the_recorded_result_while_the_request_is_open(opened, where, monkeypatch):
    pid = where["plan_id"]
    hub = _settle_hub()
    first, ready, _sid = _answered(opened, where, hub)
    _land(hub)
    rs.advance_settle(where, ready, hub.ports())
    held = read_plan(opened, pid).requests[first]
    monkeypatch.setattr(release_gate, "release_request_of", lambda conn, q: (pid, "a", held))
    got = release_gate._organizer_reply(opened, None, {})
    assert held.closed is None and (got["result"], got["version"], got["release"]) == ("released", "1.0.1", "11")


# --- 本物の口（リリース記録の読み） ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("holders", "expected"),
    [([12, 11], {"version": "1.0.1", "release": 11}), ([11], None), ([], None)],
)
def test_4304_the_release_record_is_read_only_when_every_included_pull_has_it(monkeypatch, tmp_path, holders, expected):
    outputs = {"version": "1.0.1", "included": [11, 12], "holders": holders}
    seen = []

    def run_cli(argv, cwd):
        seen.append(argv[1:6])
        return subprocess.CompletedProcess(argv, 0, json.dumps({"status": "ok", "summary": "読んだ", "outputs": outputs}) + "\n", "")

    monkeypatch.setattr(release_ports, "_run", run_cli)
    assert release_ports.landed_record(tmp_path, "o/r", 900) == expected
    assert seen == [["release-steps", "records", "--pr", "900", "--landed"]]


def test_4304_an_unreadable_release_record_is_a_port_failure(monkeypatch, tmp_path):
    out = json.dumps({"status": "stopped", "summary": "GitHub を読めない"}) + "\n"
    monkeypatch.setattr(release_ports, "_run", lambda argv, cwd: subprocess.CompletedProcess(argv, 3, out, ""))
    with pytest.raises(ra.PortError, match="GitHub を読めない"):
        release_ports.landed_record(tmp_path, "o/r", 900)


def test_4304_a_pull_that_is_not_on_production_has_no_release_record_yet(monkeypatch, tmp_path):
    out = json.dumps({"status": "stopped", "summary": "入っていない", "cause": {"kind": "not_applicable"}}) + "\n"
    monkeypatch.setattr(release_ports, "_run", lambda argv, cwd: subprocess.CompletedProcess(argv, 3, out, ""))
    assert release_ports.landed_record(tmp_path, "o/r", 900) is None


@pytest.mark.parametrize("result", ["approved", "rejected"])
@pytest.mark.parametrize("delivery_failed", [False, True])
def test_4304_a_settled_release_waiting_for_delivery_is_not_assembled_again(opened, where, result, delivery_failed):
    """I10: `release_ready` を閉じた後、レーンが受け取る前（返送待ちと `delivery_failed` の間）は組み立ての手が出ない。"""
    pid = where["plan_id"]
    hub = _settle_hub()
    first, ready, _sid = _answered(opened, where, hub, result)
    _land(hub)
    if result == "rejected":
        hub.pulls[900] = {"state": "open", "head": "c1"}
    while rs.advance_settle(where, ready, hub.ports()).get("stale") is not True:
        pass
    if delivery_failed:
        open_request(opened, pid, {"kind": run_decide.DELIVERY_FAILED, "deliver": first})
    view = read_plan(opened, pid)
    assert view.requests[ready].closed is not None and view.requests[first].closed is None
    act, _ = decide_release(run_decide.RunState(), Done(Observe(), snapshot_with_release(ra.phase(view))))
    assert not isinstance(act, (run_decide.Assemble, run_decide.Settle))


# --- 知らせを開いた結果（開けたら step と request、観測の後に進みが変わっていれば stale） ------------------------------


def _down(*_args):
    raise ra.PortError("呼び出せない")


def _after(call, interrupt):
    """`call` を呼ぶ直前に `interrupt` を挟む。"""

    def wrapped(*args):
        interrupt()
        return call(*args)

    return wrapped


def _interrupt_after_read(monkeypatch, interrupt):
    """計画を読んだ直後（書く前）に `interrupt` を挟む。"""
    read = ra._plan_view

    def wrapped(spec):
        view = read(spec)
        interrupt()
        return view

    monkeypatch.setattr(ra, "_plan_view", wrapped)


def _tell_cleanup(st, where, monkeypatch, interrupt):
    hub = _settle_hub()
    first = release_request(st, where["plan_id"])
    close_request(st, where["plan_id"], ready_to_ask(st, where, hub, first))
    hub.branches["release/v1.0.1"] = "c9"
    ports = hub.ports()
    return ra.advance_assembly(where, [first], ports._replace(branch_head=_after(ports.branch_head, interrupt)))


def _tell_foreign_bump(st, where, monkeypatch, interrupt):
    first = release_request(st, where["plan_id"])
    ports = FakeReleasePorts(bump=dict(BUMP)).ports()
    return ra.advance_assembly(where, [first], ports._replace(open_bump=_after(ports.open_bump, interrupt)))


def _tell_runs_without_pr(st, where, monkeypatch, interrupt):
    hub = FakeReleasePorts()
    first = release_request(st, where["plan_id"])
    ra.advance_assembly(where, [first], hub.ports())
    hub.runs = [{**OWN_RUN, "conclusion": "failure"}]
    ports = hub.ports()
    return ra.advance_assembly(where, [first], ports._replace(cd_runs=_after(ports.cd_runs, interrupt)))


def _tell_unlisted_run(st, where, monkeypatch, interrupt):
    hub = FakeReleasePorts()
    first = release_request(st, where["plan_id"])
    ra.advance_assembly(where, [first], hub.ports())
    hub.late = True
    ports = hub.ports()
    return ra.advance_assembly(where, [first], ports._replace(overdue=_after(ports.overdue, interrupt)))


def _tell_plan_ended(result):
    def told(st, where, monkeypatch, interrupt):
        hub = FakeReleasePorts(parents={"c1": "c0"})
        first = release_request(st, where["plan_id"])
        assembled(st, where, hub, first)
        hub.results[1] = result
        ports = hub.ports()
        return ra.advance_assembly(where, [first], ports._replace(parent=_after(ports.parent, interrupt)))

    return told


def _tell_give_up(dispatched):
    def told(st, where, monkeypatch, interrupt):
        first = release_request(st, where["plan_id"])
        ports = FakeReleasePorts().ports()
        ra.advance_assembly(where, [first], ports if dispatched else ports._replace(dispatch=_down))
        _interrupt_after_read(monkeypatch, interrupt)
        return ra.give_up(where, [first], {"ok": False, "step": "assemble", "detail": "読めない"})

    return told


def _tell_merge_stuck(st, where, monkeypatch, interrupt):
    hub = _settle_hub()
    ready = _answered(st, where, hub)[1]
    return rs.advance_settle(where, ready, hub.ports()._replace(dispatch=_after(_down, interrupt)))


def _tell_unlisted_merge_run(st, where, monkeypatch, interrupt):
    hub = _settle_hub()
    ready = _answered(st, where, hub)[1]
    rs.advance_settle(where, ready, hub.ports())
    hub.late = True
    ports = hub.ports()
    return rs.advance_settle(where, ready, ports._replace(overdue=_after(ports.overdue, interrupt)))


def _tell_give_up_settle(st, where, monkeypatch, interrupt):
    ready = _answered(st, where, _settle_hub())[1]
    _interrupt_after_read(monkeypatch, interrupt)
    return rs.give_up_settle(where, ready, {"ok": False, "step": "record", "detail": "読めない"})


_STOPPED = {"status": "stopped", "step": "material", "summary": "止まった", "steps": STEPS, "values": VALUES}
_ASSEMBLY_MOVED = "観測の後に組み立ての進みが変わった"
_SETTLE_MOVED = "観測の後にまとめたリリースの進みが変わった"
_TOLD = [
    pytest.param(_tell_cleanup, "cleanup", _ASSEMBLY_MOVED, id="cleanup"),
    pytest.param(_tell_foreign_bump, "stuck", _ASSEMBLY_MOVED, id="foreign-bump"),
    pytest.param(_tell_runs_without_pr, "stuck", _ASSEMBLY_MOVED, id="runs-without-pr"),
    pytest.param(_tell_unlisted_run, "waiting", _ASSEMBLY_MOVED, id="unlisted-run"),
    pytest.param(_tell_plan_ended(PRESENTED), "ready", _ASSEMBLY_MOVED, id="plan-ready"),
    pytest.param(_tell_plan_ended(_STOPPED), "stuck", _ASSEMBLY_MOVED, id="plan-stopped"),
    pytest.param(_tell_give_up(False), "stuck", _ASSEMBLY_MOVED, id="give-up-stuck"),
    pytest.param(_tell_give_up(True), "waiting", _ASSEMBLY_MOVED, id="give-up-waiting"),
    pytest.param(_tell_merge_stuck, "stuck", _SETTLE_MOVED, id="merge-stuck"),
    pytest.param(_tell_unlisted_merge_run, "waiting", _SETTLE_MOVED, id="unlisted-merge"),
    pytest.param(_tell_give_up_settle, "waiting", _SETTLE_MOVED, id="give-up-settle"),
]


@pytest.mark.parametrize(("tell", "step", "_moved"), _TOLD)
def test_4304_an_opened_notice_returns_the_step_and_the_request(opened, where, monkeypatch, tell, step, _moved):
    got = tell(opened, where, monkeypatch, lambda: None)
    assert got == {"ok": True, "step": step, "request": got["request"]}
    assert read_plan(opened, where["plan_id"]).requests[got["request"]].closed is None


@pytest.mark.parametrize(("tell", "_step", "moved"), _TOLD)
def test_4304_a_notice_after_the_plan_moved_on_is_stale_and_opens_nothing(opened, where, monkeypatch, tell, _step, moved):
    pid = where["plan_id"]
    before = []

    def stop():
        if not before:
            before.append(set(read_plan(opened, pid).requests))
            with store.transaction(opened) as conn:
                plan.stop_plan(conn, pid, "観測の後に止めた")

    got = tell(opened, where, monkeypatch, stop)
    assert got == {"ok": False, "stale": True, "detail": moved}
    assert set(read_plan(opened, pid).requests) == before[0]


# --- まとめたスプリントの PR の HEAD の確かめ（I6）と、リクエストごとの結果（I7。#5119） --------------------------------------

PINNED = {"prs": [10], "heads": {"10": "h10"}}


def _pinned_hub():
    """まとめたスプリントの PR #10（HEAD は h10）を未マージで持つ設定（`merge.commit` が `merge`）。"""
    from strategy_fixture import section

    from ndf.core.branch_strategy import Strategy

    hub = FakeReleasePorts(
        pulls={900: {"state": "open", "head": "c1"}, 10: {"state": "open", "head": "h10"}},
        branches={"release/v1.0.1": "c1"},
        strategy=Strategy(section("plugin")),
    )
    return hub


def _asked(st, where, hub, extra=PINNED):
    """未マージのスプリントの PR（#10。HEAD は h10）を組んで承認の質問を開いたところ。（リクエスト, `release_ready`）。"""
    first, _sid = _sprint_lane(st, where["plan_id"], extra)
    ready = ready_to_ask(st, where, hub, first)
    hub.calls.clear()
    hub.pull_batches.clear()
    hub.head_batches.clear()
    return first, ready


def _answer(st, where, ready, result="approved"):
    with store.transaction(st) as conn:
        plan.answer_request(conn, where["plan_id"], ready, plan.RequestAnswer(result, "利用者の回答", "human"))


def test_5119_the_question_is_checked_against_the_pinned_heads_in_one_batch_query(opened, where):
    hub = _pinned_hub()
    first, ready = _asked(opened, where, hub)
    assert rs.advance_settle(where, ready, hub.ports()) == {"ok": True, "step": "wait"}
    # まとめた PR だけを HEAD を読む 1 回の照会で読む（組み立て向けの一括照会は使わない）。書き込みは無い
    assert hub.head_batches == [(10,)] and hub.pull_batches == [] and hub.calls == []
    assert read_plan(opened, where["plan_id"]).requests[first].release is None


def test_5119_a_moved_head_withdraws_the_question_and_returns_the_request(opened, where):
    pid = where["plan_id"]
    hub = _pinned_hub()
    first, ready = _asked(opened, where, hub)
    hub.pulls[10] = {"state": "open", "head": "h11"}
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "withdraw"
    view = read_plan(opened, pid)
    reason = "#10 の HEAD が h10 から h11 へ動いた"
    assert view.requests[first].release == {"result": "returned", "reason": reason, "batch": [first]}
    assert view.requests[ready].closed is not None
    # 承認の対象の PR は閉じる。回答を待たずに起きるので、リモートのブランチも手元も消さない。マージの起動もしない
    assert hub.calls == [("close", 900)] and hub.discarded == [] and hub.branches == {"release/v1.0.1": "c1"}
    assert _row_a(opened, pid).answered_seq > 0
    # 残ったブランチは `release_leftover` で知らせ、利用者の承認を得てから消す。開いている間は次の組み立てを始めない
    left = view.requests[next(k for k, r in view.requests.items() if r.body.get("kind") == ra.RELEASE_LEFTOVER)]
    shown = ("batch", "ready", "pr", "branch", "recorded_head", "current_head")
    assert [left.body[k] for k in shown] == [[first], ready, 900, "release/v1.0.1", "c1", "c1"]
    assert ra.phase(view)["phase"] == "leftover"
    # 知らせを閉じても、次の組み立ては取り下げた世代のブランチと手元を消さない（PR 5212 の r12-1・r12-2）。次の組み立てが同じ名前の
    # ブランチを作り得る（版上げのブランチの名前は組む前に分からない）ので、残りを載せた止まりを開き、CD を起動しない（r13-4・r14-3）
    close_request(opened, pid, left.key)
    second = release_request(opened, pid)
    hub.calls.clear()
    got = ra.advance_assembly(where, ra.phase(read_plan(opened, pid))["batch"], hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and "リモートのブランチ release/v1.0.1（HEAD c1）" in stuck.body["reason"]
    assert hub.calls == [] and hub.discarded == [] and hub.branches == {"release/v1.0.1": "c1"}
    # 利用者の承認を得てブランチを消し、止まりを閉じると組み直す
    del hub.branches["release/v1.0.1"]
    close_request(opened, pid, got["request"])
    assert ra.advance_assembly(where, ra.phase(read_plan(opened, pid))["batch"], hub.ports())["step"] == "start"
    assert hub.calls == [("dispatch", "assemble", None)] and hub.discarded == []
    assert second in ra.phase(read_plan(opened, pid))["batch"]


def test_5119_a_withdrawal_with_only_the_local_worktree_left_opens_release_leftover(opened, where):
    """リモートのブランチが無くても、手元に作業場所かローカルのブランチが残っていれば、場所と HEAD を知らせる（r13-5）。消さない。"""
    pid = where["plan_id"]
    hub = _pinned_hub()
    _first, ready = _asked(opened, where, hub)
    hub.pulls[10] = {"state": "open", "head": "h11"}
    hub.branches.clear()
    hub.local["release/v1.0.1"] = "ローカルのブランチ release/v1.0.1（HEAD c1）"
    got = rs.advance_settle(where, ready, hub.ports())
    left = read_plan(opened, pid).requests[got["request"]]
    assert left.body["kind"] == ra.RELEASE_LEFTOVER and left.body["current_head"] is None
    assert "ローカルのブランチ release/v1.0.1（HEAD c1）" in left.body["reason"] and hub.discarded == []


def test_5119_a_withdrawal_whose_local_side_cannot_be_read_still_closes_the_question(opened, where):
    """PR を閉じた後に手元を読めなくても、未確認の場所と理由を知らせに載せて、取り下げと出し直しを書き切る（PR 5212 の r14-6）。"""
    pid = where["plan_id"]
    hub = _pinned_hub()
    first, ready = _asked(opened, where, hub)
    hub.pulls[10] = {"state": "open", "head": "h11"}

    def unreadable(branch):
        raise ra.PortError("作業場所を読めない")

    got = rs.advance_settle(where, ready, hub.ports()._replace(local_left=unreadable))
    view = read_plan(opened, pid)
    assert view.requests[ready].closed is not None and view.requests[first].release["result"] == "returned"
    assert "未確認: 作業場所を読めない" in view.requests[got["request"]].body["reason"] and hub.calls == [("close", 900)]


class _Withdrawn:
    """取り下げた `release_ready` の記録（`release_withdrawn.blocking` が読む `withdrawn` と `body` だけ）。"""

    withdrawn = True

    def __init__(self, branch):
        self.body = {"branch": branch}


def test_5119_a_withdrawn_bundle_branch_stops_only_an_assembly_that_makes_the_same_branch():
    """取り下げたまとめの PR のブランチは、その番号をすべて渡す組み立てだけを止める。ぶつからなければ外を読まない（PR 5212 の r14-3・r14-8）。"""
    from ndf.progress.plan import release_withdrawn

    hub = FakeReleasePorts(branches={"release/bundle-10-20": "c1"})
    read = []
    ports = hub.ports()._replace(branch_head=lambda branch: read.append(branch) or hub.branches.get(branch))
    left = _Withdrawn("release/bundle-10-20")
    assert release_withdrawn.blocking(left, ("20@h20",), ports) is None and read == []
    assert release_withdrawn.blocking(left, (), ports) is None and read == []
    why = release_withdrawn.blocking(left, ("10@h10", "20@h20"), ports)
    assert "リモートのブランチ release/bundle-10-20（HEAD c1）" in why and read == ["release/bundle-10-20"]


def test_5119_a_rejection_recorded_after_the_observation_is_not_overwritten_by_the_withdrawal(opened, where):
    """観測の後・取り下げの前に利用者の却下が記録されたら、PR を閉じず何も書かない。次の観測が却下で進める（r1-3）。"""
    pid = where["plan_id"]
    hub = _pinned_hub()
    first, ready = _asked(opened, where, hub)
    hub.pulls[10] = {"state": "open", "head": "h11"}
    observed = hub._pull_heads

    def rejected_meanwhile(numbers):
        got = observed(numbers)
        _answer(opened, where, ready, "rejected")
        return got

    hub._pull_heads = rejected_meanwhile
    assert rs.advance_settle(where, ready, hub.ports())["stale"] is True
    view = read_plan(opened, pid)
    assert ("close", 900) not in hub.calls and view.requests[first].release is None and view.requests[ready].closed is None
    hub._pull_heads = observed
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"
    assert read_plan(opened, pid).requests[first].release["result"] == "rejected"


def test_5119_the_withdrawal_waits_while_the_answer_holds_the_request_lock(opened, where):
    """回答の記録（`ndf lanes request answer`）がリクエストの排他を持つ間は、取り下げも片付けもしない（r2-2）。"""
    pid = where["plan_id"]
    hub = _pinned_hub()
    first, ready = _asked(opened, where, hub)
    hub.pulls[10] = {"state": "open", "head": "h11"}
    with store.run_lock(opened, f"{pid}/request/{ready}"):
        # 観測をすぐにやり直す `stale` でなく、通常の待ちを返す（ほかのレーンの手へ進み、次の観測で決め直す。r3-4・r3-5）
        got = rs.advance_settle(where, ready, hub.ports())
        assert (got["ok"], got["step"], "stale" in got) == (True, "wait", False)
    view = read_plan(opened, pid)
    assert hub.calls == [] and view.requests[first].release is None and view.requests[ready].closed is None
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "withdraw"


def test_5119_a_merged_pr_whose_dispatch_was_not_recorded_is_not_withdrawn_and_waits_for_the_records(opened, where):
    """CD の起動の後、起動の記録の前に中断して、承認の対象の PR が本番へ入った。記録がそろう前に HEAD の変化を見ても、
    取り下げず、マージも起動し直さずに待ち、そろったら反映から結果を決める（r1-4）。"""
    pid = where["plan_id"]
    hub = _pinned_hub()
    first, ready = _asked(opened, where, hub)
    _answer(opened, where, ready)
    hub.pulls[900] = {"state": "merged", "head": "c1", "merge_commit": "m1"}
    hub.pulls[10] = {"state": "open", "head": "h11"}
    assert rs.advance_settle(where, ready, hub.ports()) == {"ok": True, "step": "wait"}
    assert hub.calls == [] and hub.head_batches == [] and read_plan(opened, pid).requests[first].release is None
    hub.records[900] = {"version": "1.0.1", "release": 11}
    hub.reached[("m1", "h10")] = True
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"
    done = read_plan(opened, pid).requests[first].release
    assert done["result"] == "returned" and "h10..h11" in done["reason"]


def test_5119_a_pr_closed_without_landing_is_withdrawn_when_a_head_moves_and_never_gets_a_merge(opened, where):
    """承認の後に対象の PR がマージされずに閉じられた（本番へ入っていない）。HEAD が動けば取り下げ、動かなくても閉じた PR へ
    マージを起動しない（r3-7）。"""
    pid = where["plan_id"]
    hub = _pinned_hub()
    first, ready = _asked(opened, where, hub)
    _answer(opened, where, ready)
    hub.pulls[900] = {"state": "closed", "head": "c1"}
    assert rs.advance_settle(where, ready, hub.ports()) == {"ok": True, "step": "wait"}
    assert not any(c[0] == "dispatch" for c in hub.calls) and hub.head_batches == [(10,)]
    hub.pulls[10] = {"state": "open", "head": "h11"}
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "withdraw"
    assert read_plan(opened, pid).requests[first].release["result"] == "returned"
    assert not any(c[0] == "dispatch" for c in hub.calls)


def test_5119_a_bump_pr_landed_by_squash_is_judged_from_its_head(opened, where):
    """`strict` の squash で閉じて入れた版上げの PR はマージのコミットを持たない。squash のコミットの木は PR の HEAD と同じなので、
    PR の HEAD から辿って結果を決める（r1-15）。"""
    pid = where["plan_id"]
    hub = _pinned_hub()
    first, ready = _bundled(opened, where, hub)
    hub.pulls[900] = {"state": "closed", "head": "c1"}
    hub.reached[("c1", "h10")] = True
    hub.pull_calls.clear()
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"
    assert read_plan(opened, pid).requests[first].release["result"] == "released"
    # 承認の対象の PR は観測で 1 回だけ読み、記録の判定では読み直さない（r1-8）
    assert hub.pull_calls.count(900) == 1


def test_5119_the_approved_question_is_checked_again_just_before_the_merge_is_dispatched(opened, where):
    hub = _pinned_hub()
    first, ready = _asked(opened, where, hub)
    _answer(opened, where, ready)
    hub.pulls[10] = {"state": "open", "head": "h11"}
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "withdraw"
    assert not any(c[0] == "dispatch" for c in hub.calls)
    assert read_plan(opened, where["plan_id"]).requests[first].release["result"] == "returned"


def test_5119_after_the_merge_is_dispatched_the_heads_are_not_checked_again(opened, where):
    hub = _pinned_hub()
    first, ready = _asked(opened, where, hub)
    _answer(opened, where, ready)
    hub.bump = None
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    hub.head_batches.clear()
    hub.runs = [{**OWN_RUN, "status": "in_progress", "conclusion": None}]
    hub.pulls[10] = {"state": "open", "head": "h11"}
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "wait"
    assert hub.head_batches == [] and read_plan(opened, where["plan_id"]).requests[first].release is None


def test_5119_a_generation_without_prs_is_not_checked(opened, where):
    hub = _pinned_hub()
    first, ready = _asked(opened, where, hub, {"pr": 10})
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "wait"
    assert hub.head_batches == [] and read_plan(opened, where["plan_id"]).requests[first].release is None


def _bundled(opened, where, hub):
    """承認を記録し、マージの起動も済ませ、PR #900 が入ったところまで進める。"""
    first, ready = _asked(opened, where, hub)
    _answer(opened, where, ready)
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    hub.pulls[900] = {"state": "merged", "head": "c1", "merge_commit": "m1"}
    hub.records[900] = {"version": "1.0.1", "release": 11}
    return first, ready


def test_5119_a_pr_in_the_approved_pr_is_released(opened, where):
    pid = where["plan_id"]
    hub = _pinned_hub()
    first, ready = _bundled(opened, where, hub)
    hub.reached[("m1", "h10")] = True
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"
    done = read_plan(opened, pid).requests[first].release
    assert (done["result"], done["version"], done["release"]) == ("released", "1.0.1", "11")


def test_5119_a_commit_pushed_after_the_approval_is_returned_with_the_range(opened, where):
    pid = where["plan_id"]
    hub = _pinned_hub()
    first, ready = _bundled(opened, where, hub)
    # 承認した HEAD（h10）は入ったが、承認の後に PR へ積まれた h12 は入っていない
    hub.pulls[10] = {"state": "open", "head": "h12"}
    hub.reached[("m1", "h10")] = True
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"
    done = read_plan(opened, pid).requests[first].release
    assert done["result"] == "returned" and "1.0.1" in done["reason"] and "h10..h12" in done["reason"]
    assert "release" not in done and _row_a(opened, pid).answered_seq > 0


def test_5119_a_pr_that_did_not_get_into_the_approved_pr_is_returned(opened, where):
    pid = where["plan_id"]
    hub = _pinned_hub()
    first, ready = _bundled(opened, where, hub)
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"
    done = read_plan(opened, pid).requests[first].release
    assert done == {"result": "returned", "reason": "承認の対象の PR に入っていなかった", "batch": [first]}


def test_5119_a_pr_merged_before_the_assembly_is_released_when_it_is_under_the_approved_head(opened, where):
    pid = where["plan_id"]
    hub = _pinned_hub()
    hub.pulls[10] = {"state": "merged", "head": "h10", "landed": True, "merge_commit": "m0"}
    first, ready = _asked(opened, where, hub)
    assert read_plan(opened, pid).assemblies[-1]["prs"] == []
    _answer(opened, where, ready)
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    assert hub.head_batches == []
    hub.pulls[900] = {"state": "merged", "head": "c1", "merge_commit": "m1"}
    hub.records[900] = {"version": "1.0.1", "release": 11}
    hub.reached[("c1", "m0")] = True
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"
    assert read_plan(opened, pid).requests[first].release["result"] == "released"


def test_5119_a_bundle_pr_is_recorded_when_it_got_in_with_the_version_of_the_merge_commit_and_no_release(opened, where):
    pid = where["plan_id"]
    hub = _pinned_hub()
    first, ready = _asked(opened, where, hub)
    _answer(opened, where, ready)
    view = read_plan(opened, pid)
    bundle = replace(view.requests[ready], body={**view.requests[ready].body, "branch": "release/bundle-10"})
    auto = {"target": "本番", "kind": "auto", "trigger": "マージ", "channel": "production", "versioned": True}
    hub.bundles[900] = {"version": "1.0.0", "delivery": auto}
    # 版上げの PR と違い、リリース記録を待たず、PR が入ったことで記録する
    assert ra.next_settle(rs._settle_seen(bundle, view, True, hub.ports()) | {"dispatched": True}) == "wait"
    hub.pulls[900] = {"state": "merged", "head": "c1", "merge_commit": "m1"}
    hub.reached[("m1", "h10")] = True
    seen = rs._settle_seen(bundle, view, True, hub.ports())
    assert seen["landed"] and seen["released"] == {"version": "1.0.0", "release": None, "bundle": 900, "delivery": auto}
    got = rs._recorded_results(bundle, view, seen, hub.ports())
    assert got[first]["result"] == "released" and got[first]["version"] == "1.0.0" and "release" not in got[first]
    # 後の工程がリリース記録を探さないよう、まとめの PR の番号を結果に残す（決定 5）
    assert got[first]["bundle"] == 900
    # 届け先はメインディレクトリの設定でなく、入ったコミットの設定の自動の行（r4-3）。決まらなければ載せない
    assert got[first]["delivery"] == auto
    hub.bundles[900] = {"version": "1.0.0", "delivery": None}
    seen = rs._settle_seen(bundle, view, True, hub.ports())
    assert "delivery" not in rs._recorded_results(bundle, view, seen, hub.ports())[first]


# --- 判断だけの関数（外を呼ばない。#5119） ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "reach", "expected"),
    [
        ("bundled", {"saved": True, "current": True}, ("released", None)),
        (
            "bundled",
            {"saved": True, "current": False},
            ("returned", "承認したリリースのバージョン 1.2.3 の後に積まれたコミット a..b が入っていない"),
        ),
        ("bundled", {"saved": False, "current": False}, ("returned", "承認の対象の PR に入っていなかった")),
        ("merged_before", {}, ("released", None)),
        ("neither", {}, ("returned", "承認の対象の PR に入っていなかった")),
    ],
)
def test_5119_verdict_of_follows_the_two_tables(path, reach, expected):
    assert rs.verdict_of(path, reach, version="1.2.3", saved="a", current="b") == expected


def _lane_request(key, heads, prs=None):
    body = {"kind": RELEASE_KIND, "heads": heads, "prs": list(prs if prs is not None else [int(n) for n in heads])}
    return lane.Request(key, "a", body, None)


def test_5119_moved_heads_names_the_requests_whose_pinned_pr_changed():
    requests = {"request-1": _lane_request("request-1", {"10": "a"}), "request-2": _lane_request("request-2", {"11": "c", "12": "d"})}
    pulls = {
        10: {"state": "open", "head": "b"},
        11: {"state": "open", "head": "c"},
        12: {"state": "merged", "head": "d", "landed": True},
    }
    got = rs.moved_heads(requests, ["request-1", "request-2"], {10, 11, 12}, pulls)
    assert got == {"request-1": "#10 の HEAD が a から b へ動いた"}


def test_5119_moved_heads_reads_only_the_pinned_prs_and_treats_a_closed_or_missing_pr_as_moved():
    requests = {"request-1": _lane_request("request-1", {"10": "a"}), "request-2": _lane_request("request-2", {"11": "c"})}
    # 10 は組み立てに載せていない（照らさない）。11 は閉じられた
    got = rs.moved_heads(requests, ["request-1", "request-2"], {11}, {11: {"state": "closed", "head": "c"}})
    assert list(got) == ["request-2"] and "#11" in got["request-2"]
    assert list(rs.moved_heads(requests, ["request-1"], {10}, {10: None})) == ["request-1"]
