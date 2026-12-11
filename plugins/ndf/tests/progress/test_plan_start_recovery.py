"""消えたレーンの再開（#4575 の決定 1・2、受け入れ条件 1・4・5・12）: `ndf lanes start`・`run` の再開の指示と切り離しの起動。"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

import pytest

from ndf.contracts import causes
from ndf.core import durable
from ndf.progress import lane, model, plan, store
from ndf.progress.plan import cli as plan_cli
from ndf.progress.plan import keep
from ndf.progress.plan import run as plan_run
from plan_decls import REPO, doc
from plan_decls import decl as _decl
from result_json import last_result


def _doc(*lanes, **extra):
    return doc(*lanes, rules=["develop へ出す"], **extra)


def _two(st):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, _doc(_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",))), True)


def _view(st, pid):
    with store.transaction(st) as conn:
        return lane.read_view(conn, pid)


def _run_sprint(st, pid, lane_name, key, name, outcome="completed"):
    with store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, pid)
        sid = store.create_machine(conn, ("sprint", REPO, name), view.lanes[lane_name].machine_id, None, [])
        lane.start_row(conn, pid, lane_name, key, sid)
        if outcome is not None:
            lane.end_row(conn, sid, outcome, "workflow")
    return sid


def _cli(capsys, *argv: str) -> tuple[int, dict]:
    code = plan_cli.main(list(argv))
    return code, last_result(capsys.readouterr().out)


def _plan_file(path: Path, doc: dict) -> str:
    path.write_text(json.dumps(doc), encoding="utf-8")
    return str(path)


NO_GIT_REPO = "https://example.invalid/o/work"


@contextlib.contextmanager
def _no_git_conn(tmp_path):
    """`no_git` の保存先の DB のトランザクション。"""
    root = tmp_path / "store"
    with store.open_store(store.default_url(root), root) as st, store.transaction(st) as conn:
        yield conn


def _no_git_view(tmp_path):
    with _no_git_conn(tmp_path) as conn:
        pid = plan.plan_id(NO_GIT_REPO, "p6")
        view, rows = lane.read_view(conn, pid)
        return view, rows, len(store.read_events(conn, pid))


def _recovered(rows) -> list[tuple[str, str]]:
    return [(name, r.key) for name, found in rows.items() for r in found if r.recovery_seq]


def _three_running(capsys, tmp_path) -> str:
    """3 本のレーンの先頭の作業を実行中にした計画（`no_git` の保存先）。計画のファイルのパスを返す。"""
    lanes = (_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",)), _decl("c", [[4]], touches=("src/c",)))
    path = _plan_file(tmp_path / "plan.json", _doc(*lanes))
    assert _cli(capsys, "start", path)[0] == 0
    for name in ("a", "b", "c"):
        with _no_git_conn(tmp_path) as conn:
            view, _ = lane.read_plan(conn, plan.plan_id(NO_GIT_REPO, "p6"))
            sid = store.create_machine(conn, ("sprint", NO_GIT_REPO, f"s-{name}"), view.lanes[name].machine_id, None, [])
        assert _cli(capsys, "row", "start", "p6", name, "r1", "--sprint", sid)[0] == 0
    return path


def test_start_on_a_running_plan_instructs_every_running_row_and_starts_the_keeper_once(no_git, capsys, tmp_path, detached):
    path = _three_running(capsys, tmp_path)
    # 作る `start` は見守りプロセスを 1 本起動する
    assert detached == [("p6", no_git)]
    before, _, events = _no_git_view(tmp_path)
    code, out = _cli(capsys, "start", path)
    assert code == 0 and out["status"] == "ok"
    assert out["metrics"]["state"] == "running" and out["metrics"]["keep_pid"] == 4242
    assert detached[1:] == [("p6", no_git)]
    view, rows, after = _no_git_view(tmp_path)
    # 計画の記録を作り直さず、足す計画の事象は再開の記録だけ。実行中の作業すべてに指示を書き、未着手の作業には書かない
    assert view.machine_id == before.machine_id and after == events + 1  # 計画の事象は再開の記録 `plan_resumed` の 1 件だけ
    assert _recovered(rows) == [("a", "r1"), ("b", "r1"), ("c", "r1")]
    assert rows["a"][1].recovery_seq == 0


def test_start_while_the_keeper_is_alive_instructs_but_does_not_start_a_second_keeper(no_git, capsys, tmp_path, detached, monkeypatch):
    path = _three_running(capsys, tmp_path)
    monkeypatch.setattr(keep, "alive", lambda record: True)
    code, out = _cli(capsys, "start", path)
    # 結果は成功で、`keep_pid` は null（結果のスキーマを通る）
    assert code == 0 and out["status"] == "ok" and out["metrics"]["keep_pid"] is None
    assert detached == [("p6", no_git)]
    _, rows, _ = _no_git_view(tmp_path)
    assert _recovered(rows) == [("a", "r1"), ("b", "r1"), ("c", "r1")]


def test_start_on_a_paused_plan_resumes_instructs_and_starts_the_keeper(no_git, capsys, tmp_path, detached):
    path = _three_running(capsys, tmp_path)
    assert _cli(capsys, "stop", "p6", "--reason", "区切る")[0] == 0
    code, out = _cli(capsys, "start", path)
    assert code == 0 and out["metrics"]["state"] == "running" and out["metrics"]["keep_pid"] == 4242
    assert detached[1:] == [("p6", no_git)]
    _, rows, _ = _no_git_view(tmp_path)
    assert _recovered(rows) == [("a", "r1"), ("b", "r1"), ("c", "r1")]


def test_start_on_a_cancelled_plan_is_refused_and_writes_no_instruction(no_git, capsys, tmp_path, detached):
    path = _three_running(capsys, tmp_path)
    assert _cli(capsys, "stop", "p6", "--now", "--reason", "放棄する")[0] == 0
    code, out = _cli(capsys, "start", path)
    assert code == causes.exit_code("refused") and out["cause"]["kind"] == "refused"
    assert detached == [("p6", no_git)]
    _, rows, _ = _no_git_view(tmp_path)
    assert _recovered(rows) == []


def test_start_plan_takes_the_plan_lock_before_it_reads_the_state(opened, monkeypatch):
    # 排他を先に取り、`stop --now` と追記の順をそろえる（PostgreSQL のデッドロックを避ける）
    pid = _two(opened)
    order = []
    real_lock, real_read = lane.lock_plan, lane.read_plan
    monkeypatch.setattr(lane, "lock_plan", lambda conn, p: order.append("lock") or real_lock(conn, p))
    monkeypatch.setattr(lane, "read_plan", lambda conn, p: order.append("read") or real_read(conn, p))
    with store.transaction(opened) as conn:
        assert plan.start_plan(conn, pid) == "running"
    assert order[:2] == ["lock", "read"]


def test_start_plan_returns_the_prior_state_and_writes_only_the_resumed_event_for_a_running_plan(opened, refused):
    pid = _two(opened)
    with store.transaction(opened) as conn:
        events = len(store.read_events(conn, pid))
        assert plan.start_plan(conn, pid) == "running"
        assert len(store.read_events(conn, pid)) == events + 1  # 再開の記録 `plan_resumed` だけが増える
        plan.pause_plan(conn, pid, "区切る")
        assert plan.start_plan(conn, pid) == "paused"
    view, _ = _view(opened, pid)
    assert view.state == "running"
    for lane_name, key, name in (("a", "r1", "s1"), ("a", "r2", "s2"), ("b", "r1", "s3")):
        _run_sprint(opened, pid, lane_name, key, name)
    with store.transaction(opened) as conn:
        assert plan.complete_plan(conn, pid) is True
    assert "完了" in refused(opened, lambda conn: plan.start_plan(conn, pid))


def _finished(where, name, policy, before=None):
    """進めずに終わった耐久ワークフローの結果を返す `advance`。`before` があれば打つ。"""
    if before is not None:
        before()
    return plan_run.run_decide.RunState(outcome=plan_run.run_decide.OUTCOME_COMPLETED).as_result()


@pytest.mark.parametrize(("argv", "written"), [((), True), (("--instructed",), False)], ids=["direct", "instructed"])
def test_run_writes_the_instruction_unless_start_already_wrote_it(no_git, capsys, tmp_path, monkeypatch, argv, written):
    _three_running(capsys, tmp_path)
    monkeypatch.setattr(plan_run, "advance", _finished)
    for _ in range(2):  # コンテナの再起動が 2 回起きても、毎回新しい指示を書く
        code, out = _cli(capsys, "run", "p6", *argv)
        assert code == 0 and out["status"] == "ok"
    view, rows, _ = _no_git_view(tmp_path)
    assert _recovered(rows) == ([("a", "r1"), ("b", "r1"), ("c", "r1")] if written else [])
    if written:
        with _no_git_conn(tmp_path) as conn:
            evs = store.read_events(conn, view.lanes["a"].machine_id)
        recovery = [e for e in evs if e.draft.kind == "row_recovery_requested"]
        assert [e.draft.actor for e in recovery] == ["workflow", "workflow"]
        assert rows["a"][0].recovery_seq == recovery[-1].seq


@pytest.mark.parametrize("stop", [("--reason", "区切る"), ("--now", "--reason", "放棄する")], ids=["paused", "cancelled"])
def test_run_instructs_the_rows_left_running_in_a_stopped_plan(no_git, capsys, tmp_path, monkeypatch, stop):
    # 区切りで止めた計画と中止した計画で残る実行中の作業にも指示を書く（`start` が断る中止した計画は `run` で起動し直す）
    _three_running(capsys, tmp_path)
    assert _cli(capsys, "stop", "p6", *stop)[0] == 0
    monkeypatch.setattr(plan_run, "advance", _finished)
    assert _cli(capsys, "run", "p6")[0] == 0
    _, rows, _ = _no_git_view(tmp_path)
    assert _recovered(rows) == [("a", "r1"), ("b", "r1"), ("c", "r1")]


def test_advance_hands_before_to_the_durable_session(no_git, capsys, tmp_path, monkeypatch):
    """`advance` の `before` は `durable.session` の `before` の中で打たれ、続けて保持の目印が置かれる（DBOS の起動の前。#5550）。"""
    _three_running(capsys, tmp_path)
    called = []
    held = []

    @contextlib.contextmanager
    def session(root, key, database_url=None, before=None, revision=0):
        before()
        held.append((root / durable.DBOS_DIR / f"{durable.run_name(key)}{durable.HOLD_SUFFIX}").exists())
        raise model.Refused("進めない")
        yield

    monkeypatch.setattr(durable, "session", session)

    def marker() -> None:
        called.append(True)

    with pytest.raises(model.Refused):
        plan_run.advance(plan_cli._where(no_git), "p6", plan_run.policy(), marker)
    assert called == [True] and held == [True]


def test_a_subcommand_after_start_asks_for_the_keeper_and_carries_its_warning(no_git, capsys, tmp_path, monkeypatch):
    path = _three_running(capsys, tmp_path)
    asked = []
    monkeypatch.setattr(
        keep, "ensure", lambda where, plan, view, environ: asked.append((plan, view.state)) or ("down", "見守りプロセスが居ない")
    )
    code, out = _cli(capsys, "status", "p6")
    assert code == 0 and out["warnings"] == ["見守りプロセスが居ない"] and asked == [("p6", "running")]
    # `start` 自身は見守りプロセスを起動する側なので、確かめない
    assert _cli(capsys, "start", path)[0] == 0 and len(asked) == 1


# --- 見守りプロセスの知らせ run_down（#4304 の I8） --------------------------------------------------------


def _open_run_down(st, pid, gave_up):
    with store.transaction(st) as conn:
        return plan.open_request(conn, pid, {"kind": "run_down", "gave_up": gave_up}, "知らせ", "keeper")


def test_start_closes_a_run_down_that_gave_up_but_keeps_one_that_only_told_a_format_difference(opened):
    pid = _two(opened)
    gave_up, told = _open_run_down(opened, pid, True), _open_run_down(opened, pid, False)
    with store.transaction(opened) as conn:
        plan.start_plan(conn, pid)
    view = _view(opened, pid)[0]
    assert view.requests[gave_up].closed and not view.requests[told].closed


def test_request_close_refuses_a_run_down_that_gave_up_and_closes_a_format_difference(opened):
    pid = _two(opened)
    gave_up, told = _open_run_down(opened, pid, True), _open_run_down(opened, pid, False)
    with store.transaction(opened) as conn:
        with pytest.raises(model.Refused, match="start"):
            plan.close_request(conn, pid, gave_up, "閉じる")
        plan.close_request(conn, pid, told, "読んだ")
    view = _view(opened, pid)[0]
    assert view.requests[told].closed and not view.requests[gave_up].closed


# --- 再開の記録 `plan_resumed`（#5550 の受け入れ条件 8） ---------------------------------------


@pytest.fixture
def lite(root):
    """SQLite のステートマシンの DB。DB 製品に依らない確かめに使う（PostgreSQL の DB を作る子のプロセスを起動しない）。"""
    with store.open_store(store.default_url(root), root) as st:
        yield st


def _resumed_events(st, pid):
    with store.transaction(st) as conn:
        return [e.draft.payload for e in store.read_events(conn, pid) if e.draft.kind == "plan_resumed"]


def test_start_plan_on_a_running_plan_writes_the_failed_run_ids_in_plan_resumed(lite):
    pid = _two(lite)
    with store.transaction(lite) as conn:
        plan.start_plan(conn, pid)
        assert plan.start_plan(conn, pid, failed=("wf-1", "wf-2"), rerun=("wf-2",)) == "running"
    assert _resumed_events(lite, pid) == [{"failed": [], "rerun": []}, {"failed": ["wf-1", "wf-2"], "rerun": ["wf-2"]}]


def test_start_plan_refuses_a_rerun_id_that_is_not_failed_and_writes_nothing(lite, refused):
    pid = _two(lite)
    with store.transaction(lite) as conn:
        events = len(store.read_events(conn, pid))
    reason = refused(lite, lambda conn: plan.start_plan(conn, pid, failed=("wf-1",), rerun=("wf-9",)))
    assert "wf-9" in reason
    with store.transaction(lite) as conn:
        assert len(store.read_events(conn, pid)) == events


def _events_with(*bodies):
    return [model.Event(i, None, model.EventDraft("plan_resumed", "organizer", payload=b)) for i, b in enumerate(bodies, 1)]


def test_resumed_for_reads_only_the_given_run_id():
    events = _events_with({"failed": ["wf-1", "wf-2"], "rerun": ["wf-2"]})
    assert plan.resumed_for(events, "wf-1") == plan.Resumed(failed=True, rerun=False)
    assert plan.resumed_for(events, "wf-2") == plan.Resumed(failed=True, rerun=True)


def test_resumed_for_is_false_for_other_runs_and_for_a_body_without_items():
    assert plan.resumed_for(_events_with({"failed": ["wf-1"], "rerun": ["wf-1"]}), "wf-9") == plan.Resumed(False, False)
    assert plan.resumed_for(_events_with({}, None), "wf-1") == plan.Resumed(False, False)
    assert plan.resumed_for([], "wf-1") == plan.Resumed(False, False)


def _errored(monkeypatch, tmp_path, *records):
    """`durable.workflows` が返す記録を差し替える。`records` は (workflow_id, status)。読んだキーを返す入れ物を返す。
    記録のファイルは中身の無いものを置く（無ければ読まずに空を返すため）。"""
    asked = []
    record = store.sqlite_path(durable.run_url(tmp_path / "store", plan_run.durable_key("p6")))
    record.parent.mkdir(parents=True, exist_ok=True)
    record.touch()

    def workflows(url, run_key=None):
        asked.append(run_key)
        return [durable.RunRecord("n", wid, status, None) for wid, status in records]

    monkeypatch.setattr(durable, "workflows", workflows)
    return asked


def _last_resumed(tmp_path):
    with _no_git_conn(tmp_path) as conn:
        return [e.draft.payload for e in store.read_events(conn, plan.plan_id(NO_GIT_REPO, "p6")) if e.draft.kind == "plan_resumed"][-1]


def test_start_by_name_and_by_plan_file_put_the_same_failed_ids_in_plan_resumed(no_git, capsys, tmp_path, monkeypatch):
    path = _three_running(capsys, tmp_path)
    asked = _errored(monkeypatch, tmp_path, ("wf-1", "ERROR"), ("wf-2", "SUCCESS"), ("wf-3", "ERROR"))
    assert _cli(capsys, "start", "--resume", "p6")[0] == 0
    by_name = _last_resumed(tmp_path)
    assert _cli(capsys, "start", path)[0] == 0
    assert _last_resumed(tmp_path) == by_name == {"failed": ["wf-1", "wf-3"], "rerun": []}
    assert asked == [plan_run.durable_key("p6")] * 2


def test_start_rerun_puts_the_given_ids_in_plan_resumed_and_refuses_one_that_did_not_fail(no_git, capsys, tmp_path, monkeypatch):
    path = _three_running(capsys, tmp_path)
    _errored(monkeypatch, tmp_path, ("wf-1", "ERROR"), ("wf-2", "SUCCESS"))
    assert _cli(capsys, "start", "--resume", "p6", "--rerun", "wf-1")[0] == 0
    assert _last_resumed(tmp_path) == {"failed": ["wf-1"], "rerun": ["wf-1"]}
    code, out = _cli(capsys, "start", path, "--rerun", "wf-2")
    assert code == causes.exit_code("refused") and "wf-2" in out["summary"]
    assert _last_resumed(tmp_path) == {"failed": ["wf-1"], "rerun": ["wf-1"]}


def test_start_reads_the_plan_file_once_and_carries_no_failed_ids_when_the_record_is_unreadable(no_git, capsys, tmp_path, monkeypatch):
    path = _three_running(capsys, tmp_path)

    def broken(url, run_key=None):
        raise OSError("記録を読めない")

    _errored(monkeypatch, tmp_path)
    monkeypatch.setattr(durable, "workflows", broken)
    reads = []
    real = plan_cli.read_inputs
    monkeypatch.setattr(plan_cli, "read_inputs", lambda paths: reads.append(paths) or real(paths))
    assert _cli(capsys, "start", path)[0] == 0
    assert len(reads) == 1 and _last_resumed(tmp_path) == {"failed": [], "rerun": []}
    # 記録を読めなければ失敗した実行は空なので、--rerun は断る
    assert _cli(capsys, "start", path, "--rerun", "wf-1")[0] == causes.exit_code("refused")
