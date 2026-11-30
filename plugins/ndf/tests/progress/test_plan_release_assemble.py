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
