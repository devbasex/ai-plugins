"""行のスプリントの判定と `row start` の確かめ、計画の排他（`lock_plan`）の 1 回化（#4685）。

DB を使うテストは `opened`（SQLite と PostgreSQL の両方）で流す。
"""

from __future__ import annotations

import contextlib

import pytest
from sqlalchemy import event

from ndf.contracts import causes
from ndf.progress import command, lane, model, plan, store
from ndf.progress.lane import launch
from plan_cli_calls import event_counts, run_cli, sprint_of_lane, write_plan_file
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc
from plan_rows import record_start, row_sprint, start_row_sprint
from result_json import last_result


def _create(st, doc):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, doc, True)


def _rows(st, pid):
    with store.transaction(st) as conn:
        return lane.read_view(conn, pid)


# --- 行のスプリントの判定と `row start`（#4685 の受け入れ条件 1・2） -----------------------------------


def _machine(conn, name, parent_id, repo=REPO):
    return store.create_machine(conn, ("sprint", repo, name), parent_id, None, [])


def _end_machine(conn, sid, state):
    """工程の行を持たないスプリントのステートマシンを、書き手の決まりに合う事象で終える。"""
    actor = "workflow" if state == "completed" else "conductor"
    store.append_latest(conn, sid, [model.EventDraft(state, actor, None, state=state, reason="テストで終える", rev=1)])


def _two_lanes(st):
    return _create(st, _doc(_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",))))


def _assert_not_started(st, pid, before):
    assert _rows(st, pid)[1]["a"][0].state == "pending"
    assert _event_count(st, pid) == before


def _event_count(st, pid):
    with store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, pid)
        return len(store.read_events(conn, view.lanes["a"].machine_id))


@pytest.mark.parametrize("wrong", ["missing", "other_lane", "other_row", "other_repo", "name"])
def test_row_start_refuses_an_id_that_does_not_name_the_rows_sprint(opened, refused, wrong):
    pid = _two_lanes(opened)
    with store.transaction(opened) as conn:
        own = row_sprint(conn, pid, "a", "r1")
        ids = {
            "missing": model.machine_id("sprint", REPO, "nothing"),
            "other_lane": row_sprint(conn, pid, "b", "r1"),
            "other_row": row_sprint(conn, pid, "a", "r2"),
            "other_repo": model.machine_id("sprint", "https://example.invalid/o/other", lane.sprint_name("p6", "a", "r1")),
            "name": lane.sprint_name("p6", "a", "r1"),
        }
    before = _event_count(opened, pid)
    reason = refused(opened, lambda conn: lane.start_row(conn, pid, "a", "r1", ids[wrong]))
    assert f"渡すべき ID: `{own}`" in reason
    _assert_not_started(opened, pid, before)


def test_row_start_refuses_when_the_row_sprint_does_not_exist(opened, refused):
    pid = _two_lanes(opened)
    with store.transaction(opened) as conn:
        view, _ = lane.read_plan(conn, pid)
        sid = _machine(conn, "s1", view.lanes["a"].machine_id)
    before = _event_count(opened, pid)
    reason = refused(opened, lambda conn: lane.start_row(conn, pid, "a", "r1", sid))
    assert lane.sprint_name("p6", "a", "r1") in reason and "無い" in reason
    _assert_not_started(opened, pid, before)


@pytest.mark.parametrize("kind", ["sprint", "loop"])
def test_row_start_shows_the_launch_command_that_creates_the_missing_row_sprint(opened, kind):
    row = {"kind": "sprint", "issues": [1], "args": ["--mode", "light"]} if kind == "sprint" else {"kind": "loop", "loop": "a"}
    pid = _create(opened, _doc({**_decl("a", []), "rows": [row]}))
    view, rows = _rows(opened, pid)
    new = launch.start_commands("p6", "a", view.lanes["a"].machine_id, rows["a"][0])[0]
    with pytest.raises(model.Refused) as got, store.transaction(opened) as conn:
        lane.start_row(conn, pid, "a", "r1", "sprint:none:nothing")
    assert got.value.next == new and "progress" not in got.value.reason


@pytest.mark.parametrize("other_parent", [False, True])
def test_row_start_shows_the_sprint_that_already_holds_the_id_under_another_parent(opened, other_parent):
    pid = _two_lanes(opened)
    with store.transaction(opened) as conn:
        view, _ = lane.read_plan(conn, pid)
        parent = view.lanes["b"].machine_id if other_parent else None
        taken = _machine(conn, lane.sprint_name("p6", "a", "r1"), parent)
    before = _event_count(opened, pid)
    with pytest.raises(model.Refused) as got, store.transaction(opened) as conn:
        lane.start_row(conn, pid, "a", "r1", taken)
    assert got.value.next is None and got.value.current_id == taken
    assert f"`{taken}`" in got.value.reason and (f"`{parent}`" if parent else "親なし") in got.value.reason
    _assert_not_started(opened, pid, before)


def test_row_start_refuses_and_lists_the_candidates_when_two_sprints_share_the_row_name(opened, refused):
    pid = _two_lanes(opened)
    with store.transaction(opened) as conn:
        view, _ = lane.read_plan(conn, pid)
        first = row_sprint(conn, pid, "a", "r1")
        second = _machine(conn, lane.sprint_name("p6", "a", "r1"), view.lanes["a"].machine_id, "https://example.invalid/o/other")
    before = _event_count(opened, pid)
    reason = refused(opened, lambda conn: lane.start_row(conn, pid, "a", "r1", first))
    assert first in reason and second in reason
    _assert_not_started(opened, pid, before)


@pytest.mark.parametrize("outcome", ["completed", "cancelled"])
def test_row_start_refuses_a_row_sprint_that_has_already_ended(opened, refused, outcome):
    pid = _two_lanes(opened)
    with store.transaction(opened) as conn:
        sid = row_sprint(conn, pid, "a", "r1")
        _end_machine(conn, sid, outcome)
    before = _event_count(opened, pid)
    reason = refused(opened, lambda conn: lane.start_row(conn, pid, "a", "r1", sid))
    assert model.label(outcome) in reason
    _assert_not_started(opened, pid, before)


def test_row_start_does_not_search_for_the_row_of_the_sprint(opened, monkeypatch):
    pid = _two_lanes(opened)
    monkeypatch.setattr(lane, "sprint_row", lambda *a, **k: pytest.fail("開始で行の検索をした"))
    with store.transaction(opened) as conn:
        sid = start_row_sprint(conn, pid, "a", "r1")
    assert _rows(opened, pid)[1]["a"][0].sprint_id == sid


def test_own_sprints_reads_the_row_sprints_in_one_query(opened):
    pid = _two_lanes(opened)
    with store.transaction(opened) as conn:
        view, _ = lane.read_plan(conn, pid)
        r1 = row_sprint(conn, pid, "a", "r1")
        b1 = row_sprint(conn, pid, "b", "r1")
        second = _machine(conn, lane.sprint_name("p6", "b", "r1"), view.lanes["b"].machine_id, "https://example.invalid/o/other")
    with store.transaction(opened) as conn:
        seen = []
        event.listen(conn, "before_cursor_execute", lambda *a: seen.append(a[2]))
        got = lane.own_sprints(conn, view, [("a", "r1"), ("a", "r2"), ("b", "r1")])
    assert len(seen) == 1
    assert got[("a", "r1")].found.id == r1 and got[("a", "r1")].candidates == ()
    assert got[("a", "r2")].found is None and got[("a", "r2")].candidates == ()
    assert got[("b", "r1")].found is None and sorted(m.id for m in got[("b", "r1")].candidates) == sorted([b1, second])


def test_own_sprints_refuses_a_lane_the_plan_does_not_have(opened, refused):
    pid = _two_lanes(opened)

    def read(conn):
        view, _ = lane.read_plan(conn, pid)
        lane.own_sprints(conn, view, [("zz", "r1")])

    assert "zz" in refused(opened, read)


def test_machines_by_id_and_by_name_read_the_whole_state(opened):
    with store.transaction(opened) as conn:
        parent = store.create_machine(conn, ("lane", REPO, "x"), None, None, [])
        running, done, stopped = (_machine(conn, n, parent) for n in ("run", "done", "stopped"))
        _end_machine(conn, done, "completed")
        _end_machine(conn, stopped, "cancelled")
        got = lane.machines_by_id(conn, [running, done, stopped, "sprint:none:none"])
        assert {i: m.state for i, m in got.items()} == {running: "running", done: "completed", stopped: "cancelled"}
        named = lane.machines_by_name(conn, [(parent, "done"), (parent, "absent")])
        assert [(k, [m.id for m in v], v[0].state) for k, v in named.items()] == [((parent, "done"), [done], "completed")]
        seen = []
        event.listen(conn, "before_cursor_execute", lambda *a: seen.append(a[2]))
        assert lane.machines_by_id(conn, []) == {} and lane.machines_by_name(conn, []) == {}
        assert seen == []


def test_cli_row_start_stops_on_an_id_that_is_not_the_rows_sprint_and_writes_nothing(repo, detached, capsys, tmp_path):
    lanes = _doc(_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",)))
    assert run_cli(capsys, "start", write_plan_file(tmp_path / "plan.json", lanes))[0] == 0
    _, out = run_cli(capsys, "row", "start", "p6", "a", "r1", "--sprint", "sprint:none:nothing")
    assert out["status"] == "stopped" and out["next"]["argv"][1:3] == ["progress", "new"]
    assert "--parent" not in out["summary"] + out["cause"]["detail"]
    own = sprint_of_lane(repo, "a", "r1")
    wrong = ["sprint:none:nothing", sprint_of_lane(repo, "b", "r1"), sprint_of_lane(repo, "a", "r2"), lane.sprint_name("p6", "a", "r1")]
    before = event_counts(repo, "p6")
    for sid in wrong:
        code, out = run_cli(capsys, "row", "start", "p6", "a", "r1", "--sprint", sid)
        assert code != 0 and out["status"] == "stopped", sid
        assert f"渡すべき ID: `{own}`" in out["cause"]["detail"]
    assert event_counts(repo, "p6") == before
    code, out = run_cli(capsys, "row", "start", "p6", "a", "r1", "--sprint", own)
    assert code == 0 and out["metrics"] == {"row": "r1", "sprint_id": own}


def test_row_start_shows_no_command_for_a_lane_of_another_repository(opened):
    pid = _create(opened, _doc({**_decl("a", [[1]]), "repo": "https://user:dummy-token@example.invalid/o/other"}))
    with pytest.raises(model.Refused) as got, store.transaction(opened) as conn:
        lane.start_row(conn, pid, "a", "r1", "sprint:none:nothing")
    assert got.value.next is None and "レーン a は計画と別のリポジトリ" in got.value.reason
    assert "dummy-token" not in got.value.reason and "user" not in got.value.reason  # 認証情報付きの URL を結果へ出さない


@pytest.mark.parametrize(("args", "shown"), [(["--cwd", ""], "--cwd="), ([""], None)])
def test_cli_row_start_keeps_the_reason_when_the_row_has_an_empty_arg(no_git, capsys, tmp_path, args, shown):
    doc = _doc({**_decl("a", []), "rows": [{"kind": "sprint", "issues": [1], "args": args}]})
    assert run_cli(capsys, "start", write_plan_file(tmp_path / "plan.json", doc))[0] == 0
    _, out = run_cli(capsys, "row", "start", "p6", "a", "r1", "--sprint", "sprint:none:nothing")
    assert out["cause"]["kind"] == "refused" and "が無い" in out["summary"]
    assert (shown in out["next"]["argv"] and "" not in out["next"]["argv"]) if shown else "next" not in out


@pytest.mark.parametrize("args", [["--issues", ""], ["--iss", "", "5"]])
def test_cli_row_start_returns_a_command_that_creates_the_row_sprint_when_the_row_args_name_issues(st, detached, capsys, tmp_path, args):
    """行の引数が空の値を持つ `--issues` でも、返ったコマンドが行の Issue とレーンの親でスプリントを作り、その ID で行を始められる。"""
    doc = _doc({**_decl("a", []), "rows": [{"kind": "sprint", "issues": [1, 2], "args": args}]})
    assert run_cli(capsys, "start", write_plan_file(tmp_path / "plan.json", doc))[0] == 0
    _, out = run_cli(capsys, "row", "start", "p6", "a", "r1", "--sprint", "sprint:none:nothing")
    assert command.main(out["next"]["argv"][2:]) == 0
    sid = last_result(capsys.readouterr().out)["metrics"]["machine_id"]
    with store.transaction(st) as conn:
        assert command.machine_context(command.read_current(conn, sid))["issues"] == [1, 2]
    assert run_cli(capsys, "row", "start", "p6", "a", "r1", "--sprint", sid)[0] == 0


# --- 計画の排他（`lock_plan`） ----------------------------------------------------------------------


class _PostgresLike:
    """PostgreSQL の方言を模した接続。送った SQL を数え、セーブポイントの中かは `nested` で表す。"""

    class dialect:
        name = "postgresql"

    def __init__(self):
        self.info, self.sent, self.nested = {}, [], False

    def execute(self, statement, params=None):
        self.sent.append(params["key"])

    def in_nested_transaction(self):
        return self.nested


def test_lock_plan_sends_the_lock_once_per_plan_in_one_transaction():
    conn = _PostgresLike()
    for plan_id in ("plan:r:p6", "plan:r:p6", "plan:r:p7", "plan:r:p6", "plan:r:p7"):
        lane.lock_plan(conn, plan_id)
    assert len(conn.sent) == 2 and len(set(conn.sent)) == 2


def test_lock_plan_does_not_remember_a_lock_first_taken_in_a_savepoint():
    conn = _PostgresLike()
    conn.nested = True
    lane.lock_plan(conn, "plan:r:p6")
    conn.nested = False  # セーブポイントを戻すとロックは外れる
    lane.lock_plan(conn, "plan:r:p6")
    assert len(conn.sent) == 2
    conn.nested = True  # 外で取った排他は、中で呼んでも取り直さない
    lane.lock_plan(conn, "plan:r:p6")
    assert len(conn.sent) == 2


@pytest.mark.parametrize("fails", [False, True])
def test_a_borrowed_connection_forgets_the_plan_locks_when_it_is_returned(opened, fails):
    with contextlib.suppress(RuntimeError), store.borrow(opened.engine) as conn:
        info = conn.info
        info[store.PLAN_LOCKS_KEY] = {"plan:r:p6"}
        if fails:
            raise RuntimeError("戻す")
    assert store.PLAN_LOCKS_KEY not in info


# --- 行の検索は行のスプリントを指す ID だけを返す（#4685 の I2・受け入れ条件 3〜6） -----------------------------


def _row_sid(st, pid, lane_name, key):
    with store.transaction(st) as conn:
        return row_sprint(conn, pid, lane_name, key)


def _start(st, pid, lane_name, key):
    with store.transaction(st) as conn:
        return start_row_sprint(conn, pid, lane_name, key)


def _lane_events(st, pid, lane_name="a"):
    with store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, pid)
        return store.read_events(conn, view.lanes[lane_name].machine_id)


@pytest.mark.parametrize("wrong", ["name_without_prefix", "unknown", "other_row"])
def test_4685_a_row_that_recorded_a_sprint_it_does_not_own_is_not_found(opened, wrong):
    pid = _create(opened, _doc(_decl("a", [[1], [2]])))
    own, other = _row_sid(opened, pid, "a", "r1"), _row_sid(opened, pid, "a", "r2")
    recorded = {"name_without_prefix": own.split(":")[-1], "unknown": "nothing", "other_row": other}[wrong]
    with store.transaction(opened) as conn:
        record_start(conn, pid, "a", "r1", recorded)
    before = _lane_events(opened, pid)
    with store.transaction(opened) as conn:
        assert lane.sprint_row(conn, recorded) is None
        assert lane.end_row(conn, recorded, "completed", "workflow") is None
        assert lane.record_resumed(conn, recorded, "conductor") is None
        assert lane.record_answer(conn, recorded, {"answer": "x"}) is None
        assert lane.enter_phase(conn, recorded, "工程", "spec", None) is None
    assert _lane_events(opened, pid) == before


def test_4685_the_search_returns_the_row_that_owns_the_sprint_even_if_an_earlier_row_recorded_it(opened):
    pid = _create(opened, _doc(_decl("a", [[1], [2]])))
    second = _row_sid(opened, pid, "a", "r2")
    with store.transaction(opened) as conn:
        record_start(conn, pid, "a", "r1", second)
        draft = model.EventDraft("row_ended", "conductor", "r1", state="completed", payload={"sprint_id": second})
        lane.checked_write(conn, pid, "a", [draft])
        lane.start_row(conn, pid, "a", "r2", second)
        assert lane.sprint_row(conn, second)[2].key == "r2"
        lane.end_row(conn, second, "cancelled", "workflow")
    assert [r.state for r in _rows(opened, pid)[1]["a"]] == ["completed", "cancelled"]


def test_4685_the_search_takes_the_plan_lock_before_it_reads_the_rows_only_when_asked(opened, monkeypatch):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    sid = _start(opened, pid, "a", "r1")
    calls = []
    lock, read = lane.lock_plan, lane.read_plan
    monkeypatch.setattr(lane, "lock_plan", lambda conn, plan_id: (calls.append("lock"), lock(conn, plan_id))[1])
    monkeypatch.setattr(lane, "read_plan", lambda conn, plan_id: (calls.append("read"), read(conn, plan_id))[1])
    with store.transaction(opened) as conn:
        lane.sprint_row(conn, sid)
        assert calls == ["read"]
        calls.clear()
        lane.sprint_row(conn, sid, lock=True)
    assert calls == ["lock", "read"]


def test_4685_end_found_adds_the_payload_and_the_reason_to_the_end_of_the_row(opened):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    sid = _start(opened, pid, "a", "r1")
    with store.transaction(opened) as conn:
        found = lane.sprint_row(conn, sid, lock=True)
        lane.end_found(conn, found, "cancelled", "conductor", {"by": "human"}, "打ち切る")
    (ended,) = [e.draft for e in _lane_events(opened, pid) if e.draft.kind == "row_ended"]
    assert ended.payload == {"sprint_id": sid, "by": "human"} and ended.reason == "打ち切る"


@pytest.mark.parametrize("wrong", ["name_without_prefix", "unknown", "other_row"])
def test_cli_row_end_and_resumed_refuse_a_value_a_row_recorded_by_mistake(repo, detached, capsys, tmp_path, wrong):
    # #4685 の条件 3・4: 行に誤って記録された値と同じ値でも、行のスプリントでなければ何も書かずに断る
    run_cli(capsys, "start", write_plan_file(tmp_path / "plan.json", _doc(_decl("a", [[1], [2]]))))
    own, other = sprint_of_lane(repo, "a", "r1"), sprint_of_lane(repo, "a", "r2")
    sid = {"name_without_prefix": own.split(":")[-1], "unknown": "nothing", "other_row": other}[wrong]
    root = command.store_root_of(repo)
    with store.open_store(store.default_url(root), root) as st, store.transaction(st) as conn:
        record_start(conn, plan.plan_id(command.repo_id(repo), "p6"), "a", "r1", sid)
    before = event_counts(repo, "p6")
    for argv in (("end", sid, "--outcome", "completed"), ("resumed", sid)):
        code, out = run_cli(capsys, "row", *argv)
        assert out["status"] == "stopped" and code == causes.exit_code("refused")
        assert "行を書かなかった" in out["summary"] and "スプリントのステートマシンの ID" in out["cause"]["detail"]
    assert event_counts(repo, "p6") == before


def test_cli_row_end_searches_the_row_once(repo, detached, capsys, tmp_path, monkeypatch):
    run_cli(capsys, "start", write_plan_file(tmp_path / "plan.json", _doc(_decl("a", [[1]]))))
    sid = sprint_of_lane(repo, "a", "r1")
    run_cli(capsys, "row", "start", "p6", "a", "r1", "--sprint", sid)
    calls, search = [], lane.sprint_row
    monkeypatch.setattr(lane, "sprint_row", lambda *a, **k: (calls.append(k), search(*a, **k))[1])
    assert run_cli(capsys, "row", "end", sid, "--outcome", "completed")[0] == 0
    assert calls == [{"lock": True}]
