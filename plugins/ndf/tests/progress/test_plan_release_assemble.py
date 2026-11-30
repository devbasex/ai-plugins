"""まとめたリリースの組み立ての判断（#4304 の詳細設計の「まとめたリリースの組み立て」の処理の手順の表）と、組み直しの桁。

判断の関数は外を呼ばないので、計画の記録は畳み込みの結果（`lane.PlanView`）を直に作って渡す。組み直しの桁
（`close_request` の `level` と `ndf lanes request close --level`）は計画のステートマシンへ書いて確かめる。
"""

from __future__ import annotations

import copy
import json

import pytest
from plan_decls import REPO, doc
from plan_decls import decl as _decl
from result_json import last_result

from ndf import contracts
from ndf.contracts import causes
from ndf.progress import lane, plan, store
from ndf.progress.plan import RELEASE_KIND, RELEASE_READY
from ndf.progress.plan import cli as plan_cli
from ndf.progress.plan import release_assemble as ra
from ndf.progress.plan import run_decide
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


@pytest.mark.parametrize(
    ("seen", "expected"),
    [
        ({"unsettled": True, "started": False, "status": None}, "cleanup"),
        ({"unsettled": True, "started": True, "status": None}, "cleanup"),
        ({"unsettled": False, "started": False, "status": None}, "start"),
        ({"unsettled": False, "started": True, "status": None}, "wait"),
        ({"unsettled": False, "started": True, "status": "ok"}, "ready"),
        ({"unsettled": False, "started": True, "status": "stopped"}, "stuck"),
    ],
)
def test_next_assembly_follows_the_table(seen, expected):
    assert ra.next_assembly(seen) == expected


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


def _plan(st):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, doc(_decl("a", [[1]]), rules=["develop へ出す"]), True)


def _read(st, pid):
    with store.transaction(st) as conn:
        return lane.read_plan(conn, pid)[0]


def _file(path, body):
    path.write_text(json.dumps(body), encoding="utf-8")
    return str(path)


def _cli(capsys, *argv):
    code = plan_cli.main(list(argv))
    return code, last_result(capsys.readouterr().out)


def test_closing_a_release_ready_with_a_level_keeps_the_level(opened):
    """組み直す `release_ready` を桁を付けて閉じると、閉じる事象に桁が載る（#4304 の決定 11）。"""
    pid = _plan(opened)
    with store.transaction(opened) as conn:
        ready = plan.open_request(conn, pid, {"kind": plan.RELEASE_READY, "batch": []}, "承認を問う", "workflow")
        plain = plan.open_request(conn, pid, {"kind": plan.RELEASE_READY, "batch": []}, "承認を問う", "workflow")
        plan.close_request(conn, pid, ready, "minor で組み直す", level="minor")
        plan.close_request(conn, pid, plain, "HEAD が動いた")
    view = _read(opened, pid)
    assert (view.requests[ready].level, view.requests[plain].level) == ("minor", None)


@pytest.mark.parametrize(("kind", "level"), [("lane_question", "minor"), (plan.RELEASE_READY, "huge")])
def test_a_level_is_refused_off_a_release_ready_or_out_of_the_words(opened, refused, kind, level):
    pid = _plan(opened)
    with store.transaction(opened) as conn:
        key = plan.open_request(conn, pid, {"kind": kind}, "問う", "workflow")
    assert "--level" in refused(opened, lambda conn: plan.close_request(conn, pid, key, "閉じる", level=level))
    view = _read(opened, pid)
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

POLICY = run_decide.Policy(poll=30.0, attempts=2)


def _snapshot(release, state="running", wakeable=(), overlaps=()):
    snap = run_decide.snapshot(state, False, list(wakeable), [["a", "r1", "s1"]])
    snap = run_decide.with_halts(run_decide.with_stalls(snap, []), [])
    return run_decide.with_release(run_decide.with_progress(snap, [], list(overlaps)), release)


def _decide(state, done):
    nxt = run_decide.decide(POLICY, state, done)
    return nxt.act, nxt.state


@pytest.mark.parametrize("now", ["none", "assembling"])
def test_4304_assemble_follows_the_order_and_comes_before_the_launch(now):
    release = {"phase": now, "batch": ["request-1"], "ready": None}
    act, state = _decide(run_decide.RunState(), Done(Observe(), _snapshot(release, wakeable=[["c", "r1"]], overlaps=["q1"])))
    assert act == run_decide.Order("q1")
    act, state = _decide(state, Done(act, {"closed": True}))
    assert act == run_decide.Assemble(("request-1",))
    # 1 回の観測に 1 回だけ出し、次は今のとおり起動へ進む
    act, state = _decide(state, Done(act, {"ok": True, "step": "start"}))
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
    act, _ = _decide(run_decide.RunState(), Done(Observe(), _snapshot(release)))
    assert act == Sleep(30.0)


@pytest.mark.parametrize("plan_state", ["paused", "cancelled"])
def test_4304_a_plan_that_is_not_running_does_not_assemble(plan_state):
    release = {"phase": "none", "batch": ["request-1"], "ready": None}
    act, _ = _decide(run_decide.RunState(), Done(Observe(), _snapshot(release, state=plan_state)))
    assert not isinstance(act, run_decide.Assemble)


def test_4304_an_assemble_the_plan_could_not_take_leads_to_reading_again():
    release = {"phase": "assembling", "batch": ["request-1"], "ready": None}
    act, state = _decide(run_decide.RunState(), Done(Observe(), _snapshot(release)))
    act, state = _decide(state, Done(act, {"stale": True}))
    assert isinstance(act, Observe)


def test_4304_a_failed_assemble_is_kept_as_an_error_and_tried_on_the_next_read():
    release = {"phase": "none", "batch": ["request-1"], "ready": None}
    act, state = _decide(run_decide.RunState(), Done(Observe(), _snapshot(release)))
    act, state = _decide(state, Done(act, {"ok": False, "detail": "GitHub を読めない"}))
    assert act == Sleep(30.0)
    assert state.errors == ("assemble: GitHub を読めない",)
    act, _ = _decide(state, Done(Observe(), _snapshot(release)))
    assert act == run_decide.Assemble(("request-1",))


def test_4304_a_snapshot_recorded_before_the_release_existed_has_none():
    snap = run_decide.snapshot("running", False, [], [])
    snap.pop("release")
    assert run_decide.Snapshot.of(snap).release is None


# --- cleanup・advance_assembly（GitHub・git・プランの呼び出しは Ports で差し替える） ------------------------------


class _Hub:
    """差し替えた外への呼び出し（`ra.Ports`）。PR の状態とブランチの先頭を持ち、呼ばれた順を `calls` に残す。"""

    def __init__(self, pulls=None, branches=None, results=None, refuse_delete=False):
        self.pulls = dict(pulls or {})
        self.branches = dict(branches or {})
        self.results = dict(results or {})
        self.refuse_delete = refuse_delete
        self.calls = []

    def ports(self):
        return ra.Ports(
            start_plan=lambda launch: self.calls.append(("start", launch["generation"], tuple(launch["batch"]), launch["level"])),
            plan_result=lambda generation: self.results.get(generation),
            pull=lambda number: self.pulls.get(number),
            close_pull=self._close,
            branch_head=lambda branch: self.branches.get(branch),
            delete_branch=self._delete,
        )

    def _close(self, number):
        self.calls.append(("close", number))
        self.pulls[number] = {**self.pulls[number], "state": "closed"}

    def _delete(self, branch, commit):
        self.calls.append(("delete", branch, commit))
        if self.refuse_delete or self.branches.get(branch) != commit:
            return False
        del self.branches[branch]
        return True


RECORD = {"pr": 900, "branch": "release/v1.0.1", "recorded_head": "c1"}


def test_4304_cleanup_bump_closes_the_open_bump_pr_then_deletes_the_branch_on_the_recorded_head():
    hub = _Hub(pulls={900: {"state": "open", "head": "c1"}}, branches={"release/v1.0.1": "c1"})
    assert ra.cleanup_bump(RECORD, hub.ports())[0] is True
    assert hub.calls == [("close", 900), ("delete", "release/v1.0.1", "c1")]


def test_4304_cleanup_bump_does_not_delete_a_branch_someone_stacked_commits_on():
    hub = _Hub(pulls={900: {"state": "closed", "head": "c2"}}, branches={"release/v1.0.1": "c2"})
    done, reason = ra.cleanup_bump(RECORD, hub.ports())
    assert (done, hub.calls) == (False, [])
    assert "c2" in reason and "c1" in reason


def test_4304_cleanup_bump_stops_when_the_conditional_delete_is_refused():
    """先頭を比べた後に push されても、期待するコミットを条件にした削除が断る（その断りを片付けの失敗にする）。"""
    hub = _Hub(pulls={900: {"state": "closed", "head": "c1"}}, branches={"release/v1.0.1": "c1"}, refuse_delete=True)
    assert ra.cleanup_bump(RECORD, hub.ports())[0] is False
    assert hub.calls == [("delete", "release/v1.0.1", "c1")]


@pytest.mark.parametrize(
    ("pulls", "branches"),
    [({900: {"state": "merged", "head": "c1"}}, {"release/v1.0.1": "c1"}), ({900: {"state": "closed", "head": "c1"}}, {})],
)
def test_4304_cleanup_bump_of_a_merged_pr_or_a_missing_branch_is_settled_without_deleting(pulls, branches):
    hub = _Hub(pulls=pulls, branches=branches)
    assert ra.cleanup_bump(RECORD, hub.ports())[0] is True
    assert hub.calls == []


@pytest.fixture
def where(progress_url, root, opened):
    """計画（レーン a）を作り、`advance_assembly` へ渡す保存先の値を返す。"""
    pid = _plan(opened)
    return {"url": progress_url, "root": str(root), "plan_id": pid, "plan": "p"}


def _open(st, pid, body, actor="workflow"):
    with store.transaction(st) as conn:
        return plan.open_request(conn, pid, body, "理由", actor)


def _release(st, pid, lane_name="a"):
    return _open(st, pid, {"kind": RELEASE_KIND, "lane": lane_name, "pr": 10}, "organizer")


def _close(st, pid, key, level=None):
    with store.transaction(st) as conn:
        plan.close_request(conn, pid, key, "閉じる", level=level)


OUTPUTS = {
    "bump_pr": 900,
    "branch": "release/v1.0.1",
    "assembled_head": "c0",
    "guide_head": "c1",
    "guide_parent": "c0",
    "material_file": "/tmp/m.md",
    "questions_file": "/tmp/q.json",
    "head": "c1",
    "material_sha256": "sha",
}


def test_4304_assembly_starts_with_the_record_then_waits_then_opens_release_ready(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub()
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    later = _release(opened, pid)
    view = _read(opened, pid)
    assert view.assemblies == ({"generation": 1, "batch": [first], "level": ""},)
    assert hub.calls == [("start", 1, (first,), None)]
    hub.results[1] = {"status": None}
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "wait"
    hub.results[1] = {"status": "ok", "outputs": OUTPUTS}
    got = ra.advance_assembly(where, [first], hub.ports())
    view = _read(opened, pid)
    ready = view.requests[got["request"]]
    # 組み立ての間に届いたリクエストは並びに入らず、次の回の対象に残る
    assert ready.body == {
        "kind": RELEASE_READY,
        "generation": 1,
        "batch": [first],
        "pr": 900,
        "branch": "release/v1.0.1",
        "recorded_head": "c1",
        "material_file": "/tmp/m.md",
        "questions_file": "/tmp/q.json",
        "head": "c1",
        "material_sha256": "sha",
    }
    assert ra.phase(view) == {"phase": "ready", "batch": [first], "ready": got["request"]}
    assert later in ra.targets(view)
    assert hub.calls == [("start", 1, (first,), None)]


def test_4304_a_plan_stopped_before_presenting_opens_release_stuck_with_the_recorded_head(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub()
    ra.advance_assembly(where, [first], hub.ports())
    # 手引きの書き足しの push は親が組み立ての時点の HEAD でないので、記録の HEAD を進めない
    outputs = {"bump_pr": 900, "branch": "release/v1.0.1", "assembled_head": "c0", "guide_head": "x1", "guide_parent": "zz"}
    hub.results[1] = {"status": "stopped", "step": "guide", "summary": "worker が止まった", "outputs": outputs}
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = _read(opened, pid).requests[got["request"]]
    assert stuck.body == {
        "kind": ra.RELEASE_STUCK,
        "generation": 1,
        "batch": [first],
        "step": "guide",
        "reason": "worker が止まった",
        "pr": 900,
        "branch": "release/v1.0.1",
        "recorded_head": "c0",
    }
    assert ra.phase(_read(opened, pid))["phase"] == "stuck"


def test_4304_reassembly_cleans_up_first_then_starts_the_next_generation_with_the_kept_level(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub(pulls={900: {"state": "open", "head": "c1"}}, branches={"release/v1.0.1": "c1"})
    ra.advance_assembly(where, [first], hub.ports())
    hub.results[1] = {"status": "ok", "outputs": OUTPUTS}
    ready = ra.advance_assembly(where, [first], hub.ports())["request"]
    _close(opened, pid, ready, level="minor")
    hub.calls.clear()
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "cleanup"
    assert hub.calls == [("close", 900), ("delete", "release/v1.0.1", "c1")]
    # 組み直しは次の世代の実行で、前の実行の結果を返さない
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    assert hub.calls[-1] == ("start", 2, (first,), "minor")
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    hub.results[2] = {"status": None}
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "wait"
    assert [c for c in hub.calls if c[0] == "start"] == [("start", 2, (first,), "minor"), ("start", 2, (first,), "minor")]
    assert _read(opened, pid).assemblies[-1] == {"generation": 2, "batch": [first], "level": "minor"}


def test_4304_a_branch_with_stacked_commits_is_not_deleted_and_opens_release_stuck_before_reassembly(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub(pulls={900: {"state": "open", "head": "c1"}}, branches={"release/v1.0.1": "c1"})
    ra.advance_assembly(where, [first], hub.ports())
    hub.results[1] = {"status": "ok", "outputs": OUTPUTS}
    ready = ra.advance_assembly(where, [first], hub.ports())["request"]
    _close(opened, pid, ready)
    hub.branches["release/v1.0.1"] = "c9"
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = _read(opened, pid).requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and stuck.body["step"] == "cleanup"
    assert (stuck.body["recorded_head"], stuck.body["current_head"], stuck.body["branch"]) == ("c1", "c9", "release/v1.0.1")
    assert "release/v1.0.1" in hub.branches
    # 止まりの間は組み立てへ進まない。ブランチが無くなった後に閉じると、組み立てへ進む
    assert ra.phase(_read(opened, pid))["phase"] == "stuck"
    del hub.branches["release/v1.0.1"]
    _close(opened, pid, got["request"])
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"


def test_4304_assembly_with_another_batch_or_outside_its_phase_is_stale(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub()
    assert ra.advance_assembly(where, ["request-9"], hub.ports())["stale"] is True
    ra.advance_assembly(where, [first], hub.ports())
    hub.results[1] = {"status": "ok", "outputs": OUTPUTS}
    ra.advance_assembly(where, [first], hub.ports())
    assert ra.advance_assembly(where, [first], hub.ports())["stale"] is True
    assert [c for c in hub.calls if c[0] == "start"] == [("start", 1, (first,), None)]


def test_4304_an_unreachable_port_is_returned_as_a_failure_without_writing(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)

    def down(launch):
        raise ra.PortError("プランを起動できない")

    got = ra.advance_assembly(where, [first], _Hub().ports()._replace(start_plan=down))
    assert got == {"ok": False, "step": "start", "detail": "プランを起動できない"}
    # 開始の記録は書いたまま残り、次の呼び出しは同じ世代のプランを起動し直す
    hub = _Hub()
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    assert hub.calls == [("start", 1, (first,), None)]
