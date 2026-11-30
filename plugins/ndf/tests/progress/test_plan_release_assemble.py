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
from ndf.contracts import causes, worker_kinds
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


def test_4304_assemble_failures_in_a_row_end_in_giving_up():
    release = {"phase": "none", "batch": ["request-1"], "ready": None}
    failed = {"ok": False, "step": "dispatch", "detail": "422"}
    state = run_decide.RunState()
    for _ in range(10):
        act, state = _decide(state, Done(Observe(), _snapshot(release)))
        act, state = _decide(state, Done(act, failed))
        if isinstance(act, run_decide.Assemble):
            break
    assert act == run_decide.Assemble(("request-1",), failure=failed)
    act, state = _decide(state, Done(act, {"ok": True, "step": "stuck"}))
    assert state.assemble_fails == 0 and not isinstance(act, run_decide.Assemble)


def test_4304_a_snapshot_recorded_before_the_release_existed_has_none():
    snap = run_decide.snapshot("running", False, [], [])
    snap.pop("release")
    assert run_decide.Snapshot.of(snap).release is None


# --- cleanup・advance_assembly（GitHub・git・プランの呼び出しは Ports で差し替える） ------------------------------


class _Hub:
    """差し替えた外への呼び出し（`ra.Ports`）。PR の状態・ブランチの先頭・開いた版上げの PR・CD の実行・プランの結果を持ち、
    呼ばれた順を `calls` に残す。"""

    def __init__(self, pulls=None, branches=None, results=None, refuse_delete=False, bump=None, runs=(), parents=None):
        self.pulls = dict(pulls or {})
        self.branches = dict(branches or {})
        self.results = dict(results or {})
        self.refuse_delete = refuse_delete
        self.bump = bump
        self.runs = list(runs)
        self.parents = dict(parents or {})
        self.calls = []
        self.discarded = []
        self.left = ""
        self.pushed = None

    def ports(self):
        return ra.Ports(
            dispatch=self._dispatch,
            # 版上げの PR があり、実行を指定していなければ、その PR を作った実行を返す
            cd_runs=lambda at: self.runs if self.runs or self.bump is None else [OWN_RUN],
            open_bump=lambda: self.bump,
            start_plan=self._start,
            plan_result=lambda generation: self.results.get(generation),
            parent=lambda commit: self.parents.get(commit),
            pull=lambda number: self.pulls.get(number),
            close_pull=self._close,
            branch_head=lambda branch: self.branches.get(branch),
            delete_branch=self._delete,
            discard_local=self._discard,
            pushed_head=lambda branch: self.pushed,
        )

    def _discard(self, branch, published):
        self.discarded.append((branch, tuple(published)))
        return self.left

    def _dispatch(self, inputs):
        self.calls.append(("dispatch", inputs["step"], inputs["level"]))
        return f"t{len(self.calls)}"

    def _start(self, launch):
        made = (launch["pr"], launch["branch"], launch["assembled_head"])
        self.calls.append(("start", launch["generation"], tuple(launch["batch"]), launch["level"], *made))

    def _close(self, number):
        self.calls.append(("close", number))
        self.pulls[number] = {**self.pulls[number], "state": "closed"}
        if self.bump is not None and self.bump["pr"] == number:
            self.bump = None

    def _delete(self, branch, commit):
        self.calls.append(("delete", branch, commit))
        if self.refuse_delete or self.branches.get(branch) != commit:
            return False
        del self.branches[branch]
        return True


# `BUMP` の PR を作った、成功した組み立ての実行
OWN_RUN = {"status": "completed", "conclusion": "success", "created_at": "2000-01-01T00:00:00Z", "updated_at": "2000-01-01T00:02:00Z"}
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


def test_4304_cleanup_bump_discards_the_local_work_the_remote_holds_and_tells_what_it_kept():
    hub = _Hub(pulls={900: {"state": "closed", "head": "c2"}}, branches={"release/v1.0.1": "c2"})
    hub.left = "残した: 作業場所"
    done, reason = ra.cleanup_bump(RECORD, hub.ports())
    assert (done, hub.discarded) == (False, [("release/v1.0.1", ("c1", "c2"))])
    assert "残した: 作業場所" in reason
    merged = _Hub(pulls={900: {"state": "merged", "head": "c1"}})
    assert ra.cleanup_bump(RECORD, merged.ports())[0] is True
    assert merged.discarded == [("release/v1.0.1", ("c1", "c1"))]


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


BUMP = {"pr": 900, "branch": "release/v1.0.1", "head": "c0", "created_at": "2000-01-01T00:01:00Z"}
VALUES = {"pr": 900, "branch": "release/v1.0.1", "assembled_head": "c0"}
MATERIAL = {"path": "/s/material-draft.md", "sha256": "a" * 64, "file_sha256": "b" * 64}
# 提示まで進んだプランのステップごとの出力（書き足しの後の HEAD は c1 で、その親は組み立ての時点の HEAD c0）
STEPS = {
    "guide-head": {"state": "missing", "head": "c1"},
    "gate": {"questions": "/s/gate/questions.json", "head": "c1", "material": MATERIAL},
    "reading": {"questions": "/s/questions.json"},
    "present": {"head": "c1"},
}
PRESENTED = {"status": "gate", "step": "present", "summary": "提示した", "steps": STEPS, "values": VALUES}


def _assembled(st, where, hub, *batch):
    """開始と起動の後、版上げの PR を見つけてプランを起動したところまで進める（呼び出しは 2 回）。"""
    assert ra.advance_assembly(where, list(batch), hub.ports())["step"] == "start"
    hub.bump = dict(BUMP)
    assert ra.advance_assembly(where, list(batch), hub.ports())["step"] == "launch"


def _ready(st, where, hub, first):
    _assembled(st, where, hub, first)
    hub.results[1] = PRESENTED
    hub.parents["c1"] = "c0"
    return ra.advance_assembly(where, [first], hub.ports())["request"]


def test_4304_assembly_starts_with_the_record_and_dispatch_then_waits_for_the_pr_then_launches_the_plan(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub()
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    later = _release(opened, pid)
    started = _read(opened, pid).assemblies
    dispatched = {"step": "assemble", "generation": 1, "at": "t1"}
    assert started == ({"generation": 1, "batch": [first], "level": "", "at": started[0]["at"], "dispatched": dispatched},)
    assert hub.calls == [("dispatch", "assemble", None)]
    # 版上げの PR が無く、実行が残っている間は待つ。起動の記録があるので、観測のたびに起動し直さない
    running = {**OWN_RUN, "status": "in_progress", "conclusion": None}
    hub.runs = [running]
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "wait"
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "wait"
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
        "material_file": "/s/material-draft.md",
        "material_sha256": "b" * 64,
        "questions_file": "/s/questions.json",
        "head": "c1",
    }
    assert ra.phase(view) == {"phase": "ready", "batch": [first], "ready": got["request"]}
    assert later in ra.targets(view)
    assert [c[0] for c in hub.calls] == ["dispatch", "start"]


def test_4304_a_pr_found_without_the_dispatch_record_launches_the_plan_without_dispatching_again(opened, where):
    """起動した後、記録を書く前に落ちた: 開始の記録はあるのに起動の記録が無い。PR が見つかれば起動し直さない。"""
    pid = where["plan_id"]
    first = _release(opened, pid)

    def down(inputs):
        raise ra.PortError("workflow を起動できない")

    got = ra.advance_assembly(where, [first], _Hub().ports()._replace(dispatch=down))
    assert got == {"ok": False, "step": "start", "detail": "workflow を起動できない"}
    assert "dispatched" not in _read(opened, pid).assemblies[-1]
    hub = _Hub(bump=dict(BUMP))
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "launch"
    assert [c[0] for c in hub.calls] == ["start"]


def test_4304_without_the_dispatch_record_or_a_pr_the_same_generation_is_dispatched_again(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)

    def down(inputs):
        raise ra.PortError("workflow を起動できない")

    ra.advance_assembly(where, [first], _Hub().ports()._replace(dispatch=down))
    hub = _Hub()
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "dispatch"
    assert hub.calls == [("dispatch", "assemble", None)]
    assert _read(opened, pid).assemblies[-1]["dispatched"]["generation"] == 1


def test_4304_assembly_runs_that_ended_without_a_pr_open_release_stuck(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub()
    ra.advance_assembly(where, [first], hub.ports())
    hub.runs = [{**OWN_RUN, "conclusion": "failure"}]
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = _read(opened, pid).requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and stuck.body["step"] == "assemble"
    assert (stuck.body["pr"], stuck.body["branch"], stuck.body["recorded_head"]) == (None, None, None)
    assert [c[0] for c in hub.calls] == ["dispatch"]
    # 閉じると、片付ける版上げの記録が無いので、次の世代の組み立てへ進む
    _close(opened, pid, got["request"])
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    assert _read(opened, pid).assemblies[-1]["generation"] == 2


def test_4304_a_plan_stopped_before_presenting_opens_release_stuck_with_the_recorded_head(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub()
    _assembled(opened, where, hub, first)
    # 書き足しの後の HEAD の親が組み立ての時点の HEAD でない（ほかの人が積んだ）ので、記録の HEAD を進めない
    steps = {"guide-head": {"state": "missing", "head": "x1"}}
    hub.results[1] = {"status": "stopped", "step": "material", "summary": "worker が止まった", "steps": steps, "values": VALUES}
    hub.parents["x1"] = "zz"
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = _read(opened, pid).requests[got["request"]]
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
    assert ra.phase(_read(opened, pid))["phase"] == "stuck"


def test_4304_the_recorded_head_advances_to_the_guide_push_and_the_stuck_branch_is_deleted_on_it(opened, where):
    """提示の前で止まっても、書き足しの push（親が組み立ての時点の HEAD）まで記録の HEAD を進め、組み直しで削除できる。"""
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub(pulls={900: {"state": "open", "head": "c1"}}, branches={"release/v1.0.1": "c1"})
    _assembled(opened, where, hub, first)
    steps = {"guide-head": {"state": "missing", "head": "c1"}}
    hub.results[1] = {"status": "stopped", "step": "gate", "summary": "読み手役が止まった", "steps": steps, "values": VALUES}
    hub.parents["c1"] = "c0"
    got = ra.advance_assembly(where, [first], hub.ports())
    assert _read(opened, pid).requests[got["request"]].body["recorded_head"] == "c1"
    _close(opened, pid, got["request"])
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
    first = _release(opened, pid)
    hub = _Hub()
    ra.advance_assembly(where, [first], hub.ports())
    hub.bump, hub.runs = dict(BUMP), runs
    got = ra.advance_assembly(where, [first], hub.ports())
    body = _read(opened, pid).requests[got["request"]].body
    assert (body["kind"], body["pr"], body["branch"]) == (ra.RELEASE_STUCK, None, None)
    assert [c[0] for c in hub.calls] == ["dispatch"]


@pytest.mark.parametrize(("step", "expected"), [("guide", "c1"), ("guide-worktree", "c0")])
def test_4304_a_stop_after_the_guide_push_records_the_pushed_head(opened, where, step, expected):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub()
    _assembled(opened, where, hub, first)
    hub.results[1] = {"status": "stopped", "step": step, "summary": "止まった", "steps": {}, "values": VALUES}
    hub.pushed, hub.parents["c1"] = "c1", "c0"
    got = ra.advance_assembly(where, [first], hub.ports())
    assert _read(opened, pid).requests[got["request"]].body["recorded_head"] == expected


@pytest.mark.parametrize("status", ["ok", "gate"])
def test_4304_a_plan_that_ended_without_the_present_output_is_stuck(opened, where, status):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub()
    _assembled(opened, where, hub, first)
    steps = {k: v for k, v in STEPS.items() if k != "present"}
    hub.results[1] = {"status": status, "step": "reading", "summary": "質問が合わない", "steps": steps, "values": VALUES}
    hub.parents["c1"] = "c0"
    got = ra.advance_assembly(where, [first], hub.ports())
    assert got["step"] == "stuck"
    assert _read(opened, pid).requests[got["request"]].body["kind"] == ra.RELEASE_STUCK


def test_4304_reassembly_cleans_up_first_then_starts_the_next_generation_with_the_kept_level(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub(pulls={900: {"state": "open", "head": "c1"}}, branches={"release/v1.0.1": "c1"})
    ready = _ready(opened, where, hub, first)
    _close(opened, pid, ready, level="minor")
    hub.calls.clear()
    hub.bump = None
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "cleanup"
    assert hub.calls == [("close", 900), ("delete", "release/v1.0.1", "c1")]
    # 組み直しは次の世代で、前の世代のプランの結果を返さない
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    assert hub.calls[-1] == ("dispatch", "assemble", "minor")
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "wait"
    assert _read(opened, pid).assemblies[-1]["level"] == "minor"
    assert [c for c in hub.calls if c[0] == "dispatch"] == [("dispatch", "assemble", "minor")]


def test_4304_a_branch_with_stacked_commits_is_not_deleted_and_opens_release_stuck_before_reassembly(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub(pulls={900: {"state": "open", "head": "c1"}}, branches={"release/v1.0.1": "c1"})
    ready = _ready(opened, where, hub, first)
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
    hub.discarded.clear()
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    # リモートが片付いた後に始めるときも、手元に残った書き足しの作業場所とブランチを記録の HEAD までで片付ける
    assert hub.discarded == [("release/v1.0.1", ("c1",))]


def test_4304_assembly_with_another_batch_or_outside_its_phase_is_stale(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub()
    assert ra.advance_assembly(where, ["request-9"], hub.ports())["stale"] is True
    _ready(opened, where, hub, first)
    assert ra.advance_assembly(where, [first], hub.ports())["stale"] is True
    assert [c[0] for c in hub.calls] == ["dispatch", "start"]


def test_4304_an_unreachable_port_while_waiting_is_returned_as_a_failure_without_writing(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub()
    ra.advance_assembly(where, [first], hub.ports())

    def down():
        raise ra.PortError("GitHub を読めない")

    got = ra.advance_assembly(where, [first], hub.ports()._replace(open_bump=down))
    assert got == {"ok": False, "step": "assemble", "detail": "GitHub を読めない"}
    assert ra.phase(_read(opened, pid))["phase"] == "assembling"


def test_4304_reads_failing_after_the_dispatch_tell_once_and_keep_the_generation(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub()
    ra.advance_assembly(where, [first], hub.ports())
    failed = {"ok": False, "step": "assemble", "detail": "GitHub を読めない"}
    told = ra.give_up(where, [first], failed)["request"]
    assert ra.give_up(where, [first], failed)["request"] == told
    view = _read(opened, pid)
    assert view.requests[told].body["kind"] == ra.RELEASE_WAITING and ra.phase(view)["phase"] == "assembling"
    # 読めるようになれば同じ世代の版上げの PR でプランを起動し、提示まで進んだら知らせを閉じる
    hub.bump = dict(BUMP)
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "launch"
    hub.results[1] = PRESENTED
    hub.parents["c1"] = "c0"
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "ready"
    assert _read(opened, pid).requests[told].closed is not None


def test_4304_a_bump_pr_open_before_the_assembly_is_neither_used_nor_cleaned_up(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub(pulls={900: {"state": "open", "head": "c0"}}, branches={"release/v1.0.1": "c0"}, bump=dict(BUMP))
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = _read(opened, pid).requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and (stuck.body["pr"], stuck.body["branch"]) == (None, None)
    assert hub.calls == [] and _read(opened, pid).assemblies == ()


def test_4304_giving_up_a_failing_launch_opens_release_stuck_with_the_bump_to_clean_up(opened, where):
    pid = where["plan_id"]
    first = _release(opened, pid)
    hub = _Hub()
    ra.advance_assembly(where, [first], hub.ports())
    hub.bump = dict(BUMP)

    def down(launch):
        raise ra.PortError("プランを組めない")

    failed = ra.advance_assembly(where, [first], hub.ports()._replace(start_plan=down))
    got = ra.give_up(where, [first], failed)
    body = _read(opened, pid).requests[got["request"]].body
    assert (body["kind"], body["step"], body["reason"]) == (ra.RELEASE_STUCK, "launch", "プランを組めない")
    assert (body["pr"], body["branch"], body["recorded_head"]) == (900, "release/v1.0.1", "c0")
    assert ra.phase(_read(opened, pid))["phase"] == "stuck"


def test_4304_a_pr_from_a_fork_is_not_a_bump_pr():
    def row(number, repo):
        head = {"ref": "release/v9.9.9", "sha": f"c{number}", "repo": None if repo is None else {"full_name": repo}}
        return {"number": number, "head": head, "created_at": "2000-01-01T00:00:00Z"}

    class _Pulls:
        repo = "example/app"

        def pages(self, path, query):
            return [row(1, "someone/app"), row(2, None), row(3, "Example/app")]

    real = object.__new__(release_ports._Real)
    real.hub, real.release, real.strategy = _Pulls(), {}, type("S", (), {"production": "main"})()
    assert real.open_bump() == {"pr": 3, "branch": "release/v9.9.9", "head": "c3", "created_at": "2000-01-01T00:00:00Z"}


# --- 組み立てのプラン・手引き・版上げの PR の見分け（release_ports。外を呼ばない部分） ------------------------------


def test_4304_the_assembly_plan_puts_the_guide_steps_before_the_material_and_passes_the_guide_paths(tmp_path):
    launch = {"generation": 1, "batch": ["request-1"], "level": None, **VALUES}
    plan = release_ports.assembly_plan(launch, ["docs/release-guide.md"], tmp_path, "origin")
    ids = [s["id"] for s in plan["steps"]]
    assert ids == ["guide-worktree", "guide", "guide-head", "guide-clean", "material", "gate", "reading", "present"]
    assert all("on_answer" not in s for s in plan["steps"])
    assert plan[worker_kinds.PLAN_KEY]["values"]["guides"] == ["docs/release-guide.md"]
    assert plan["steps"][1]["run"][-1] == "release-guide" and plan["steps"][4]["run"][-1] == "release-material"
    # 作業場所は組み立ての時点の HEAD から作り、書き足しの後の HEAD は PR でなく作業場所から読む
    assert plan["steps"][0]["run"][-1] == "c0"
    assert "approval-state" not in plan["steps"][2]["run"] and "rev-parse HEAD" in plan["steps"][2]["run"][2]


def test_4304_without_a_guide_the_assembly_plan_has_no_guide_steps_and_no_guide_worker(tmp_path):
    launch = {"generation": 1, "batch": ["request-1"], "level": None, **VALUES}
    plan = release_ports.assembly_plan(launch, [], tmp_path, "origin")
    assert [s["id"] for s in plan["steps"]] == ["material", "gate", "reading", "present"]
    assert "release-guide" not in json.dumps(plan, ensure_ascii=False)


def test_4304_reading_and_present_take_the_material_the_gate_wrote(tmp_path):
    launch = {"generation": 1, "batch": ["request-1"], "level": None, **VALUES}
    steps = {s["id"]: s["run"] for s in release_ports.assembly_plan(launch, [], tmp_path, "origin")["steps"]}

    def given(step, flag):
        return steps[step][steps[step].index(flag) + 1]

    final = given("gate", "--state-dir") + "/material.md"
    assert final == "{state_dir}/gate/material.md"
    assert given("reading", "--material") == given("present", "--material") == final


def test_4304_a_dead_assembly_plan_is_launched_again_up_to_the_limit_then_fails(monkeypatch, tmp_path):
    spawned = []

    class _Proc:
        pid = 4242

    monkeypatch.setattr(release_ports.subprocess, "Popen", lambda argv, **kwargs: spawned.append(argv) or _Proc())
    monkeypatch.setattr(release_ports, "_alive", lambda pid: False)
    real = object.__new__(release_ports._Real)
    real.root, real.base = tmp_path, tmp_path
    where = real.generation_dir(1)
    where.mkdir()
    real._spawn(where, VALUES, 1)
    assert real.plan_result(1) == {"status": None, "values": VALUES}
    assert real.plan_result(1) == {"status": None, "values": VALUES}
    got = real.plan_result(1)
    assert (got["status"], got["step"], got["values"]) == ("failed", "plan", VALUES)
    assert len(spawned) == 3 and len({tuple(argv) for argv in spawned}) == 1


def _release_settings(root, steps):
    target = root / ".ndf" / "release.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"version": 1, "steps": steps}), encoding="utf-8")


def test_4304_guides_are_read_from_the_production_steps_of_the_release_settings(tmp_path):
    assert release_ports.guides_of(tmp_path) == []
    step = {"name": "記録", "command": ["true"]}
    _release_settings(
        tmp_path,
        [
            {**step, "stage": "production", "guide": "docs/a.md"},
            {**step, "stage": "dev", "guide": "docs/dev.md"},
            {**step, "stage": "production"},
        ],
    )
    assert release_ports.guides_of(tmp_path) == ["docs/a.md"]


@pytest.mark.parametrize(
    ("release", "ref", "expected"),
    [
        ({}, "release/v1.0.1", True),
        ({}, "sprint/4304-x", False),
        ({}, "release/vnext", False),
        ({"branch": "rel-{version}"}, "rel-2.0.0", True),
        ({"branch": "rel-{version}"}, "release/v2.0.0", False),
    ],
)
def test_4304_a_bump_pr_is_told_by_the_release_branch_name(release, ref, expected):
    assert release_ports.is_bump_branch(release, ref) is expected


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
