"""まとめたリリースの組み立ての判断（#4304 の詳細設計の「まとめたリリースの組み立て」の処理の手順の表）と、組み直しの桁。

判断の関数は外を呼ばないので、計画の記録は畳み込みの結果（`lane.PlanView`）を直に作って渡す。組み直しの桁
（`close_request` の `level` と `ndf lanes request close --level`）は計画のステートマシンへ書いて確かめる。
"""

from __future__ import annotations

import copy
import json

import pytest
from result_json import last_result
from release_fakes import (
    BUMP,
    OWN_RUN,
    PRESENTED,
    RECORD,
    STEPS,
    VALUES,
    FakeReleasePorts,
    assembled,
    close_request,
    create_release_plan,
    decide_release,
    place,
    read_plan,
    ready_to_ask,
    release_request,
    snapshot_with_release,
)

from ndf import contracts
from ndf.contracts import causes
from ndf.progress import command, lane, plan, store
from ndf.progress.plan import RELEASE_KIND, RELEASE_READY
from ndf.progress.plan import cli as plan_cli
from ndf.progress.plan import release_assemble as ra
from ndf.progress.plan import release_ports
from ndf.progress.plan import run, run_assemble, run_decide
from ndf.progress.plan.run_decide import Done, Launch, Observe, Sleep

SECTION = {
    "release_strategy": "trunk",
    "approval": {"target": "release_pr", "via": "gate"},
    "merge": {"actor": "ndf"},
    "release": {"version_store": {"kind": "plugin"}, "cd": {"workflow": "release-cd.yml"}},
}


def _req(key, kind, closed=None, **extra):
    body = {"kind": kind, **extra.pop("body", {})}
    return lane.Request(key, extra.pop("lane", None), body, "理由", closed=closed, **extra)


def _view(*requests, assemblies=()):
    return lane.PlanView("m", "p", lane.RUNNING, (), {}, None, requests={r.key: r for r in requests}, assemblies=tuple(assemblies))


def _rel(key, **extra):
    return _req(key, RELEASE_KIND, lane=key, **extra)


def _started(generation, *batch, level=""):
    return {"generation": generation, "batch": list(batch), "level": level}


RECORDED = {"result": "released", "version": "1.0.1", "release": "1", "batch": ["request-1"]}


# --- assemblable ---------------------------------------------------------------------------------


def test_a_section_meeting_every_condition_is_assemblable():
    assert ra.assemblable(SECTION) is None


def _without(path, value):
    section = copy.deepcopy(SECTION)
    *parents, last = path
    node = section
    for p in parents:
        node = node[p]
    node[last] = value
    return section


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("release", "cd"), None),
        (("approval", "target"), "production_pr"),
        (("approval", "via"), "review"),
        (("merge", "actor"), "human"),
        (("release_strategy",), "release_branch"),
        (("release", "version_store", "kind"), "none"),
    ],
)
def test_each_unmet_condition_returns_its_reason(path, value):
    reason = ra.assemblable(_without(path, value))
    assert isinstance(reason, str) and reason


# --- targets・phase --------------------------------------------------------------------------------


def test_targets_are_open_release_requests_without_a_result():
    view = _view(
        _rel("request-1"),
        _rel("request-2", release=RECORDED),
        _rel("request-3", closed="閉じた"),
        _req("request-4", "lane_question"),
        _rel("request-5"),
    )
    assert ra.targets(view) == ["request-1", "request-5"]


def test_phase_is_none_with_the_targets_when_nothing_is_assembling():
    assert ra.phase(_view(_rel("request-1"))) == {"phase": "none", "batch": ["request-1"], "ready": None}
    assert ra.phase(_view()) == {"phase": "none", "batch": [], "ready": None}


def test_phase_is_assembling_with_the_started_batch_only():
    view = _view(_rel("request-1"), _rel("request-2"), assemblies=[_started(1, "request-1")])
    assert ra.phase(view) == {"phase": "assembling", "batch": ["request-1"], "ready": None}


def test_phase_is_ready_while_the_ready_request_has_no_answer():
    ready = _req("request-2", RELEASE_READY, body={"generation": 1, "batch": ["request-1"]})
    view = _view(_rel("request-1"), ready, assemblies=[_started(1, "request-1")])
    assert ra.phase(view) == {"phase": "ready", "batch": ["request-1"], "ready": "request-2"}


@pytest.mark.parametrize(("recorded", "expected"), [(None, "answered"), (RECORDED, "settling")])
def test_phase_after_the_answer_depends_on_the_recorded_results(recorded, expected):
    ready = _req("request-2", RELEASE_READY, body={"generation": 1, "batch": ["request-1"]}, answer={"result": "approved"})
    view = _view(_rel("request-1", release=recorded), ready, assemblies=[_started(1, "request-1")])
    assert ra.phase(view) == {"phase": expected, "batch": ["request-1"], "ready": "request-2"}


def test_phase_is_stuck_while_a_stuck_request_is_open():
    stuck = _req("request-2", ra.RELEASE_STUCK, body={"generation": 1, "batch": ["request-1"]})
    view = _view(_rel("request-1"), stuck, assemblies=[_started(1, "request-1")])
    assert ra.phase(view) == {"phase": "stuck", "batch": ["request-1"], "ready": None}


def test_phase_is_leftover_while_a_leftover_request_is_open():
    ready = _req("request-2", RELEASE_READY, closed="片付けた", body={"generation": 1, "batch": ["request-1"]})
    leftover = _req("request-3", ra.RELEASE_LEFTOVER, body={"ready": "request-2", "batch": ["request-1"]})
    view = _view(_rel("request-1", release={**RECORDED, "result": "rejected"}), ready, leftover, assemblies=[_started(1, "request-1")])
    assert ra.phase(view)["phase"] == "leftover"


def test_a_closed_ready_or_stuck_of_the_generation_ends_assembling():
    closed = _req("request-2", RELEASE_READY, closed="組み直す", body={"generation": 1, "batch": ["request-1"]})
    view = _view(_rel("request-1"), _rel("request-3"), closed, assemblies=[_started(1, "request-1")])
    assert ra.phase(view) == {"phase": "none", "batch": ["request-1", "request-3"], "ready": None}


def test_phases_are_the_declared_words():
    assert ra.PHASES == ("none", "assembling", "ready", "answered", "settling", "stuck", "leftover")
    assert ra.TEMPLATE == "lanes-release"


# --- level_of ----------------------------------------------------------------------------------------


def test_level_is_none_until_one_is_given():
    assert ra.level_of(_view(_rel("request-1")), ["request-1"]) is None


def test_the_last_given_level_is_kept_through_later_reassemblies():
    first = _req("request-2", RELEASE_READY, closed="桁を変える", level="minor", body={"generation": 1, "batch": ["request-1"]})
    second = _req("request-3", RELEASE_READY, closed="HEAD が動いた", body={"generation": 2, "batch": ["request-1"]})
    other = _req("request-5", RELEASE_READY, closed="別", level="major", body={"generation": 1, "batch": ["request-9"]})
    view = _view(_rel("request-1"), first, second, other)
    assert ra.level_of(view, ["request-1", "request-4"]) == "minor"


# --- recorded_head -----------------------------------------------------------------------------------


def test_recorded_head_starts_at_the_base():
    assert ra.recorded_head("a", []) == "a"


def test_recorded_head_advances_with_each_push():
    assert ra.recorded_head("a", [("b", "a"), ("c", "b")]) == "c"


def test_recorded_head_stops_at_a_commit_with_another_parent():
    assert ra.recorded_head("a", [("b", "a"), ("x", "z"), ("y", "x")]) == "b"


# --- next_assembly ------------------------------------------------------------------------------------


SEEN = {
    "unsettled": False,
    "started": True,
    "plan_started": True,
    "bump": False,
    "dispatched": True,
    "runs_done": False,
    "status": None,
    "presented": False,
    "foreign": False,
}


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"unsettled": True}, "cleanup"),
        ({"unsettled": True, "started": False}, "cleanup"),
        ({"started": False}, "start"),
        # 起動の記録が無くても、版上げの PR が見つかれば起動し直さずにプランを起動する
        ({"plan_started": False, "dispatched": False}, "dispatch"),
        ({"plan_started": False, "dispatched": False, "bump": True}, "launch"),
        ({"plan_started": False, "bump": True}, "launch"),
        ({"plan_started": False, "foreign": True}, "stuck"),
        ({"plan_started": False, "dispatched": False, "foreign": True}, "stuck"),
        ({"plan_started": False}, "wait"),
        ({"plan_started": False, "runs_done": True}, "stuck"),
        ({}, "wait"),
        ({"status": "gate", "presented": True}, "ready"),
        ({"status": "ok", "presented": True}, "ready"),
        ({"status": "gate"}, "stuck"),
        ({"status": "stopped", "presented": True}, "stuck"),
        ({"status": "stopped"}, "stuck"),
    ],
)
def test_next_assembly_follows_the_table(changes, expected):
    assert ra.next_assembly({**SEEN, **changes}) == expected


# --- next_settle --------------------------------------------------------------------------------------

BASE = {"open": True, "answer": "approved", "dispatched": False, "landed": False, "runs_done": False, "to_record": True}


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, "merge"),
        ({"dispatched": True}, "wait"),
        ({"dispatched": True, "runs_done": True}, "stuck"),
        ({"dispatched": True, "landed": True}, "record"),
        ({"landed": True}, "record"),
        ({"answer": "rejected"}, "record"),
        ({"dispatched": True, "landed": True, "to_record": False}, "close"),
        ({"answer": "rejected", "to_record": False}, "cleanup"),
        ({"open": False}, "done"),
        ({"open": False, "answer": "rejected"}, "done"),
        ({"answer": None}, "wait"),
        ({"answer": None, "landed": True}, "wait"),
    ],
)
def test_next_settle_follows_the_table(changes, expected):
    assert ra.next_settle({**BASE, **changes}) == expected


# --- 組み直しの桁（close_request の level と ndf lanes request close --level） ------------------------------


def _file(path, body):
    path.write_text(json.dumps(body), encoding="utf-8")
    return str(path)


def _cli(capsys, *argv):
    code = plan_cli.main(list(argv))
    return code, last_result(capsys.readouterr().out)


def test_closing_a_release_ready_with_a_level_keeps_the_level(opened):
    """組み直す `release_ready` を桁を付けて閉じると、閉じる事象に桁が載る（#4304 の決定 11）。"""
    pid = create_release_plan(opened)
    with store.transaction(opened) as conn:
        ready = plan.open_request(conn, pid, {"kind": plan.RELEASE_READY, "batch": []}, "承認を問う", "workflow")
        plain = plan.open_request(conn, pid, {"kind": plan.RELEASE_READY, "batch": []}, "承認を問う", "workflow")
        plan.close_request(conn, pid, ready, "minor で組み直す", level="minor")
        plan.close_request(conn, pid, plain, "HEAD が動いた")
    view = read_plan(opened, pid)
    assert (view.requests[ready].level, view.requests[plain].level) == ("minor", None)


@pytest.mark.parametrize(("kind", "level"), [("lane_question", "minor"), (plan.RELEASE_READY, "huge")])
def test_a_level_is_refused_off_a_release_ready_or_out_of_the_words(opened, refused, kind, level):
    pid = create_release_plan(opened)
    with store.transaction(opened) as conn:
        key = plan.open_request(conn, pid, {"kind": kind}, "問う", "workflow")
    assert "--level" in refused(opened, lambda conn: plan.close_request(conn, pid, key, "閉じる", level=level))
    view = read_plan(opened, pid)
    assert view.requests[key].closed is None


def test_cli_request_close_passes_the_level_and_refuses_other_words(no_git, capsys, tmp_path, monkeypatch):
    body = {"version": 1, "name": "p0", "rules": [], "lanes": [{"name": "x", "touches": ["src/"], "input": {"kind": "loop", "loop": "lx"}}]}
    assert _cli(capsys, "init", _file(tmp_path / "p0.json", body))[0] == 0
    calls = []
    monkeypatch.setattr(plan_cli, "close_request", lambda conn, pid, key, reason, level=None: calls.append((key, level)))
    assert _cli(capsys, "request", "close", "p0", "request-1", "--reason", "組み直す", "--level", "major")[0] == 0
    assert _cli(capsys, "request", "close", "p0", "request-2", "--reason", "閉じる")[0] == 0
    assert calls == [("request-1", "major"), ("request-2", None)]
    assert plan_cli.main(["request", "close", "p0", "request-3", "--reason", "閉じる", "--level", "huge"]) == causes.exit_code("invalid")
    errs = contracts.schema_errors(
        {"subcommand": "request close", "plan": "p0", "request": "r", "--reason": "x", "--level": "minor"},
        "schemas/io/lanes.args.schema.json",
    )
    assert errs == []


# --- 手 Assemble（判断。純粋） -------------------------------------------------------------------------


@pytest.mark.parametrize("now", ["none", "assembling"])
def test_4304_assemble_follows_the_order_and_comes_before_the_launch(now):
    release = {"phase": now, "batch": ["request-1"], "ready": None}
    act, state = decide_release(
        run_decide.RunState(), Done(Observe(), snapshot_with_release(release, wakeable=[["c", "r1"]], overlaps=["q1"]))
    )
    assert act == run_decide.Order("q1")
    act, state = decide_release(state, Done(act, {"closed": True}))
    assert act == run_decide.Assemble(("request-1",))
    # 1 回の観測に 1 回だけ出し、次は今のとおり起動へ進む
    act, state = decide_release(state, Done(act, {"ok": True, "step": "start"}))
    assert act == Launch("c", "r1")


@pytest.mark.parametrize(
    "release",
    [
        None,
        {"phase": "none", "batch": [], "ready": None},
        {"phase": "ready", "batch": ["request-1"], "ready": "request-2"},
        {"phase": "stuck", "batch": ["request-1"], "ready": None},
        {"phase": "leftover", "batch": ["request-1"], "ready": "request-2"},
    ],
)
def test_4304_no_assemble_without_targets_or_while_one_is_presented_stuck_or_left_over(release):
    act, _ = decide_release(run_decide.RunState(), Done(Observe(), snapshot_with_release(release)))
    assert act == Sleep(30.0)


@pytest.mark.parametrize("plan_state", ["paused", "cancelled"])
def test_4304_a_plan_that_is_not_running_does_not_assemble(plan_state):
    release = {"phase": "none", "batch": ["request-1"], "ready": None}
    act, _ = decide_release(run_decide.RunState(), Done(Observe(), snapshot_with_release(release, state=plan_state)))
    assert not isinstance(act, run_decide.Assemble)


def test_4304_an_assemble_the_plan_could_not_take_leads_to_reading_again():
    release = {"phase": "assembling", "batch": ["request-1"], "ready": None}
    act, state = decide_release(run_decide.RunState(), Done(Observe(), snapshot_with_release(release)))
    act, state = decide_release(state, Done(act, {"stale": True}))
    assert isinstance(act, Observe)


def test_4304_a_failed_assemble_is_kept_as_an_error_and_tried_on_the_next_read():
    release = {"phase": "none", "batch": ["request-1"], "ready": None}
    act, state = decide_release(run_decide.RunState(), Done(Observe(), snapshot_with_release(release)))
    act, state = decide_release(state, Done(act, {"ok": False, "detail": "GitHub を読めない"}))
    assert act == Sleep(30.0)
    assert state.errors == ("assemble: GitHub を読めない",)
    act, _ = decide_release(state, Done(Observe(), snapshot_with_release(release)))
    assert act == run_decide.Assemble(("request-1",))


def test_4304_assemble_failures_in_a_row_end_in_giving_up():
    release = {"phase": "none", "batch": ["request-1"], "ready": None}
    failed = {"ok": False, "step": "dispatch", "detail": "422"}
    state = run_decide.RunState()
    for _ in range(10):
        act, state = decide_release(state, Done(Observe(), snapshot_with_release(release)))
        act, state = decide_release(state, Done(act, failed))
        if isinstance(act, run_decide.Assemble):
            break
    assert act == run_decide.Assemble(("request-1",), failure=failed)
    act, state = decide_release(state, Done(act, {"ok": True, "step": "stuck"}))
    assert state.assemble_fails == 0 and not isinstance(act, run_decide.Assemble)


def test_4304_a_snapshot_recorded_before_the_release_existed_has_none():
    snap = run_decide.snapshot("running", False, [], [])
    snap.pop("release")
    assert run_decide.Snapshot.of(snap).release is None


# --- cleanup・advance_assembly（GitHub・git・プランの呼び出しは Ports で差し替える） ------------------------------


def test_4304_cleanup_bump_closes_the_open_bump_pr_then_deletes_the_branch_on_the_recorded_head():
    hub = FakeReleasePorts(pulls={900: {"state": "open", "head": "c1"}}, branches={"release/v1.0.1": "c1"})
    assert ra.cleanup_bump(RECORD, hub.ports())[0] is True
    assert hub.calls == [("close", 900), ("delete", "release/v1.0.1", "c1")]


def test_4304_cleanup_bump_does_not_delete_a_branch_someone_stacked_commits_on():
    hub = FakeReleasePorts(pulls={900: {"state": "closed", "head": "c2"}}, branches={"release/v1.0.1": "c2"})
    done, reason = ra.cleanup_bump(RECORD, hub.ports())
    assert (done, hub.calls) == (False, [])
    assert "c2" in reason and "c1" in reason


def test_4304_cleanup_bump_stops_when_the_conditional_delete_is_refused():
    """先頭を比べた後に push されても、期待するコミットを条件にした削除が断る（その断りを片付けの失敗にする）。"""
    hub = FakeReleasePorts(pulls={900: {"state": "closed", "head": "c1"}}, branches={"release/v1.0.1": "c1"}, refuse_delete=True)
    assert ra.cleanup_bump(RECORD, hub.ports())[0] is False
    assert hub.calls == [("delete", "release/v1.0.1", "c1")]


@pytest.mark.parametrize(
    ("pulls", "branches"),
    [({900: {"state": "merged", "head": "c1"}}, {"release/v1.0.1": "c1"}), ({900: {"state": "closed", "head": "c1"}}, {})],
)
def test_4304_cleanup_bump_of_a_merged_pr_or_a_missing_branch_is_settled_without_deleting(pulls, branches):
    hub = FakeReleasePorts(pulls=pulls, branches=branches)
    assert ra.cleanup_bump(RECORD, hub.ports())[0] is True
    assert hub.calls == []


def test_4304_cleanup_bump_discards_the_local_work_the_remote_holds_and_tells_what_it_kept():
    hub = FakeReleasePorts(pulls={900: {"state": "closed", "head": "c2"}}, branches={"release/v1.0.1": "c2"})
    hub.left = "残した: 作業場所"
    done, reason = ra.cleanup_bump(RECORD, hub.ports())
    assert (done, hub.discarded) == (False, [("release/v1.0.1", ("c1", "c2"))])
    assert "残した: 作業場所" in reason
    merged = FakeReleasePorts(pulls={900: {"state": "merged", "head": "c1"}})
    assert ra.cleanup_bump(RECORD, merged.ports())[0] is True
    assert merged.discarded == [("release/v1.0.1", ("c1", "c1"))]


@pytest.fixture
def where(progress_url, root, opened):
    return place(progress_url, root, opened)


def test_4304_assembly_starts_with_the_record_and_dispatch_then_waits_for_the_pr_then_launches_the_plan(opened, where):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts()
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    later = release_request(opened, pid)
    started = read_plan(opened, pid).assemblies
    dispatched = {"step": "assemble", "generation": 1, "at": "t1"}
    assert started == ({"generation": 1, "batch": [first], "level": "", "after": 7, "prs": [], "dispatched": dispatched},)
    assert hub.calls == [("dispatch", "assemble", None)]
    # 版上げの PR が無く、実行が残っている間は待つ。起動の記録があるので、観測のたびに起動し直さない
    running = {**OWN_RUN, "status": "in_progress", "conclusion": None}
    hub.runs = [running]
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "wait"
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "wait"
    # 実行は起動の前の最新の実行より後のものに絞る
    assert hub.listed_after == [7, 7]
    hub.bump = dict(BUMP)
    # 実行が終わるまでは、開いた PR を自分のものと決めない
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "wait"
    hub.runs = [OWN_RUN]
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "launch"
    assert hub.calls == [("dispatch", "assemble", None), ("start", 1, (first,), None, 900, "release/v1.0.1", "c0")]
    hub.results[1] = {"status": None, "values": VALUES}
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "wait"
    # プランは提示の gate で終わる。中身は起動の値とステップごとの出力から取る
    hub.results[1] = PRESENTED
    hub.parents["c1"] = "c0"
    got = ra.advance_assembly(where, [first], hub.ports())
    view = read_plan(opened, pid)
    ready = view.requests[got["request"]]
    # 組み立ての間に届いたリクエストは並びに入らず、次の回の対象に残る
    assert ready.body == {
        "kind": RELEASE_READY,
        "generation": 1,
        "batch": [first],
        "pr": 900,
        "branch": "release/v1.0.1",
        "recorded_head": "c1",
        "material_file": "/s/material-draft.md",
        "material_sha256": "b" * 64,
        "questions_file": "/s/questions.json",
        "repo": "o/r",
        "head": "c1",
        "presentation": 11,
        "after": 0,
    }
    assert ra.phase(view) == {"phase": "ready", "batch": [first], "ready": got["request"]}
    assert later in ra.targets(view)
    assert [c[0] for c in hub.calls] == ["dispatch", "start"]


def test_4304_a_pr_found_without_the_dispatch_record_launches_the_plan_without_dispatching_again(opened, where):
    """起動した後、記録を書く前に落ちた: 開始の記録はあるのに起動の記録が無い。PR が見つかれば起動し直さない。"""
    pid = where["plan_id"]
    first = release_request(opened, pid)

    def down(inputs):
        raise ra.PortError("workflow を起動できない")

    got = ra.advance_assembly(where, [first], FakeReleasePorts().ports()._replace(dispatch=down))
    assert got == {"ok": False, "step": "start", "detail": "workflow を起動できない"}
    assert "dispatched" not in read_plan(opened, pid).assemblies[-1]
    hub = FakeReleasePorts(bump=dict(BUMP))
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "launch"
    assert [c[0] for c in hub.calls] == ["start"]


def test_4304_without_the_dispatch_record_or_a_pr_the_same_generation_is_dispatched_again(opened, where):
    pid = where["plan_id"]
    first = release_request(opened, pid)

    def down(inputs):
        raise ra.PortError("workflow を起動できない")

    ra.advance_assembly(where, [first], FakeReleasePorts().ports()._replace(dispatch=down))
    hub = FakeReleasePorts()
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "dispatch"
    assert hub.calls == [("dispatch", "assemble", None)]
    assert read_plan(opened, pid).assemblies[-1]["dispatched"]["generation"] == 1


def test_4304_assembly_runs_that_ended_without_a_pr_open_release_stuck(opened, where):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts()
    ra.advance_assembly(where, [first], hub.ports())
    hub.runs = [{**OWN_RUN, "conclusion": "failure"}]
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and stuck.body["step"] == "assemble"
    assert (stuck.body["pr"], stuck.body["branch"], stuck.body["recorded_head"]) == (None, None, None)
    assert [c[0] for c in hub.calls] == ["dispatch"]
    # 閉じると、片付ける版上げの記録が無いので、次の世代の組み立てへ進む
    close_request(opened, pid, got["request"])
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    assert read_plan(opened, pid).assemblies[-1]["generation"] == 2


def test_4304_a_plan_stopped_before_presenting_opens_release_stuck_with_the_recorded_head(opened, where):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts()
    assembled(opened, where, hub, first)
    # 書き足しの後の HEAD の親が組み立ての時点の HEAD でない（ほかの人が積んだ）ので、記録の HEAD を進めない
    steps = {"guide-head": {"state": "missing", "head": "x1"}}
    hub.results[1] = {"status": "stopped", "step": "material", "summary": "worker が止まった", "steps": steps, "values": VALUES}
    hub.parents["x1"] = "zz"
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert stuck.body == {
        "kind": ra.RELEASE_STUCK,
        "generation": 1,
        "batch": [first],
        "step": "material",
        "reason": "worker が止まった",
        "pr": 900,
        "branch": "release/v1.0.1",
        "recorded_head": "c0",
    }
    assert ra.phase(read_plan(opened, pid))["phase"] == "stuck"


def test_4304_the_recorded_head_advances_to_the_guide_push_and_the_stuck_branch_is_deleted_on_it(opened, where):
    """提示の前で止まっても、書き足しの push（親が組み立ての時点の HEAD）まで記録の HEAD を進め、組み直しで削除できる。"""
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts(pulls={900: {"state": "open", "head": "c1"}}, branches={"release/v1.0.1": "c1"})
    assembled(opened, where, hub, first)
    steps = {"guide-head": {"state": "missing", "head": "c1"}}
    hub.results[1] = {"status": "stopped", "step": "gate", "summary": "読み手役が止まった", "steps": steps, "values": VALUES}
    hub.parents["c1"] = "c0"
    got = ra.advance_assembly(where, [first], hub.ports())
    assert read_plan(opened, pid).requests[got["request"]].body["recorded_head"] == "c1"
    close_request(opened, pid, got["request"])
    hub.calls.clear()
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "cleanup"
    assert hub.calls == [("close", 900), ("delete", "release/v1.0.1", "c1")]


@pytest.mark.parametrize(
    "runs",
    [
        # 起動の記録の後の実行が失敗した・PR が成功した実行の間の外で作られた
        [{**OWN_RUN, "conclusion": "failure"}],
        [{**OWN_RUN, "updated_at": "2000-01-01T00:00:30Z"}],
    ],
)
def test_4304_a_bump_pr_not_made_by_the_dispatched_run_is_not_used(opened, where, runs):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts()
    ra.advance_assembly(where, [first], hub.ports())
    hub.bump, hub.runs = dict(BUMP), runs
    got = ra.advance_assembly(where, [first], hub.ports())
    body = read_plan(opened, pid).requests[got["request"]].body
    assert (body["kind"], body["pr"], body["branch"]) == (ra.RELEASE_STUCK, None, None)
    assert [c[0] for c in hub.calls] == ["dispatch"]


def test_4304_a_dispatched_run_that_stays_unlisted_is_told_once_and_the_generation_goes_on(opened, where):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts()
    ra.advance_assembly(where, [first], hub.ports())
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "wait"
    hub.late = True
    told = ra.advance_assembly(where, [first], hub.ports())["request"]
    assert ra.advance_assembly(where, [first], hub.ports())["request"] == told
    view = read_plan(opened, pid)
    assert view.requests[told].body["kind"] == ra.RELEASE_WAITING and ra.phase(view)["phase"] == "assembling"
    # 実行と版上げの PR が現れれば、同じ世代で進む
    hub.bump = dict(BUMP)
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "launch"


@pytest.mark.parametrize(("step", "expected"), [("guide", "c1"), ("guide-worktree", "c0")])
def test_4304_a_stop_after_the_guide_push_records_the_pushed_head(opened, where, step, expected):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts()
    assembled(opened, where, hub, first)
    hub.results[1] = {"status": "stopped", "step": step, "summary": "止まった", "steps": {}, "values": VALUES}
    hub.pushed, hub.parents["c1"] = "c1", "c0"
    got = ra.advance_assembly(where, [first], hub.ports())
    assert read_plan(opened, pid).requests[got["request"]].body["recorded_head"] == expected


@pytest.mark.parametrize("status", ["ok", "gate"])
def test_4304_a_plan_that_ended_without_the_present_output_is_stuck(opened, where, status):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts()
    assembled(opened, where, hub, first)
    steps = {k: v for k, v in STEPS.items() if k != "present"}
    hub.results[1] = {"status": status, "step": "reading", "summary": "質問が合わない", "steps": steps, "values": VALUES}
    hub.parents["c1"] = "c0"
    got = ra.advance_assembly(where, [first], hub.ports())
    assert got["step"] == "stuck"
    assert read_plan(opened, pid).requests[got["request"]].body["kind"] == ra.RELEASE_STUCK


def test_4304_reassembly_cleans_up_first_then_starts_the_next_generation_with_the_kept_level(opened, where):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts(pulls={900: {"state": "open", "head": "c1"}}, branches={"release/v1.0.1": "c1"})
    ready = ready_to_ask(opened, where, hub, first)
    close_request(opened, pid, ready, level="minor")
    hub.calls.clear()
    hub.bump = None
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "cleanup"
    assert hub.calls == [("close", 900), ("delete", "release/v1.0.1", "c1")]
    # 組み直しは次の世代で、前の世代のプランの結果を返さない
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    assert hub.calls[-1] == ("dispatch", "assemble", "minor")
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "wait"
    assert read_plan(opened, pid).assemblies[-1]["level"] == "minor"
    assert [c for c in hub.calls if c[0] == "dispatch"] == [("dispatch", "assemble", "minor")]


def test_4304_a_branch_with_stacked_commits_is_not_deleted_and_opens_release_stuck_before_reassembly(opened, where):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts(pulls={900: {"state": "open", "head": "c1"}}, branches={"release/v1.0.1": "c1"})
    ready = ready_to_ask(opened, where, hub, first)
    close_request(opened, pid, ready)
    hub.branches["release/v1.0.1"] = "c9"
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and stuck.body["step"] == "cleanup"
    assert (stuck.body["recorded_head"], stuck.body["current_head"], stuck.body["branch"]) == ("c1", "c9", "release/v1.0.1")
    assert "release/v1.0.1" in hub.branches
    # 止まりの間は組み立てへ進まない。ブランチが無くなった後に閉じると、組み立てへ進む
    assert ra.phase(read_plan(opened, pid))["phase"] == "stuck"
    del hub.branches["release/v1.0.1"]
    close_request(opened, pid, got["request"])
    hub.discarded.clear()
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    # リモートが片付いた後に始めるときも、手元に残った書き足しの作業場所とブランチを記録の HEAD までで片付ける
    assert hub.discarded == [("release/v1.0.1", ("c1",))]


def test_4304_assembly_with_another_batch_or_outside_its_phase_is_stale(opened, where):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts()
    assert ra.advance_assembly(where, ["request-9"], hub.ports())["stale"] is True
    ready_to_ask(opened, where, hub, first)
    assert ra.advance_assembly(where, [first], hub.ports())["stale"] is True
    assert [c[0] for c in hub.calls] == ["dispatch", "start"]


def test_4304_an_unreachable_port_while_waiting_is_returned_as_a_failure_without_writing(opened, where):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts()
    ra.advance_assembly(where, [first], hub.ports())

    def down():
        raise ra.PortError("GitHub を読めない")

    got = ra.advance_assembly(where, [first], hub.ports()._replace(open_bump=down))
    assert got == {"ok": False, "step": "assemble", "detail": "GitHub を読めない"}
    assert ra.phase(read_plan(opened, pid))["phase"] == "assembling"


def test_4304_reads_failing_after_the_dispatch_tell_once_and_keep_the_generation(opened, where):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts()
    ra.advance_assembly(where, [first], hub.ports())
    failed = {"ok": False, "step": "assemble", "detail": "GitHub を読めない"}
    told = ra.give_up(where, [first], failed)["request"]
    assert ra.give_up(where, [first], failed)["request"] == told
    view = read_plan(opened, pid)
    assert view.requests[told].body["kind"] == ra.RELEASE_WAITING and ra.phase(view)["phase"] == "assembling"
    # 読めるようになれば同じ世代の版上げの PR でプランを起動し、提示まで進んだら知らせを閉じる
    hub.bump = dict(BUMP)
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "launch"
    hub.results[1] = PRESENTED
    hub.parents["c1"] = "c0"
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "ready"
    assert read_plan(opened, pid).requests[told].closed is not None


def test_4304_a_bump_pr_open_before_the_assembly_is_neither_used_nor_cleaned_up(opened, where):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts(pulls={900: {"state": "open", "head": "c0"}}, branches={"release/v1.0.1": "c0"}, bump=dict(BUMP))
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and (stuck.body["pr"], stuck.body["branch"]) == (None, None)
    assert hub.calls == [] and read_plan(opened, pid).assemblies == ()


def test_4304_giving_up_a_failing_launch_opens_release_stuck_with_the_bump_to_clean_up(opened, where):
    pid = where["plan_id"]
    first = release_request(opened, pid)
    hub = FakeReleasePorts()
    ra.advance_assembly(where, [first], hub.ports())
    hub.bump = dict(BUMP)

    def down(launch):
        raise ra.PortError("プランを組めない")

    failed = ra.advance_assembly(where, [first], hub.ports()._replace(start_plan=down))
    got = ra.give_up(where, [first], failed)
    body = read_plan(opened, pid).requests[got["request"]].body
    assert (body["kind"], body["step"], body["reason"]) == (ra.RELEASE_STUCK, "launch", "プランを組めない")
    assert (body["pr"], body["branch"], body["recorded_head"]) == (900, "release/v1.0.1", "c0")
    assert ra.phase(read_plan(opened, pid))["phase"] == "stuck"


# --- まとめたリリースの観測と耐久ステップ（#4304 の Task 10） ---------------------------------------------------------


class _Strategy:
    def __init__(self, section):
        self.section = section


def _plan_view():
    request = lane.Request("request-1", "a", {"kind": RELEASE_KIND}, "理由")
    return lane.PlanView("m", "p", lane.RUNNING, (), {}, None, requests={"request-1": request})


def test_4304_the_read_carries_the_release_phase_only_for_an_assemblable_repository(monkeypatch, tmp_path):
    monkeypatch.setattr(command, "strategy", lambda cwd: _Strategy(SECTION))
    assert ra.observed_phase(_plan_view(), tmp_path) == {"phase": "none", "batch": ["request-1"], "ready": None}
    unfit = {**SECTION, "merge": {"actor": "human"}}
    monkeypatch.setattr(command, "strategy", lambda cwd: _Strategy(unfit))
    assert ra.observed_phase(_plan_view(), tmp_path) is None


def test_4304_a_repository_whose_settings_cannot_be_read_is_not_assembled(monkeypatch, tmp_path):
    def unreadable(cwd):
        raise command.FactUnknown("ブランチ戦略の設定を読めない")

    monkeypatch.setattr(command, "strategy", unreadable)
    assert ra.observed_phase(_plan_view(), tmp_path) is None


def test_4304_a_place_outside_a_git_repository_is_not_assembled(tmp_path):
    assert ra.observed_phase(_plan_view(), tmp_path) is None


def test_4304_perform_hands_the_assemble_act_to_the_durable_step(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(run_assemble, "assemble_release", lambda spec, batch, base: seen.append(batch) or {"ok": True, "step": "wait"})
    monkeypatch.setattr(run, "record_dir", lambda cwd, plan: tmp_path / plan)
    done = run._perform({"cwd": str(tmp_path), "plan": "p"}, run_decide.Assemble(("request-1", "request-2")))
    assert seen == [["request-1", "request-2"]] and done.value == {"ok": True, "step": "wait"}


def test_4304_an_assemble_whose_ports_cannot_be_made_fails_without_writing(monkeypatch, tmp_path):
    def broken(spec, base):
        raise ra.PortError("リモートの名前を読めない")

    monkeypatch.setattr(release_ports, "real_ports", broken)
    got = run_assemble.assemble_release({"cwd": str(tmp_path), "plan": "p"}, ["request-1"], str(tmp_path / "p"))
    assert got == {"ok": False, "step": "assemble", "detail": "リモートの名前を読めない"}


# --- #5119: 未マージのスプリントの PR を渡して組み立てる ---------------------------------------------------

H1, H2 = "1" * 40, "2" * 40


def _pr(state="open", head=H1):
    return {"state": state, "head": head}


def _bundled(st, pid, number, head=H1, lane_name="a"):
    """スプリントの PR `number` を HEAD `head` で保存した、リリースのリクエスト。"""
    body = {"kind": RELEASE_KIND, "lane": lane_name, "prs": [number], "heads": {str(number): head}}
    from ndf.progress import plan as _plan

    with store.transaction(st) as conn:
        return _plan.open_request(conn, pid, body, "理由", "organizer")


def _bundle_ports(**kw):
    from strategy_fixture import section

    from ndf.core.branch_strategy import Strategy

    return FakeReleasePorts(strategy=Strategy(section("plugin")), **kw)


def _unsupported(**merge):
    from strategy_fixture import section

    from ndf.core.branch_strategy import Strategy

    got = section("plugin")
    got["merge"].update(merge)
    return Strategy(got)


def _reqs(*pairs):
    return {k: _req(k, RELEASE_KIND, body=body) for k, body in pairs}


def _kinds(view, kind):
    return [r for r in view.requests.values() if r.body.get("kind") == kind]


def test_5119_bundle_of_splits_by_state_and_head():
    reqs = _reqs(
        ("a", {"prs": [1], "heads": {"1": H1}}),
        ("b", {"prs": [2], "heads": {"2": H1}}),
        ("c", {"prs": [3], "heads": {"3": H1}}),
        ("d", {"prs": [4]}),
        ("e", {"prs": [5], "heads": {"5": H1}}),
    )
    pulls = {1: _pr(), 2: _pr(head=H2), 3: _pr("merged", H2), 4: _pr(), 5: None}
    got = ra.bundle_of(reqs, ["a", "b", "c", "d", "e"], pulls)
    assert got.prs == (f"1@{H1}",)
    assert got.kept == ("a", "c")
    assert set(got.returned) == {"b", "d", "e"}
    assert f"#2 の HEAD が {H1} から {H2} へ動いた" == got.returned["b"]
    assert "HEAD を保存していない" in got.returned["d"]


def test_5119_bundle_of_leaves_prs_empty_when_every_pr_is_merged():
    reqs = _reqs(("a", {"prs": [1], "heads": {"1": H1}}), ("b", {"prs": [2]}))
    got = ra.bundle_of(reqs, ["a", "b"], {1: _pr("merged", H2), 2: _pr("merged", H2)})
    assert (got.prs, got.returned, got.kept) == ((), {}, ("a", "b"))


def test_5119_start_queries_each_pr_once_and_sends_the_pinned_prs(opened, where):
    pid = where["plan_id"]
    first, second = _bundled(opened, pid, 10), _bundled(opened, pid, 11, lane_name="b")
    hub = _bundle_ports(pulls={10: _pr(), 11: _pr(head=H1)})
    assert ra.advance_assembly(where, [first, second], hub.ports())["step"] == "start"
    assert sorted(hub.pull_calls) == [10, 11]
    assert hub.dispatched[0]["prs"] == f"10@{H1} 11@{H1}"
    assert read_plan(opened, pid).assemblies[0]["prs"] == [f"10@{H1}", f"11@{H1}"]


def test_5119_a_pr_already_in_main_is_not_sent(opened, where):
    pid = where["plan_id"]
    first, second = _bundled(opened, pid, 10), _bundled(opened, pid, 11, lane_name="b")
    hub = _bundle_ports(pulls={10: _pr("merged", H2), 11: _pr()})
    ra.advance_assembly(where, [first, second], hub.ports())
    assert hub.dispatched[0]["prs"] == f"11@{H1}"
    assert read_plan(opened, pid).assemblies[0]["batch"] == [first, second]


def test_5119_every_pr_in_main_is_assembled_as_before_without_prs(opened, where):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    # 古い写しで `prs` を受けられなくても、すべて入っていれば起動できる（受け入れ条件 9）
    hub = FakeReleasePorts(pulls={10: _pr("merged", H2)}, inputs=())
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    assert hub.dispatched[0]["prs"] is None
    assert read_plan(opened, pid).assemblies[0]["prs"] == []


def test_5119_a_moved_pr_returns_its_request_without_stuck_and_the_rest_is_assembled(opened, where):
    pid = where["plan_id"]
    first, second = _bundled(opened, pid, 10), _bundled(opened, pid, 11, lane_name="b")
    hub = _bundle_ports(pulls={10: _pr(head=H2), 11: _pr()})
    assert ra.advance_assembly(where, [first, second], hub.ports())["step"] == "start"
    view = read_plan(opened, pid)
    assert view.requests[first].release["result"] == "returned"
    assert f"{H1} から {H2}" in view.requests[first].release["reason"]
    assert view.assemblies[0]["batch"] == [second]
    assert hub.dispatched[0]["prs"] == f"11@{H1}"
    assert not _kinds(view, ra.RELEASE_STUCK)


def test_5119_every_request_returned_writes_no_generation_and_dispatches_nothing(opened, where):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr(head=H2)})
    got = ra.advance_assembly(where, [first], hub.ports())
    view = read_plan(opened, pid)
    assert got["returned"] == [first] and view.assemblies == () and hub.dispatched == []
    assert view.requests[first].release["result"] == "returned"
    assert ra.phase(view) == {"phase": "none", "batch": [], "ready": None}


@pytest.mark.parametrize("merge", [{"commit": "squash"}, {"commit": "rebase"}])
def test_5119_an_unsupported_setting_with_an_unmerged_pr_opens_stuck_and_sends_nothing(opened, where, merge):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = FakeReleasePorts(pulls={10: _pr()}, strategy=_unsupported(**merge))
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and "先にマージ" in stuck.body["reason"]
    assert hub.dispatched == []


def test_5119_a_workflow_without_the_prs_input_opens_stuck_with_the_guide(opened, where):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr()}, inputs={"step", "level"})
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and ra.WORKFLOW_GUIDE in stuck.body["reason"]
    assert hub.dispatched == [] and read_plan(opened, pid).assemblies == ()


def _ended_without_pr(opened, where, hub, *batch):
    """開始と起動の後、実行が PR を作らずに終わったところまで進める。"""
    assert ra.advance_assembly(where, list(batch), hub.ports())["step"] == "start"
    hub.runs = [OWN_RUN]


def test_5119_runs_ended_without_a_pr_restart_with_the_requests_that_did_not_move(opened, where):
    pid = where["plan_id"]
    first, second = _bundled(opened, pid, 10), _bundled(opened, pid, 11, lane_name="b")
    hub = _bundle_ports(pulls={10: _pr(), 11: _pr()})
    _ended_without_pr(opened, where, hub, first, second)
    hub.pulls[10] = _pr(head=H2)
    got = ra.advance_assembly(where, [first, second], hub.ports())
    view = read_plan(opened, pid)
    assert got["step"] == "restart" and not _kinds(view, ra.RELEASE_STUCK)
    assert view.requests[first].release["result"] == "returned"
    assert [a["generation"] for a in view.assemblies] == [1, 2]
    assert (view.assemblies[1]["batch"], view.assemblies[1]["prs"]) == ([second], [f"11@{H1}"])
    assert hub.dispatched[-1]["prs"] == f"11@{H1}"


def test_5119_a_restart_with_nothing_left_writes_only_the_returned(opened, where):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr()})
    _ended_without_pr(opened, where, hub, first)
    hub.pulls[10] = _pr(head=H2)
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "restart"
    view = read_plan(opened, pid)
    assert len(view.assemblies) == 1 and len(hub.dispatched) == 1
    assert ra.phase(view)["phase"] == "none"


def test_5119_runs_ended_without_a_pr_and_nothing_moved_still_open_stuck(opened, where):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr()})
    _ended_without_pr(opened, where, hub, first)
    got = ra.advance_assembly(where, [first], hub.ports())
    assert read_plan(opened, pid).requests[got["request"]].body["kind"] == ra.RELEASE_STUCK


def test_5119_an_unstarted_generation_written_before_prs_existed_is_regenerated(opened, where):
    from ndf.progress import model, plan as _plan

    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    with store.transaction(opened) as conn:
        old = {"generation": 1, "batch": [first], "level": "", "after": 7}
        _plan._append(conn, pid, [model.EventDraft("release_assembly_started", "workflow", "1", payload=old)])
    hub = _bundle_ports(pulls={10: _pr()})
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "restart"
    view = read_plan(opened, pid)
    assert "prs" not in view.assemblies[0]
    assert view.assemblies[-1]["generation"] == 2 and view.assemblies[-1]["prs"] == [f"10@{H1}"]
    assert hub.dispatched[0]["prs"] == f"10@{H1}"


def test_5119_reassembling_from_a_generation_that_is_no_longer_the_latest_writes_nothing(opened, where):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr()})
    ra.advance_assembly(where, [first], hub.ports())
    started = read_plan(opened, pid).assemblies[-1]
    stale = {**started, "generation": 9}
    got = ra._reassemble(where, stale, ra.Bundle((), {first: "動いた"}, ()), hub.ports())
    view = read_plan(opened, pid)
    assert got["stale"] is True and view.requests[first].release is None and len(view.assemblies) == 1
