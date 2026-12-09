"""再開の指示による起動し直し（#4575 の Task 5。受け入れ条件 2・3・7・8・9・11、非機能の運用・保守性）。

順番表へ指示を直に書き（`lane.request_recovery`）、耐久ワークフローの読み直し（`observe`）・判断（`run_decide.decide`）・
起動のステップ（`launch_lane`）を端から端まで通す。ラッパーの一覧・スプリントの待ち・起動の呼び出しは差し替え、
本物の時間の待ちと子プロセスを持ち込まない。指示を書く呼び手（`start`・`run`）は後の単位で入る。
"""

from __future__ import annotations

import argparse
import json

import pytest

from ndf import identity
from ndf.progress import command, lane, plan, store
from ndf.progress.lane import launch, liveness
from ndf.progress.plan import run, run_decide
from ndf.progress.plan.run_decide import Done, Launch, Observe, Policy, Report, RunState, Sleep, Withdraw
from plan_decls import NO_SEAT, REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc

POLICY = Policy(poll=30.0, attempts=2)
OK = {"ok": True, "detail": "起動した"}
IDLE = {"status": "ok", "summary": "次の手"}
RUNNING_WRAPPER = {"running": True, "state": "running"}


def _wrapper(name: str) -> str:
    return launch.wrapper_name(REPO, "p6", name)


@pytest.fixture
def probes(monkeypatch):
    """生死の判定と分類の材料の差し替え。`table` はラッパーの一覧（None は読めない）、`sprints` は子の ID →
    `ndf progress wait` の結果、`ls` と `wait` は打った回数と打った子の ID。"""
    seen = {"ls": 0, "wait": [], "table": {}, "sprints": {}, "during": None}

    def wrappers(run=None, activity=False):
        seen["ls"] += 1
        return seen["table"]

    def sprint_wait(sid, run=None):
        seen["wait"].append(sid)
        if seen["during"] is not None:
            seen["during"](sid)
        return seen["sprints"].get(sid)

    monkeypatch.setattr(launch, "wrappers", wrappers)
    monkeypatch.setattr(launch, "sprint_wait", sprint_wait)
    monkeypatch.setattr(launch, "account_ok", lambda run=None: False)
    return seen


@pytest.fixture
def where(opened, progress_url, root, tmp_path):
    """計画を作り、耐久ステップへ渡す `spec` を返す関数。"""

    def make(*decls):
        with store.transaction(opened) as conn:
            pid = plan.create_plan(conn, REPO, _doc(*decls), True)
        return {"url": progress_url, "root": str(root), "plan_id": pid, "plan": "p6", "repo": REPO, "cwd": str(tmp_path)}

    return make


def _start(opened, spec, lane_name, key="r1"):
    with store.transaction(opened) as conn:
        view, _ = lane.read_plan(conn, spec["plan_id"])
        sid = store.create_machine(conn, ("sprint", REPO, f"{lane_name}-{key}"), view.lanes[lane_name].machine_id, None, [])
        lane.start_row(conn, spec["plan_id"], lane_name, key, sid)
    return sid


def _instruct(opened, spec):
    with store.transaction(opened) as conn:
        return lane.request_recovery(conn, spec["plan_id"], "organizer")


def _observe(spec, spent=(), settled=()):
    return run.observe.__wrapped__(spec, spent, settled)


def _step(state, done):
    nxt = run_decide.decide(POLICY, state, done)
    return nxt.act, nxt.state, nxt.finished


def _three(where):
    return where(_decl("a", [[1]]), _decl("b", [[2]], touches=("src/b",)), _decl("c", [[3]], touches=("src/c",)))


def _kinds(snap):
    return {w["lane"]: w["kind"] for w in snap["works"]}


# --- 読み直しと分類 ----------------------------------------------------------------------------------


def test_4575_three_lost_lanes_are_relaunched_with_the_goal_and_their_sprint(opened, where, probes):
    """条件 1・2・3: 3 本の消えたレーンを、止まりを知らせずに 1 本ずつ起動し直す。入力は `/goal` の行で始まり、新しい
    スプリントを作らずに `ndf progress next <ID>` で続ける。"""
    spec = _three(where)
    sids = {name: _start(opened, spec, name) for name in "abc"}
    assert sorted(_instruct(opened, spec)) == sorted(sids.values())
    probes["sprints"] = {sid: IDLE for sid in sids.values()}
    snap = _observe(spec)
    assert _kinds(snap) == {"a": liveness.LOST, "b": liveness.LOST, "c": liveness.LOST}
    assert [s[1] for s in snap["stalls"]] == [f"stall:{n}/r1:ended" for n in "abc"]
    state, acts = RunState(), []
    act, state, _ = _step(state, Done(Observe(), snap))
    while isinstance(act, Launch):
        acts.append(act)
        act, state, _ = _step(state, Done(act, OK))
    assert acts == [Launch(n, "r1", goal=sids[n], recovery=True) for n in "abc"] and act == Sleep(30.0)
    assert state.unreported == () and state.handled == tuple(f"{w['sid']}:{w['seq']}" for w in snap["works"])
    with store.transaction(opened) as conn:
        text = run.first_input(conn, spec["plan_id"], acts[0])
    commands = json.loads(text[text.index("[") :])
    assert text.startswith("/goal /ndf:development-workflow -- ")
    assert commands == [{"argv": [launch.result.ENTRY, "progress", "next", sids["a"]]}]
    # 済んだ指示は次の読み直しで分類し直さない（`settled`）
    probes["table"] = {_wrapper(n): RUNNING_WRAPPER for n in "abc"}
    assert isinstance(act, Sleep) and _step(state, Done(act))[0] == Observe((), state.handled)
    assert _observe(spec, settled=state.handled)["works"] == []


def test_4575_an_open_stall_request_is_withdrawn_once_the_relaunched_lane_runs(opened, where, probes):
    """条件 3: 起動し直した後の読み直しでラッパーが動いていれば、開いていた「レーンが止まった」のリクエストを閉じる。"""
    spec = where(_decl("a", [[1]]))
    sid = _start(opened, spec, "a")
    with store.transaction(opened) as conn:
        key = run.write_report(conn, spec["plan_id"], Report("a", "stall:a/r1:ended", "止まった", run.LANE_STALLED))
    _instruct(opened, spec)
    probes["sprints"] = {sid: IDLE}
    act, state, _ = _step(RunState(), Done(Observe(), _observe(spec)))
    assert act == Launch("a", "r1", goal=sid, recovery=True)
    act, state, _ = _step(state, Done(act, OK))
    probes["table"] = {_wrapper("a"): RUNNING_WRAPPER}
    act, state, _ = _step(state, Done(Observe(), _observe(spec, settled=state.handled)))
    assert act == Withdraw("a", key, "stall:a/r1:ended")


def test_4575_without_an_instruction_nothing_is_read_again_and_a_lost_lane_is_only_reported(opened, where, probes, monkeypatch):
    """条件 6: 指示の無い計画は判定の後に読み直さず、写しは今と同じで、消えたレーンは止まりを知らせるだけ。"""
    spec = where(_decl("a", [[1]]))
    sid = _start(opened, spec, "a")
    probes["sprints"] = {sid: IDLE}
    monkeypatch.setattr(run, "_recovering", lambda *a, **k: pytest.fail("指示が無いのに読み直した"))
    snap = _observe(spec)
    assert snap["works"] == []
    act, _, _ = _step(RunState(), Done(Observe(), snap))
    assert isinstance(act, Report) and act.kind == run.LANE_STALLED


def test_4575_a_running_wrapper_settles_the_instruction_without_a_launch(opened, where, probes):
    """条件 7: 期待する名前のラッパーが動くレーンは、指示を済ませ、起動し直さない。"""
    spec = where(_decl("a", [[1]]))
    sid = _start(opened, spec, "a")
    _instruct(opened, spec)
    probes["table"], probes["sprints"] = {_wrapper("a"): RUNNING_WRAPPER}, {sid: IDLE}
    snap = _observe(spec)
    assert _kinds(snap) == {"a": liveness.DONE}
    act, state, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Sleep(30.0) and state.handled == (f"{sid}:{snap['works'][0]['seq']}",)


def _lane_question(lane_name):
    return {"lane": lane_name, "kind": plan.QUESTION_KIND, "wrapper": _wrapper(lane_name), "questions": []}


@pytest.mark.parametrize("kind", ["question", "release"])
def test_4575_a_lane_with_an_open_question_is_carried_until_the_request_closes(opened, where, probes, kind):
    """条件 9: そのレーンの質問かリリース承認のリクエストが開いていれば持ち越し、閉じた後の読み直しで起動し直す。"""
    spec = where(_decl("a", [[1]]))
    sid = _start(opened, spec, "a")
    body = _lane_question("a") if kind == "question" else {"lane": "a", "kind": plan.RELEASE_KIND, "id": "x"}
    with store.transaction(opened) as conn:
        key = plan.open_request(conn, spec["plan_id"], body, "質問", "workflow")
    _instruct(opened, spec)
    probes["sprints"] = {sid: IDLE}
    snap = _observe(spec)
    assert _kinds(snap) == {"a": liveness.CARRY}
    act, state, _ = _step(RunState(), Done(Observe(), snap))
    assert not isinstance(act, Launch)
    with store.transaction(opened) as conn:
        plan.close_request(conn, spec["plan_id"], key, "回答した")
    assert _kinds(_observe(spec)) == {"a": liveness.LOST}


def test_4575_a_question_opened_while_judging_carries_the_lane(opened, where, probes):
    """条件 9: 同じ読み直しの生死の判定の間に開いたリクエスト（リリース承認の提示など）も、判定の後の読みで当たる。"""
    spec = where(_decl("a", [[1]]))
    sid = _start(opened, spec, "a")
    _instruct(opened, spec)

    def ask(_sid):
        with store.transaction(opened) as conn:
            plan.open_request(conn, spec["plan_id"], {"lane": "a", "kind": plan.RELEASE_KIND, "id": "x"}, "承認", "workflow")

    probes["during"], probes["sprints"] = ask, {sid: IDLE}
    assert _kinds(_observe(spec)) == {"a": liveness.CARRY}


def test_4575_an_answer_loaded_while_judging_is_resumed_with_its_new_number(opened, where, probes):
    """条件 8・9: 判定の間に回答が載ってリクエストが閉じた作業は、判定の後の読みの回答の番号で回答の後の入力にする。"""
    spec = where(_decl("a", [[1]]))
    sid = _start(opened, spec, "a")
    with store.transaction(opened) as conn:
        key = plan.open_request(conn, spec["plan_id"], _lane_question("a"), "質問", "workflow")
    _instruct(opened, spec)
    seqs = []

    def answer(_sid):
        with store.transaction(opened) as conn:
            seqs.append(lane.record_answer(conn, sid, {"answer": "approved"}))
            plan.close_request(conn, spec["plan_id"], key, "回答した")

    probes["during"], probes["sprints"] = answer, {sid: IDLE}
    snap = _observe(spec)
    (work,) = snap["works"]
    assert (work["kind"], work["awaiting"], work["answered_seq"]) == (liveness.LOST, True, seqs[0])
    assert snap["answered"] == [["a", "r1", sid, seqs[0]]]
    act, _, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Launch("a", "r1", resume=sid, seq=seqs[0], recovery=True)
    with store.transaction(opened) as conn:
        text = run.first_input(conn, spec["plan_id"], act)
    commands = json.loads(text[text.index("[") :])
    assert [c["argv"][1:4] for c in commands] == [["lanes", "row", "resumed"], ["progress", "next", sid]]


def test_4575_an_answered_lane_that_vanished_is_resumed_even_with_its_question_open(opened, where, probes, monkeypatch):
    """条件 8: 回答が載り conductor が続きを打つ前に消えたレーンは、閉じ忘れた質問が開いていても回答の後の入力で起動し直す。
    回答の後の続きを待つ作業には生死の判定が `ndf progress wait` を打たないので、分類が一覧を 1 回読む。"""
    spec = where(_decl("a", [[1]]))
    sid = _start(opened, spec, "a")
    with store.transaction(opened) as conn:
        plan.open_request(conn, spec["plan_id"], _lane_question("a"), "質問", "workflow")
        seq = lane.record_answer(conn, sid, {"answer": "approved"})
    _instruct(opened, spec)
    read = []
    monkeypatch.setattr(run, "_sprint_state", lambda spec, s: read.append(s) or liveness.SPRINT_IDLE)
    snap = _observe(spec)
    assert _kinds(snap) == {"a": liveness.LOST} and probes["ls"] == 1 and probes["wait"] == [] and read == [sid]
    act, _, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Launch("a", "r1", resume=sid, seq=seq, recovery=True)


def test_4575_a_plan_stopped_while_judging_relaunches_with_the_cancel_input(opened, where, probes):
    """条件 12: 判定の間に `stop --now` で中止になった計画は、判定の後の読みの状態で中止させる入力を選ぶ。"""
    spec = where(_decl("a", [[1]]))
    sid = _start(opened, spec, "a")
    _instruct(opened, spec)

    def stop(_sid):
        with store.transaction(opened) as conn:
            plan.stop_plan(conn, spec["plan_id"], "中止")

    probes["during"], probes["sprints"] = stop, {sid: IDLE}
    snap = _observe(spec)
    assert snap["state"] == "cancelled" and _kinds(snap) == {"a": liveness.LOST}
    act, _, _ = _step(RunState(), Done(Observe(), snap))
    assert act == Launch("a", "r1", cancel=sid, recovery=True)


def test_4575_a_lane_whose_row_ended_while_judging_gets_no_continuation(opened, where, probes):
    """判定の前の読みで回答済みだった指示のある作業が判定の間に終わると、回答の後の起動の候補から外れる。"""
    spec = where(_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",)))
    sa_, sb = _start(opened, spec, "a"), _start(opened, spec, "b")
    with store.transaction(opened) as conn:
        lane.record_answer(conn, sa_, {"answer": "approved"})
    _instruct(opened, spec)

    def end(_sid):
        with store.transaction(opened) as conn:
            lane.end_row(conn, sa_, "completed", "conductor")

    probes["during"], probes["sprints"] = end, {sb: IDLE}
    probes["table"] = {_wrapper("b"): RUNNING_WRAPPER}
    snap = _observe(spec)
    assert snap["answered"] == [] and all(r[2] != sa_ for r in snap["running"])
    act, _, _ = _step(RunState(), Done(Observe(), snap))
    assert not (isinstance(act, Launch) and act.sprint == sa_)


@pytest.mark.parametrize(
    ("table", "sprint", "kind"),
    [
        (None, IDLE, liveness.CARRY),
        ({}, {"status": "stopped", "cause": {"kind": "wait_timeout"}}, liveness.CARRY),
        ({}, IDLE, liveness.LOST),
        ({}, {"status": "gate"}, liveness.LOST),
    ],
)
def test_4575_unreadable_or_working_lanes_are_carried_without_reading_the_sprint(opened, where, probes, monkeypatch, table, sprint, kind):
    """条件 11: 一覧を読めないレーンと工程の処理が動くレーンは持ち越す。判定が受けた結果で分かる作業は記録と排他を読まない。"""
    spec = where(_decl("a", [[1]]))
    sid = _start(opened, spec, "a")
    _instruct(opened, spec)
    probes["table"], probes["sprints"] = table, {sid: sprint}
    monkeypatch.setattr(run, "_sprint_state", lambda spec, sid: pytest.fail("分かる作業の記録を読んだ"))
    assert _kinds(_observe(spec)) == {"a": kind} and probes["wait"] == [sid]


@pytest.mark.parametrize(("state", "kind"), [(liveness.SPRINT_UNKNOWN, liveness.CARRY), (liveness.SPRINT_WORKING, liveness.CARRY)])
def test_4575_a_lane_the_judgement_cannot_tell_is_read_directly(opened, where, probes, monkeypatch, state, kind):
    """条件 11: 判定の結果がほかの停止なら、スプリントの記録と排他を直接読む。読めないか動いていれば持ち越す。"""
    spec = where(_decl("a", [[1]]))
    sid = _start(opened, spec, "a")
    _instruct(opened, spec)
    probes["sprints"] = {sid: {"status": "stopped", "cause": {"kind": "github_unreachable"}}}
    read = []
    monkeypatch.setattr(run, "_sprint_state", lambda spec, s: read.append(s) or state)
    assert _kinds(_observe(spec)) == {"a": kind} and read == [sid]


def test_4575_a_cancelled_plan_reads_the_list_once_and_does_not_carry_a_working_lane(opened, where, probes, monkeypatch):
    """条件 12: 中止した計画は生死を判定しないが、分類が一覧を 1 回だけ読む。工程の処理が動いていても中止させる入力で起動し直す。"""
    spec = where(_decl("a", [[1]]))
    sid = _start(opened, spec, "a")
    with store.transaction(opened) as conn:
        plan.stop_plan(conn, spec["plan_id"], "中止")
    _instruct(opened, spec)
    monkeypatch.setattr(run, "_sprint_state", lambda spec, s: liveness.SPRINT_WORKING)
    snap = _observe(spec)
    assert _kinds(snap) == {"a": liveness.LOST} and probes["ls"] == 1 and probes["wait"] == []
    assert _step(RunState(), Done(Observe(), snap))[0] == Launch("a", "r1", cancel=sid, recovery=True)


def test_4575_the_list_is_read_once_when_the_judgement_read_it(opened, where, probes):
    """生死の判定が一覧を読んだ読み直しでは、分類は同じ一覧を使い `ndf relay ls` を 2 回打たない。"""
    spec = where(_decl("a", [[1]]))
    sid = _start(opened, spec, "a")
    _instruct(opened, spec)
    probes["sprints"] = {sid: IDLE}
    _observe(spec)
    assert probes["ls"] == 1


# --- 分類の材料 -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("out", "want"),
    [
        ({"status": "stopped", "cause": {"kind": "wait_timeout"}}, liveness.SPRINT_WORKING),
        ({"status": "ok"}, liveness.SPRINT_IDLE),
        ({"status": "gate"}, liveness.SPRINT_IDLE),
        ({"status": "stopped", "cause": {"kind": "github_unreachable"}}, None),
        (None, None),
    ],
)
def test_4575_observed_state_tells_only_what_the_wait_result_shows(out, want):
    assert run._observed_state(out) == want


def _loop_machine(opened, spec):
    with store.transaction(opened) as conn:
        view, _ = lane.read_plan(conn, spec["plan_id"])
        _, doc, drafts = command._loop_new(
            argparse.Namespace(loop="a", mode=None, issues=None, requirements=None, disable=[], carry=None, parent="x")
        )
        return store.create_machine(conn, ("sprint", REPO, "a-r1"), view.lanes["a"].machine_id, doc, drafts)


def test_4575_sprint_state_reads_the_record_and_the_run_lock(opened, where, monkeypatch):
    """`_sprint_state` はスプリントの記録と工程の排他を読む。読めなければ unknown、排他が持たれていれば working。"""
    spec = where(_decl("a", [[1]]))
    sid = _loop_machine(opened, spec)
    assert run._sprint_state(spec, sid) == liveness.SPRINT_IDLE
    assert run._sprint_state(spec, "no-such-machine") == liveness.SPRINT_UNKNOWN
    monkeypatch.setattr(run.store, "is_live", lambda st, machine_id: True)
    assert run._sprint_state(spec, sid) == liveness.SPRINT_WORKING


def test_4575_targets_skip_settled_instructions_and_rows_without_one(opened, where):
    spec = where(_decl("a", [[1]]), _decl("b", [[2]], touches=("src/b",)))
    sa_ = _start(opened, spec, "a")
    _instruct(opened, spec)
    sb = _start(opened, spec, "b")
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, spec["plan_id"])
    seq = rows["a"][0].recovery_seq
    assert run._targets(view, rows, ()) == (sa_,) and run._targets(view, rows, (f"{sa_}:{seq}",)) == ()
    assert sb not in run._targets(view, rows, ())


def test_4575_perform_passes_the_settled_instructions_to_the_read(monkeypatch):
    seen = []
    monkeypatch.setattr(run, "observe", lambda spec, spent=(), settled=(): seen.append((spent, settled)) or {})
    run._perform({}, Observe(("g",), ("s1:4",)))
    assert seen == [(["g"], ["s1:4"])]


# --- 最初の入力 -------------------------------------------------------------------------------------


def _loop_decl(name):
    return {**_decl(name, []), "rows": [{"kind": "loop", "loop": name}]}


def test_4575_a_loop_row_takes_over_the_key_only_after_an_instruction(opened, where):
    """条件 2・決定 8: 開発ループの起動し直しは引き継ぎを先頭に置く。指示を受けた作業の回答の後の入力も引き継ぎを持ち、
    指示の無い回答の後と中止の入力は持たない。"""
    spec = where(_loop_decl("a"))
    sid = _loop_machine(opened, spec)
    with store.transaction(opened) as conn:
        lane.start_row(conn, spec["plan_id"], "a", "r1", sid)

    def first(act):
        with store.transaction(opened) as conn:
            text = run.first_input(conn, spec["plan_id"], act)
        return [c["argv"][1:3] for c in json.loads(text[text.index("[") :])]

    took, mark, get = ["loop", "start"], ["lanes", "row"], ["loop", "get"]
    assert first(Launch("a", "r1", resume=sid, seq=1)) == [mark, get]
    _instruct(opened, spec)
    assert first(Launch("a", "r1", goal=sid, recovery=True)) == [took, get]
    assert first(Launch("a", "r1", resume=sid, seq=1)) == [took, mark, get]
    assert took not in first(Launch("a", "r1", cancel=sid, recovery=True))


# --- 起動のステップ -----------------------------------------------------------------------------------


@pytest.fixture
def relaunch(monkeypatch, tmp_path, fake_launch_lane):
    """`launch_lane` の読み取りを偽にし、ラッパーの一覧（`table`）・`replace` の呼び出し・`run.log` を差し替える。"""
    fake = fake_launch_lane()
    log_dir = tmp_path / "record"
    monkeypatch.setattr(run, "record_dir", lambda cwd, plan_name: log_dir)
    wrapper = launch.wrapper_name("o/r", "p6", "a")

    def launch_with(how, *results, cap=3):
        return fake.launch_with(how, *results, cap=cap)

    def log():
        path = log_dir / run.RUN_LOG
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    return launch_with, fake.seen, wrapper, log


GOAL = {"goal": "s1", "recovery": True}


def test_4575_a_relaunch_is_logged_once_in_the_run_log(relaunch):
    """非機能の運用・保守性: 起動し直しの成功で、レーン・ラッパー・作業・続ける作業・理由の 1 行を `run.log` に足す。"""
    launch_with, seen, wrapper, log = relaunch
    assert launch_with(GOAL, OK) == OK
    (line,) = log()
    assert line.startswith("ndf lanes: レーン a を起動し直した（")
    assert all(part in line for part in (f"ラッパー {wrapper}", "作業 r1", "続ける作業 s1", "理由 ラッパーが無い"))
    assert launch_with({"resume": "s1", "seq": 3, "recovery": True}, OK) == OK
    assert "理由 回答の後の続き" in log()[-1]
    assert launch_with({"cancel": "s1", "recovery": True}, OK) == OK
    assert "理由 止めた計画の中止" in log()[-1] and len(log()) == 3


def test_4575_a_relaunch_is_not_launched_while_the_wrapper_runs_or_the_list_is_unreadable(relaunch):
    """条件 7・11: 打つ直前に一覧を読み直し、期待する名前のラッパーが動いていれば打たず成功、一覧を読めなければ打たず失敗。
    どちらも `detail` を持ち、`run.log` に書かない。"""
    launch_with, seen, wrapper, log = relaunch
    seen["table"] = {wrapper: RUNNING_WRAPPER}
    got = launch_with(GOAL)
    assert got["ok"] is True and got["detail"] and seen["replace"] == []
    seen["table"] = None
    got = launch_with(GOAL)
    assert got["ok"] is False and got["detail"] and seen["replace"] == [] and log() == []
    # 打たなかった結果も判断へ渡せる（一覧を読めない起動し直しは失敗の 1 回に数える）
    state = RunState(snapshot=run_decide.Snapshot.of(run_decide.snapshot("running", False, [], [])))
    assert run_decide._after_launch(state, Launch("a", "r1", goal="s1", recovery=True), got, POLICY).count("recover:s1") == 1


def test_4575_a_launch_without_an_instruction_does_not_read_the_list_first(relaunch):
    """直前の確かめは指示による起動し直しだけ。指示の無い続きの起動は今と同じに打つ。"""
    launch_with, seen, wrapper, log = relaunch
    seen["table"] = {wrapper: RUNNING_WRAPPER}
    assert launch_with({"resume": "s1", "seq": 3}, OK) == OK
    assert seen["ls"] == 0 and len(seen["replace"]) == 1 and log() == []


def test_4575_a_relaunch_without_a_seat_checks_the_list_the_admission_read(relaunch):
    """条件 7・13: 席が無いと断られた起動し直しは、起動の許可を通して席の指定を外して打ち直し、`run.log` に 1 行だけ足す。"""
    launch_with, seen, wrapper, log = relaunch
    got = launch_with(GOAL, NO_SEAT, OK)
    assert got == {**OK, "no_seat": True} and [s.seated for s in seen["replace"]] == [True, False]
    assert seen["ls"] == 2 and len(log()) == 1


def test_4575_the_admission_check_stops_a_relaunch_when_the_wrapper_came_up(relaunch, monkeypatch):
    """許可が読んだ一覧に期待する名前のラッパーが動いていれば、打ち直さずに成功にし、`run.log` に書かない。"""
    launch_with, seen, wrapper, log = relaunch
    tables = [{}, {wrapper: RUNNING_WRAPPER}]
    monkeypatch.setattr(launch, "wrappers", lambda run=None, activity=False: tables.pop(0))
    got = launch_with(GOAL, NO_SEAT)
    assert got["ok"] is True and got["no_seat"] is True and len(seen["replace"]) == 1 and log() == []


def test_4575_an_unreadable_list_in_the_admission_fails_or_waits(relaunch, monkeypatch):
    """許可の中で一覧を読めず、自分の計画だけで上限に当たれば待ち（`observe`）で失敗に数えない。上限に収まれば打たずに失敗。"""
    launch_with, seen, wrapper, log = relaunch
    tables = [{}, None]
    monkeypatch.setattr(launch, "wrappers", lambda run=None, activity=False: tables.pop(0))
    capped = launch_with(GOAL, NO_SEAT, cap=1)
    assert capped["waiting"]["reason"] == run.machine.OBSERVE and capped["no_seat"] is True
    tables[:] = [{}, None]
    seen["replace"].clear()
    got = launch_with(GOAL, NO_SEAT, cap=3)
    assert got["ok"] is False and "waiting" not in got and got["detail"] and len(seen["replace"]) == 1 and log() == []


def test_4575_a_log_that_cannot_be_written_warns_and_keeps_the_launch(relaunch, monkeypatch, tmp_path, capsys):
    launch_with, seen, wrapper, log = relaunch
    blocked = tmp_path / "file"
    blocked.write_text("x", encoding="utf-8")
    monkeypatch.setattr(run, "record_dir", lambda cwd, plan_name: blocked / "under")
    assert launch_with(GOAL, OK) == OK
    assert "run.log" in capsys.readouterr().err


# --- 回答の後の起動の入力（#4261） --------------------------------------------------------------------


@pytest.fixture
def answered(opened, where, monkeypatch, tmp_path):
    """回答が載ったレーン a の作業 r1（Issue 3370・3691）を、本物の DB で `launch_lane` へ通す。`replace` へ渡した入力を `firsts` に貯める。"""
    firsts: list[str] = []
    root = tmp_path / "cache" / "1.0.0"
    manifest = identity.manifest_path(root)
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": "ndf", "version": "1.0.0"}), encoding="utf-8")
    monkeypatch.setattr(launch, "replace", lambda repo, plan_name, lane_name, cwd, first, seat: firsts.append(first) or OK)
    monkeypatch.setattr(launch, "installed_entry", lambda cwd: identity.entrypoint(root))
    monkeypatch.setattr(launch, "wrappers", lambda run=None, activity=False: {})
    spec = where(_decl("a", [[3370, 3691]]))
    sid = _start(opened, spec, "a")
    with store.transaction(opened) as conn:
        seq = lane.record_answer(conn, sid, {"answer": "approved"})
    return spec, sid, seq, firsts, root


def test_4261_the_input_after_an_answer_starts_with_the_goal_line_of_the_row(answered):
    """条件 1・3: 回答の後の起動の入力は、行を始める入力と同じ `/goal` コマンドの行（記録の順の Issue）で始まり、続けるコマンドの並びがそのまま続く。"""
    spec, sid, seq, firsts, _root = answered
    assert run.launch_lane.__wrapped__(spec, "a", "r1", {"resume": sid, "seq": seq}) == OK
    (first,) = firsts
    head = f"/goal /ndf:development-workflow #3370 #3691 -- {launch.GOAL_END}。"
    assert first == head + launch.prompt("p6", "a", launch.resume_commands(sid))


def test_4261_the_input_after_a_cancel_has_no_goal_line(answered):
    """条件 4: 中止の指示の後の起動の入力は、今と同じく `/goal` コマンドの行を持たない。"""
    spec, sid, _seq, firsts, _root = answered
    assert run.launch_lane.__wrapped__(spec, "a", "r1", {"cancel": sid}) == OK
    assert firsts == [launch.prompt("p6", "a", launch.cancel_commands(sid))]


def _without_own_manifest(monkeypatch):
    """古いバージョンの保存先が片付けられ、自分のバージョンの `plugin.json` を読めない状態。"""

    def broken():
        raise identity.IdentityError("消えた")

    monkeypatch.setattr(launch.identity, "load", broken)


def test_4261_the_launch_after_an_answer_takes_the_prefix_from_the_chosen_entry_when_the_own_version_is_gone(answered, monkeypatch):
    """起動先が現行バージョンの導入先を指していれば、自分のバージョンの定義が読めなくても、その定義から前置きを組んで起動する。"""
    spec, sid, seq, firsts, _root = answered
    _without_own_manifest(monkeypatch)
    assert run.launch_lane.__wrapped__(spec, "a", "r1", {"resume": sid, "seq": seq}) == OK
    assert firsts[0].startswith("/goal /ndf:development-workflow #3370 #3691 -- ")


def test_4261_the_launch_after_an_answer_does_not_launch_when_the_entry_name_is_unreadable(answered):
    spec, sid, seq, firsts, root = answered
    identity.manifest_path(root).unlink()
    got = run.launch_lane.__wrapped__(spec, "a", "r1", {"resume": sid, "seq": seq})
    assert got["ok"] is False and got["detail"] and firsts == []


def test_4261_a_launch_that_does_not_start_never_chooses_the_entry(relaunch, monkeypatch):
    """別のリポジトリの行（`first_input` が断る）と、動いているラッパーを見つけた再開の指示では、起動先を選ばない。"""
    launch_with, seen, wrapper, log = relaunch
    seen["table"] = {wrapper: RUNNING_WRAPPER}
    assert launch_with({"resume": "s1", "seq": 3, "recovery": True})["ok"] is True
    assert seen["entry"] == 0 and seen["replace"] == []

    def refuse(conn, pid, act):
        raise launch.Unsupported("別のリポジトリ")

    monkeypatch.setattr(run, "first_input", refuse)
    got = launch_with({"resume": "s1", "seq": 3})
    assert got["ok"] is False and seen["entry"] == 0 and seen["replace"] == []
