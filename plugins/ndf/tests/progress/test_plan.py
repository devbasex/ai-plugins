"""計画のステートマシンとサブコマンド `ndf lanes`（#3097 の受け入れ条件 1・4・5）。"""

from __future__ import annotations

import dataclasses
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa

from ndf import cli, contracts, identity
from ndf.adapters.git import GitError
from ndf.contracts import causes, internal
from ndf.core import durable, places
from ndf.progress import command, definition, lane, model, plan, store
from ndf.progress.lane import fold
from ndf.progress.lane import launch
from ndf.progress.plan import after_refs
from ndf.progress.plan import cli as plan_cli
from ndf.progress.plan import run as plan_run
from plan_decls import REPO, doc, sprint_decl, sprint_doc, work
from plan_decls import decl as _decl
from plan_cli_calls import event_counts as _event_counts
from plan_cli_calls import outside_sprint as _outside_sprint
from plan_cli_calls import run_cli as _cli
from plan_cli_calls import sprint_of_lane as _sprint_of_lane
from plan_cli_calls import write_plan_file as _plan_file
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


# --- レーンをまたぐ変更（オーガナイザー） --------------------------------------------------------------


def test_lane_added_to_a_running_plan_answers_the_request(opened):
    pid = _two(opened)
    with store.transaction(opened) as conn:
        req = plan.open_request(conn, pid, {"lane": "a", "want": "レーンを足す"}, "課題が増えた", "workflow")
        plan.add_lane(conn, pid, _decl("c", [[7]], touches=("docs/",)), req)
    view, rows = _view(opened, pid)
    assert list(view.lanes) == ["a", "b", "c"] and [r.key for r in rows["c"]] == ["r1"]
    assert view.open_requests() == [] and view.requests[req].closed


QUESTION = {"tool_use_id": "toolu_1", "session_id": "s1", "questions": [{"question": "設計を承認するか"}], "cwd": "/w", "at": "t"}


def test_lane_question_opens_one_request_until_the_organizer_closes_it(opened, refused):
    # レーンの質問は計画のリクエストになり、同じ質問は閉じるまで二重に載らない（#3035 の受け入れ条件 3）
    pid = _two(opened)
    wrapper = launch.wrapper_name(REPO, "p6", "b")
    with store.transaction(opened) as conn:
        key, new = plan.ask_request(conn, pid, wrapper, QUESTION)
        again, again_new = plan.ask_request(conn, pid, wrapper, QUESTION)
        other, other_new = plan.ask_request(conn, pid, wrapper, {**QUESTION, "tool_use_id": "toolu_2"})
    assert (new, again, again_new, other_new) == (True, key, False, True) and other != key
    view, _ = _view(opened, pid)
    body = view.requests[key].body
    assert view.requests[key].lane == "b" and body["kind"] == plan.QUESTION_KIND and body["questions"] == QUESTION["questions"]
    with store.transaction(opened) as conn:
        plan.close_request(conn, pid, key, "承認する")
        reopened, reopened_new = plan.ask_request(conn, pid, wrapper, QUESTION)
    assert reopened_new is True and reopened not in (key, other)
    reason = refused(opened, lambda conn: plan.ask_request(conn, pid, launch.wrapper_name(REPO, "p7", "b"), QUESTION))
    assert "レーンのものでない" in reason


def test_lane_that_breaks_a_rule_is_not_added(opened, refused):
    pid = _two(opened)
    assert "I19" in refused(opened, lambda conn: plan.add_lane(conn, pid, _decl("c", [[3]], touches=("docs/",))))
    view, _ = _view(opened, pid)
    assert list(view.lanes) == ["a", "b"]


def test_changed_lane_is_checked_against_the_other_lanes(opened, refused):
    pid = _two(opened)
    reason = refused(opened, lambda conn: plan.change_lane(conn, pid, "b", {"touches": ["src/a/x.py"]}, "広げる"))
    assert "I13" in reason
    with store.transaction(opened) as conn:
        plan.change_lane(conn, pid, "b", {"touches": ["src/a/x.py"], "after": ["a"]}, "a の後に回す")
    view, _ = _view(opened, pid)
    assert view.lanes["b"].touches == ("src/a/x.py",) and view.lanes["b"].after == ("a",)


def test_recorded_limits_of_older_versions_are_read_as_no_change(opened):
    # #3989 の受け入れ条件 3: 11.0.13 までの記録（作成・追加・変更・上限の変更の事象の max_lanes・max_plans・plans）を読める
    pid = _two(opened)
    before = _view(opened, pid)
    with store.transaction(opened) as conn:
        events = store.read_events(conn, pid)
        created = events[0].draft.payload
        old = [
            model.EventDraft("lane_changed", "organizer", lane.PLAN_ROW, reason="上限", payload={"max_lanes": 1, "max_plans": 2}),
            model.EventDraft("lane_changed", "organizer", "b", reason="本数", payload={"plans": 3}),
        ]
        plan._append(conn, pid, old)
    view, rows = _view(opened, pid)
    # 判定の入力の番号（#5298）は事象の番号なので、レーンの変更の事象が増えれば進む
    assert (dataclasses.replace(view, input_seqs=before[0].input_seqs), rows) == before
    legacy = {**created, "max_lanes": 6, "max_plans": 6}
    assert fold._plan_base(pid, legacy, "running").name == view.name
    spec = fold._spec("c", {"machine_id": "t-c", "kind": "sprint", "plans": 2, "touches": ["src/c"], "after": []})
    assert spec.touches == ("src/c",) and not hasattr(spec, "plans")


@pytest.mark.parametrize("key", ["max_lanes", "max_plans", "plans"])
def test_cli_refuses_a_plan_file_that_names_a_removed_limit(repo, capsys, tmp_path, key):
    # #3989 の受け入れ条件 2: 3 つの値のどれかを書いた計画の設定を init・start が名指して断る
    one = _decl("a", [[1]])
    body = _doc({**one, "plans": 1}) if key == "plans" else _doc(one, **{key: 6})
    path = _plan_file(tmp_path / "plan.json", body)
    for cmd in ("init", "start"):
        code, out = _cli(capsys, cmd, path)
        assert out["cause"]["kind"] == "invalid" and code == causes.exit_code("invalid") and key in out["summary"]
    lane_path = _plan_file(tmp_path / "lane.json", {**_decl("b", [[2]], touches=("src/b",)), "plans": 1})
    _cli(capsys, "start", _plan_file(tmp_path / "ok.json", _doc(one)))
    code, out = _cli(capsys, "lane", "add", "p6", lane_path)
    assert out["cause"]["kind"] == "invalid" and "plans" in out["summary"]


@pytest.mark.parametrize(
    "argv",
    [["limits", "p6", "--max-lanes", "7", "--reason", "x"], ["set", "p6", "a", "--plans", "2", "--reason", "x"]],
    ids=["limits-subcommand", "set-plans-option"],
)
def test_cli_has_no_limits_subcommand_and_no_plans_option(no_git, capsys, tmp_path, argv):
    # #3989 の受け入れ条件 1（#4217 で、子のプロセスを起動しない形に戻した）
    code, _ = _cli(capsys, "start", _plan_file(tmp_path / "plan.json", _doc(_decl("a", [[1]]))))
    assert code == 0
    assert plan_cli.main(argv) == causes.exit_code("invalid")
    _, out = _cli(capsys, "status", "p6")
    assert "max_lanes" not in out["metrics"] and "max_plans" not in out["metrics"]
    # 見守りプロセスが、導入済みのバージョンの形の番号をここから読む（#4304 の決定 13）
    assert out["metrics"]["formats"] == lane.current_formats()
    assert "plans" not in out["items"][0]


_LANE_KEYS = ("lane", "state", "after")
_ROW_KEYS = ("row", "state", "label", "input", "sprint_id")


def _shown(items):
    """status の項目のうち、#4550 の前からある欄だけ（足した欄を除いて比べる）。"""
    return [{**{k: i[k] for k in _LANE_KEYS}, "rows": [{k: r[k] for k in _ROW_KEYS} for r in i["rows"]]} for i in items]


def test_a_plan_of_input_and_rows_lanes_starts_and_shows_its_status_as_before(no_git, capsys, tmp_path):
    # #4550: スプリント実行計画を使わない今の形の計画は、今どおり作られて起動し、status の欄も変わらない
    first = {"name": "a", "touches": ["src/a"], "input": {"kind": "loop", "loop": "la"}}
    body = _doc(first, _decl("b", [[1], [2]], touches=("src/b",), after=("a",)))
    code, out = _cli(capsys, "start", _plan_file(tmp_path / "plan.json", body))
    assert code == 0 and out["metrics"]["state"] == "running"
    _, out = _cli(capsys, "status", "p6")
    pending = {"state": "pending", "label": "未着手", "sprint_id": None}
    assert _shown(out["items"]) == [
        {"lane": "a", "state": "pending", "after": [], "rows": [{"row": "r1", "input": first["input"], **pending}]},
        {
            "lane": "b",
            # スプリントの行は after を見ずに始まる（#4050 の決定 2）。after は実装のフェーズの前で待つ
            "state": "pending",
            "after": ["a"],
            "rows": [{"row": f"r{n}", "input": {"kind": "sprint", "issues": [n]}, **pending} for n in (1, 2)],
        },
    ]
    assert out["metrics"]["wakeable"] == [["a", "r1"], ["b", "r1"]]


def test_row_moved_to_another_lane(opened):
    pid = _two(opened)
    with store.transaction(opened) as conn:
        key = plan.move_row(conn, pid, ("a", "r2"), "b", "b で流す")
    _, rows = _view(opened, pid)
    assert [r.state for r in rows["a"]] == ["pending", "cancelled"]
    assert [(r.key, r.input["issues"]) for r in rows["b"]] == [("r1", [3]), (key, [2])]


# --- 中止と完了 ------------------------------------------------------------------------------------


def test_stop_cancels_pending_rows_and_hands_running_sprints_to_their_conductors(opened, refused):
    pid = _two(opened)
    sid = _run_sprint(opened, pid, "a", "r1", "s-a1", outcome=None)
    with store.transaction(opened) as conn:
        running = plan.stop_plan(conn, pid, "計画を放棄する")
    view, rows = _view(opened, pid)
    assert running == [sid] and view.state == "cancelled"
    assert [r.state for r in rows["a"]] == ["running", "cancelled"] and rows["b"][0].state == "cancelled"
    # 実行中の行は、レーンの conductor がスプリントを中止したときに終わる
    with store.transaction(opened) as conn:
        assert lane.end_row(conn, sid, "cancelled", "conductor") is None
    _, rows = _view(opened, pid)
    assert rows["a"][0].state == "cancelled"
    assert "中止" in refused(opened, lambda conn: plan.add_lane(conn, pid, _decl("c", [[9]], touches=("docs/",))))


def test_pause_keeps_the_rows_and_start_resumes_the_same_plan_from_where_it_stopped(opened, refused):
    """区切りで止めた計画は行を中止にせず、次の行を始めない。同じ名前の計画を始め直すと止めた所から続く。"""
    pid = _two(opened)
    sid = _run_sprint(opened, pid, "a", "r1", "s-a1", outcome=None)
    with store.transaction(opened) as conn:
        assert plan.pause_plan(conn, pid, "区切りで止める") == [sid]
    view, rows = _view(opened, pid)
    assert view.state == "paused" and [r.state for r in rows["a"]] == ["running", "pending"]
    assert lane.wakeable_lanes(view, rows) == []
    # 実行中の行は終わりまで流れる。次の行は止めている間は始められない
    with store.transaction(opened) as conn:
        lane.end_row(conn, sid, "completed", "conductor")
    assert "停止" in refused(opened, lambda conn: lane.start_row(conn, pid, "b", "r1", "s-b1"))
    assert "停止" in refused(opened, lambda conn: plan.pause_plan(conn, pid, "二度目"))
    with store.transaction(opened) as conn:
        plan.start_plan(conn, pid)
    view, rows = _view(opened, pid)
    assert view.state == "running" and lane.wakeable_lanes(view, rows) == [("a", "r2"), ("b", "r1")]


def test_a_paused_plan_can_still_be_stopped_now(opened, refused):
    pid = _two(opened)
    with store.transaction(opened) as conn:
        plan.pause_plan(conn, pid, "区切りで止める")
        plan.stop_plan(conn, pid, "放棄する")
    view, rows = _view(opened, pid)
    assert view.state == "cancelled" and rows["b"][0].state == "cancelled"
    assert "中止" in refused(opened, lambda conn: plan.start_plan(conn, pid))


def test_plan_completes_only_when_every_row_ended_and_no_request_is_open(opened):
    pid = _two(opened)
    with store.transaction(opened) as conn:
        assert plan.complete_plan(conn, pid) is False
        req = plan.open_request(conn, pid, {"lane": "a"}, "順番を変えたい", "organizer")
    for lane_name, key, name in (("a", "r1", "s1"), ("a", "r2", "s2"), ("b", "r1", "s3")):
        _run_sprint(opened, pid, lane_name, key, name)
    with store.transaction(opened) as conn:
        assert plan.complete_plan(conn, pid) is False
        plan.close_request(conn, pid, req, "採らない")
        assert plan.complete_plan(conn, pid) is True
    view, _ = _view(opened, pid)
    assert view.state == "completed"


def test_a_batched_release_closes_every_request_and_keeps_its_answer(opened):
    """まとめたリリースの回答は、まとめたリクエストをすべて閉じ、各リクエストに回答（バージョン・リリース記録の PR）を残す（#2783・#3128・#3136）。"""
    pid = _two(opened)
    with store.transaction(opened) as conn:
        ra = plan.open_request(conn, pid, {"lane": "a", "kind": "release"}, "リリースしたい", "workflow")
        rb = plan.open_request(conn, pid, {"lane": "b", "kind": "release"}, "リリースしたい", "workflow")
        plan.record_release(conn, pid, [ra, rb], plan.ReleaseAnswer(plan.REJECTED, "範囲を直してから"))
        rc = plan.open_request(conn, pid, {"lane": "a", "kind": "release"}, "出し直す", "workflow")
        plan.record_release(conn, pid, [rc], plan.ReleaseAnswer(plan.RELEASED, "出した", "10.28.0", "https://github.com/o/r/pull/900"))
        out = plan.status(conn, pid, datetime.now(UTC))
    view, _ = _view(opened, pid)
    assert view.open_requests() == []
    assert view.requests[ra].release == {"result": "rejected", "version": None, "release": None, "batch": [ra, rb]}
    assert view.requests[rc].release["release"] == "https://github.com/o/r/pull/900"
    assert out["metrics"]["releases"] == {"released": 1, "rejected": 2}


def test_a_lane_reads_the_answer_of_its_closed_request_from_status(opened):
    """閉じたリクエストの回答（バージョン・リリース記録の PR）を、レーンが status の closed_requests から読める（#3128）。"""
    pid = _two(opened)
    with store.transaction(opened) as conn:
        ra = plan.open_request(conn, pid, {"lane": "a", "kind": "release"}, "リリースしたい", "workflow")
        rb = plan.open_request(conn, pid, {"lane": "b", "kind": "release"}, "リリースしたい", "workflow")
        record = "https://github.com/o/r/pull/900"
        plan.record_release(conn, pid, [ra], plan.ReleaseAnswer(plan.RELEASED, "出した", "10.28.0", record))
        out = plan.status(conn, pid, datetime.now(UTC))
    assert out["metrics"]["open_requests"] == [{"request": rb, "lane": "b", "reason": "リリースしたい"}]
    (closed,) = out["metrics"]["closed_requests"]
    assert closed["request"] == ra and closed["lane"] == "a" and closed["closed"] == "出した"
    assert closed["release"] == {"result": "released", "version": "10.28.0", "release": record, "batch": [ra]}


@pytest.mark.parametrize(
    ("keys", "outcome", "version", "release"),
    [
        ([], "rejected", None, None),
        (["request-1", "request-1"], "rejected", None, None),
        (["request-1"], "failed", None, None),
        (["request-1"], "released", None, None),
        (["request-9"], "rejected", None, None),
        # リリースの識別子は 1 行（#4513。文脈の product_version の形）
        (["request-1"], "released", "main\nabc1234", "https://github.com/o/r/pull/900"),
        (["request-1"], "released", "  ", "https://github.com/o/r/pull/900"),
    ],
)
def test_a_batched_release_refuses_a_bad_answer(opened, keys, outcome, version, release):
    pid = _two(opened)
    with store.transaction(opened) as conn:
        plan.open_request(conn, pid, {"lane": "a", "kind": "release"}, "リリースしたい", "workflow")
    with store.transaction(opened) as conn, pytest.raises(model.Refused):
        plan.record_release(conn, pid, keys, plan.ReleaseAnswer(outcome, "理由", version, release))


def test_a_batched_release_keeps_a_distribution_id_that_is_not_a_version_number(opened):
    # バージョン番号を持たないリポジトリのまとめたリリース（#4513 の受け入れ条件 1 の前提）
    pid = _two(opened)
    with store.transaction(opened) as conn:
        ra = plan.open_request(conn, pid, {"lane": "a", "kind": "release"}, "リリースしたい", "workflow")
        plan.record_release(conn, pid, [ra], plan.ReleaseAnswer(plan.RELEASED, "出した", "main abc1234", "https://github.com/o/r/pull/900"))
    with store.transaction(opened) as conn:
        (closed,) = [r for r in plan.closed_requests(plan.lane.read_plan(conn, pid)[0]) if r["release"]]
    assert closed["release"]["version"] == "main abc1234"


def test_status_is_built_from_the_two_tables(opened):
    pid = _two(opened)
    _run_sprint(opened, pid, "a", "r1", "s1")
    with store.transaction(opened) as conn:
        out = plan.status(conn, pid, datetime.now(UTC))
    assert out["status"] == "ok" and out["metrics"]["state"] == "running"
    assert [(i["lane"], i["state"]) for i in out["items"]] == [("a", "pending"), ("b", "pending")]
    assert [r["label"] for r in out["items"][0]["rows"]] == ["完了", "未着手"]
    assert out["metrics"]["wakeable"] == [["a", "r2"], ["b", "r1"]] and out["metrics"]["complete"] is False


# --- サブコマンド ----------------------------------------------------------------------------------------


@pytest.fixture
def repo(tmp_path, monkeypatch, detached):
    path = tmp_path / "work"
    path.mkdir()
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    monkeypatch.chdir(path)
    yield path
    durable.release_store(command.store_root_of(path))


def test_subcommand_is_in_the_table():
    assert cli.COMMANDS[plan.TOOL] == plan_cli.__name__


def test_cli_refuses_a_plan_file_of_the_wrong_shape(repo, capsys, tmp_path):
    path = _plan_file(tmp_path / "plan.json", {"version": 1, "name": "P 6", "rules": [], "lanes": []})
    code, out = _cli(capsys, "init", path)
    assert out["cause"]["kind"] == "invalid" and code == causes.exit_code("invalid")


@pytest.mark.parametrize(("version", "kind"), [(2, "precondition"), (0, "invalid"), ("2", "invalid"), (None, "invalid")])
def test_a_plan_file_of_a_newer_version_is_told_from_the_wrong_shape(capsys, monkeypatch, tmp_path, version, kind):
    path = Path(_plan_file(tmp_path / "plan.json", {**_doc(_decl("a", [[1]])), "version": version}))
    # 設定を読むまでの経路（保存先を開く）を通さず、読み手の例外がエントリポイントで停止理由になることだけを見る
    monkeypatch.setattr(plan_cli, "_dispatch", lambda a, cwd: plan.read_doc(path, plan.PLAN_SCHEMA, "計画の設定"))
    code = cli.main(["lanes", "init", str(path)])
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == kind and code == causes.exit_code(kind)


# --- 2 つの計画のファイル（#4550 の受け入れ条件 2） -----------------------------------------------------------

# 設計書の「データ構造」の 2 つの例
S2400 = sprint_doc(
    "s2400",
    work("review-scope", [3004, 3001], ("plugins/ndf/skills/cross-review/",)),
    work("issue-3010", [3010], ("docs/",), after=("review-scope",), args=["--mode", "light"]),
)
P1 = {
    "version": 1,
    "name": "p1",
    "rules": ["マージの衝突は base-sync で解く"],
    "lanes": [
        {"name": "lroot", "input": {"kind": "loop", "loop": "lroot"}, "touches": ["plugins/ndf/"]},
        sprint_decl("lfac", "s2400", after=("lroot",)),
        {"name": "ldoc", "input": {"kind": "sprint", "issues": [3020]}, "touches": ["README.md"], "after": ["lfac/review-scope"]},
    ],
}


def _both(touches=("src/",), name="a-1"):
    """同じ触る場所と名前を、並列開発計画のレーンとスプリント実行計画の作業に書いた 2 つの文書。"""
    lanes = _doc({"name": name, "touches": list(touches), "input": {"kind": "sprint", "issues": [1]}})
    return (lanes, plan.PLAN_SCHEMA), (sprint_doc("s1", work(name, [1], touches)), plan.SPRINT_PLAN_SCHEMA)


@pytest.mark.parametrize(
    ("touches", "name", "ok"),
    [((), "a-1", True), (("src/",), "a-1", True), (("",), "a-1", False), (("src/",), "A_1", False)],
    ids=["empty", "path", "empty-string", "bad-name"],
)
def test_the_two_plans_take_the_common_items_the_same_way(touches, name, ok):
    got = [contracts.schema_errors(body, schema) == [] for body, schema in _both(touches, name)]
    assert got == [ok, ok]


def test_the_examples_of_the_two_plans_pass_their_schemas():
    assert contracts.schema_errors(S2400, plan.SPRINT_PLAN_SCHEMA) == [] and contracts.schema_errors(P1, plan.PLAN_SCHEMA) == []


@pytest.mark.parametrize(
    "lane_decl",
    [
        {**sprint_decl("x", "s1"), "touches": ["src/"]},
        {**sprint_decl("x", "s1"), "input": {"kind": "sprint", "issues": [1]}, "touches": ["src/"]},
        {"name": "x", "touches": ["src/"]},
        {"name": "x", "input": {"kind": "sprint", "issues": [1]}},
    ],
    ids=["sprint-plan-with-touches", "sprint-plan-and-input", "no-first-input", "input-without-touches"],
)
def test_a_lane_takes_exactly_one_first_input_and_touches_only_without_a_sprint_plan(lane_decl):
    assert contracts.schema_errors(lane_decl, plan.LANE_SCHEMA) != []


def _write(path: Path, body) -> Path:
    path.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
    return path


def test_a_plan_file_is_read_as_the_kind_its_top_items_name(tmp_path):
    sprint = plan.read_plan_file(_write(tmp_path / "s.json", S2400))
    parallel = plan.read_plan_file(_write(tmp_path / "p.json", P1))
    assert (sprint.kind, sprint.doc, sprint.digest) == ("sprint_plan", S2400, plan.plan_digest(S2400))
    assert (parallel.kind, parallel.path) == ("parallel_plan", tmp_path / "p.json")


@pytest.mark.parametrize(
    "body",
    ["{", {"version": 1, "name": "x"}, {**S2400, "lanes": P1["lanes"]}, {**S2400, "goal": ""}, {**P1, "name": "P 1"}],
    ids=["broken-json", "no-kind", "both-kinds", "wrong-sprint-plan", "wrong-parallel-plan"],
)
def test_a_plan_file_that_cannot_be_read_is_refused_as_input(tmp_path, body):
    with pytest.raises(plan.PlanInputError):
        plan.read_plan_file(_write(tmp_path / "x.json", body))


@pytest.mark.parametrize("body", [S2400, P1], ids=["sprint-plan", "parallel-plan"])
def test_a_newer_plan_file_is_told_before_its_shape(tmp_path, body):
    # 形も違う（name が誤り）が、形のバージョンの確かめが先に当たる
    with pytest.raises(internal.InternalError) as got:
        plan.read_plan_file(_write(tmp_path / "x.json", {**body, "version": 2, "name": "X"}))
    assert got.value.kind == "precondition"


def test_plan_inputs_are_the_head_and_the_sprint_plans_after_it(tmp_path):
    other = sprint_doc("s2401", work("one", [3030]))
    got = plan.read_inputs([_write(tmp_path / "p.json", P1), _write(tmp_path / "a.json", S2400), _write(tmp_path / "b.json", other)])
    assert got.head.kind == "parallel_plan" and {n: f.doc for n, f in got.sprint_plans.items()} == {"s2400": S2400, "s2401": other}
    alone = plan.read_inputs([_write(tmp_path / "p.json", P1)])
    assert alone.head.doc == P1 and alone.sprint_plans == {}


@pytest.mark.parametrize(
    ("first", "second", "error"),
    [
        (S2400, sprint_doc("s2401", work("one", [1])), plan.PlanInputError),
        (P1, P1, plan.PlanInputError),
        (P1, sprint_doc("p1", work("one", [1])), model.Refused),
    ],
    ids=["after-a-lone-sprint-plan", "parallel-plan-after-the-head", "same-name"],
)
def test_plan_inputs_refuse_a_wrong_line_of_files(tmp_path, first, second, error):
    paths = [_write(tmp_path / "1.json", first), _write(tmp_path / "2.json", second)]
    with pytest.raises(error) as got:
        plan.read_inputs(paths)
    if error is model.Refused:
        assert "p1" in got.value.reason and str(paths[0]) in got.value.reason and str(paths[1]) in got.value.reason


def test_the_digest_of_a_plan_ignores_key_order_only():
    reordered = json.loads(json.dumps(dict(reversed(list(S2400.items())))))
    assert plan.plan_digest(reordered) == plan.plan_digest(S2400) != plan.plan_digest({**S2400, "goal": "別の目標"})


# --- 2 つの計画から組む（#4550 の受け入れ条件 3） ------------------------------------------------------------


def test_the_two_plans_make_lanes_whose_rows_are_the_works_in_order(opened, tmp_path):
    inputs = plan.read_inputs([_write(tmp_path / "p1.json", P1), _write(tmp_path / "s2400.json", S2400)])
    source = plan.source_of(inputs)
    assert source == {"kind": "parallel_plan", "digest": plan.plan_digest(P1), "sprint_plans": {"s2400": plan.plan_digest(S2400)}}
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, P1, True, {"s2400": S2400}, source)
        out = plan.status(conn, pid, datetime.now(UTC))
    items = {i["lane"]: i for i in out["items"]}
    assert (items["lfac"]["goal"], "goal" in items["lroot"]) == (S2400["goal"], False)
    assert [(r["row"], r["work"], r["input"]) for r in items["lfac"]["rows"]] == [
        ("r1", "review-scope", {"kind": "sprint", "issues": [3004, 3001]}),
        ("r2", "issue-3010", {"kind": "sprint", "issues": [3010], "args": ["--mode", "light"]}),
    ]
    # 別のレーンの after は作業の名前で書き、行のキーで保存する
    assert ["work" in r for r in items["ldoc"]["rows"]] == [False] and items["ldoc"]["after"] == ["lfac/r1"]
    view, rows = _view(opened, pid)
    assert view.source == source and view.lanes["lfac"].sprint_plan == "s2400"
    assert view.lanes["lfac"].touches == ("plugins/ndf/skills/cross-review/", "docs/") and rows["lfac"][1].touches == ("docs/",)
    assert after_refs.works_by_lane(view, rows) == {"lfac": {"review-scope": "r1", "issue-3010": "r2"}}
    # 先のレーンが終われば、作業の最初の行が実装のフェーズへ入れる（スプリントの行は after を見ずに始まる。#4050 の決定 2）
    _run_sprint(opened, pid, "lroot", "r1", "s-root")
    view, rows = _view(opened, pid)
    free = [(n, k) for n, k in lane.wakeable_lanes(view, rows) if not lane.implementation_wait(view, rows, n, k)]
    assert free == [("lfac", "r1")]


def test_a_row_made_from_a_work_is_not_moved_to_another_lane(opened, refused):
    # I37: 移す先へは入力しか渡せず、作業の名前・触る場所と、その行を待つ after が移らない。移し方は lane add --replace を案内する
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, P1, True, {"s2400": S2400})
    reason = refused(opened, lambda conn: plan.move_row(conn, pid, ("lfac", "r1"), "ldoc", "ldoc で流す"))
    assert "review-scope" in reason and "lane add --replace" in reason
    _, rows = _view(opened, pid)
    assert [r.state for r in rows["lfac"]] == ["pending", "pending"] and len(rows["ldoc"]) == 1


_OTHER_P1 = {
    "version": 1,
    "name": "p1",
    "rules": [],
    "lanes": [{"name": "x", "touches": ["src/"], "input": {"kind": "loop", "loop": "lx"}}],
}


def _refused_as_another_plan(out: dict, code: int, name: str, kind_label: str) -> None:
    assert out["cause"]["kind"] == "invalid" and code == causes.exit_code("invalid")
    assert "同じ名前の別の計画" in out["summary"] and kind_label in out["summary"] and f"--resume {name}" in out["summary"]


def test_cli_start_refuses_another_plan_of_the_same_name_as_a_plan_init_made(no_git, capsys, tmp_path):
    # 作業から作った計画に、同じ名前の別の並列開発計画を渡すと、保存済みの計画を起動せずに断る
    _cli(capsys, "init", str(_write(tmp_path / "p1.json", P1)), str(_write(tmp_path / "s2400.json", S2400)))
    code, out = _cli(capsys, "start", _plan_file(tmp_path / "other.json", _OTHER_P1))
    _refused_as_another_plan(out, code, "p1", "並列開発計画")
    _, out = _cli(capsys, "status", "p1")
    assert out["metrics"]["state"] == "pending"


def test_cli_start_refuses_a_file_whose_lane_points_to_a_sprint_plan_against_a_plan_of_the_existing_form(no_git, capsys, tmp_path):
    # 既存形式で作った同じ名前の計画があると、スプリント実行計画を指す計画のファイルは別の計画として断る
    code, _ = _cli(capsys, "init", _plan_file(tmp_path / "old.json", _OTHER_P1))
    assert code == 0
    code, out = _cli(capsys, "start", str(_write(tmp_path / "p1.json", P1)), str(_write(tmp_path / "s2400.json", S2400)))
    _refused_as_another_plan(out, code, "p1", "並列開発計画")
    _, out = _cli(capsys, "status", "p1")
    assert out["metrics"]["state"] == "pending"


_TWO_SPRINT_PLANS = {"version": 1, "name": "p2", "rules": [], "lanes": [sprint_decl("la", "sa"), sprint_decl("lb", "sb")]}


def test_cli_start_resumes_with_the_same_files_in_any_order_after_them(no_git, capsys, tmp_path):
    head = str(_write(tmp_path / "p2.json", _TWO_SPRINT_PLANS))
    sa_ = str(_write(tmp_path / "sa.json", sprint_doc("sa", work("a", [1], ("src/a/",)))))
    sb_ = str(_write(tmp_path / "sb.json", sprint_doc("sb", work("b", [2], ("src/b/",)))))
    code, out = _cli(capsys, "start", head, sa_, sb_)
    assert code == 0 and out["metrics"]["state"] == "running"
    _cli(capsys, "stop", "p2", "--reason", "区切り")
    code, out = _cli(capsys, "start", head, sb_, sa_)
    assert code == 0 and out["metrics"]["state"] == "running"


def test_cli_start_refuses_another_plan_of_the_name_of_a_lone_sprint_plan(no_git, capsys, tmp_path):
    s1 = sprint_doc("s1", work("only", [7]))
    path = str(_write(tmp_path / "s1.json", s1))
    code, _ = _cli(capsys, "init", path)
    assert code == 0
    changed = str(_write(tmp_path / "s1-changed.json", {**s1, "goal": "別の目標"}))
    parallel = _plan_file(tmp_path / "s1-parallel.json", {**_OTHER_P1, "name": "s1"})
    for other in (changed, parallel):
        code, out = _cli(capsys, "start", other)
        _refused_as_another_plan(out, code, "s1", "スプリント実行計画")
    # 単独のスプリント実行計画に続けてファイルを渡すと、計画があっても先に断る
    code, out = _cli(capsys, "start", path, str(_write(tmp_path / "s2.json", sprint_doc("s2", work("a", [8])))))
    assert out["cause"]["kind"] == "invalid" and "単独のスプリント実行計画" in out["summary"]
    _, out = _cli(capsys, "status", "s1")
    assert out["metrics"]["state"] == "pending"
    code, out = _cli(capsys, "start", path)
    assert code == 0 and out["metrics"]["state"] == "running"


def test_start_refuses_a_file_for_a_plan_of_an_older_version_and_points_to_resume(opened, tmp_path):
    # source を持たない前のバージョンの計画は、渡したファイルが作成に使ったものか確かめられないので、従来の形式のファイルでも
    # 何も書かずに断り、--resume を案内する。--resume なら名前で再開する
    # （https://github.com/devbasex/ai-plugins/pull/4852 のレビュー: source の無い計画に同じ名前のファイルを渡すと、名前だけで保存済みの別の計画が起動する）
    body = _doc(_decl("a", [[1]]))
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, body, False)
    inputs = plan.read_inputs([_write(tmp_path / "p6.json", _doc(_decl("b", [[2]])))])
    with pytest.raises(plan.PlanInputError, match=f"--resume {body['name']}"), store.transaction(opened) as conn:
        plan.start_from(conn, REPO, inputs)
    assert _view(opened, pid)[0].state == "pending"
    with store.transaction(opened) as conn:
        assert plan.resume_plan(conn, REPO, body["name"]) == (pid, "pending")
    view, rows = _view(opened, pid)
    assert view.state == "running" and list(rows) == ["a"]


@pytest.mark.parametrize("given", ["sprint_plan", "parallel_without_file", "parallel_of_the_old_form"])
def test_source_mismatch_refuses_any_file_against_a_plan_of_an_older_version(tmp_path, given):
    # source を持たない前のバージョンの計画（saved が None）には、形式によらず同じ名前のファイルを断り、--resume を案内する。
    # 断る条件は saved だけで決まるので、DB を開かずに確かめる
    name = doc()["name"]
    bodies = {
        "sprint_plan": sprint_doc(name, work("w", [2])),
        "parallel_without_file": _doc(sprint_decl("x", "s1")),
        "parallel_of_the_old_form": _doc(_decl("b", [[2]])),
    }
    reason = plan.source_mismatch(None, plan.read_inputs([_write(tmp_path / "new.json", bodies[given])]))
    assert reason is not None and f"--resume {name}" in reason and "前のバージョン" in reason


def test_cli_start_resume_restarts_the_saved_plan_after_its_file_was_edited(no_git, capsys, tmp_path):
    s1 = sprint_doc("s1", work("one", [7]), work("two", [8]))
    path = tmp_path / "s1.json"
    _cli(capsys, "start", str(_write(path, s1)))
    _, out = _cli(capsys, "stop", "s1", "--reason", "区切り")
    assert out["next"]["argv"][1:] == [plan.TOOL, "start", "--resume", "s1"] and "ask" not in out["next"]
    _write(path, sprint_doc("s1", work("one", [7])))
    code, out = _cli(capsys, "start", str(path))
    assert out["cause"]["kind"] == "invalid"
    code, out = _cli(capsys, "start", "--resume", "s1")
    assert code == 0 and out["metrics"]["state"] == "running"
    _, out = _cli(capsys, "status", "s1")
    assert [r["work"] for r in out["items"][0]["rows"]] == ["one", "two"]


def test_cli_start_resume_does_not_make_a_plan_that_is_not_saved(no_git, capsys):
    code, out = _cli(capsys, "start", "--resume", "nothing")
    assert out["cause"]["kind"] == "refused" and code != 0 and "nothing" in out["summary"]
    _, out = _cli(capsys, "status", "nothing")
    assert out["cause"]["kind"] == "refused"


@pytest.fixture
def prepared(monkeypatch):
    """保存先の準備（旧い形の退避を含む `command.prepare_checkout_store`）を呼んだ作業ディレクトリを記録する（呼び出しはそのまま通す）。"""
    calls: list[Path] = []
    real = command.prepare_checkout_store

    def record(cwd: Path) -> tuple[Path, str]:
        calls.append(cwd)
        return real(cwd)

    monkeypatch.setattr(command, "prepare_checkout_store", record)
    return calls


@pytest.mark.parametrize("argv", [["start"], ["start", "x.json", "--resume", "s1"]], ids=["neither", "both"])
def test_cli_start_takes_either_files_or_resume(no_git, prepared, capsys, argv):
    # 引数の組み合わせの誤りは、保存先を準備する前に断る
    # （https://github.com/devbasex/ai-plugins/pull/4852 のレビュー: 引数なしとファイル・--resume の併用を、旧い形の保存先を退避しうる準備の後で断っていた）
    code, out = _cli(capsys, *argv)
    assert out["cause"]["kind"] == "invalid" and code == causes.exit_code("invalid")
    assert prepared == []


def test_cli_start_resume_refuses_a_missing_plan_before_preparing_the_store(no_git, prepared, capsys, tmp_path):
    # 保存先が無くても、別の計画だけがあっても、無い計画の --resume は保存先を準備せずに断る
    # （https://github.com/devbasex/ai-plugins/pull/4852 のレビュー: 無い計画の --resume を、保存先の準備と書き込める DB を開いた後で断っていた）
    root = tmp_path / "store"
    code, out = _cli(capsys, "start", "--resume", "nothing")
    assert out["cause"]["kind"] == "refused" and "nothing" in out["summary"]
    assert prepared == [] and not root.exists()
    _cli(capsys, "init", str(_write(tmp_path / "s1.json", sprint_doc("s1", work("one", [7])))))
    prepared.clear()
    code, out = _cli(capsys, "start", "--resume", "nothing")
    assert out["cause"]["kind"] == "refused" and "nothing" in out["summary"] and prepared == []


def test_cli_start_resume_stops_before_retiring_a_store_of_an_older_form(no_git, prepared, capsys, tmp_path):
    # 再開に保存先の移行が要るなら、退避する前に移行が要ることを伝えて止まる
    # （https://github.com/devbasex/ai-plugins/pull/4852 のレビュー: --resume が、旧い形の保存先を退避してから計画を探していた）
    root = tmp_path / "store"
    root.mkdir()
    old = root / "state.db"
    old.write_text("旧い形の保存先", encoding="utf-8")
    code, out = _cli(capsys, "start", "--resume", "s1")
    assert out["cause"]["kind"] == "precondition" and "移行" in out["summary"] and code != 0
    assert prepared == [] and sorted(root.iterdir()) == [old]


@pytest.mark.parametrize(
    ("args", "ok"),
    [
        ({"plan_file": "p.json"}, True),
        ({"plan_file": "p.json", "sprint_plan_files": ["s.json"]}, True),
        ({"--resume": "s1"}, True),
        ({}, False),
        ({"plan_file": "p.json", "--resume": "s1"}, False),
        ({"sprint_plan_files": ["s.json"], "--resume": "s1"}, False),
    ],
    ids=["file", "files", "resume", "neither", "both", "files-with-resume"],
)
def test_args_schema_of_start_takes_either_files_or_resume_like_the_cli(args, ok):
    errs = contracts.schema_errors({"subcommand": "start", **args}, "schemas/io/lanes.args.schema.json")
    assert (errs == []) is ok


def test_cli_start_resumes_a_plan_that_init_made_from_the_existing_form(no_git, capsys, tmp_path):
    # init は既存形式（input・rows だけ）の計画にも source を書く。スプリント実行計画を使わない計画は、同じファイルで start できる
    doc = {
        "version": 1,
        "name": "p0",
        "rules": [],
        "lanes": [{"name": "x", "touches": ["src/"], "input": {"kind": "loop", "loop": "lx"}}],
    }
    path = _plan_file(tmp_path / "p0.json", doc)
    code, _ = _cli(capsys, "init", path)
    assert code == 0
    code, out = _cli(capsys, "start", path)
    assert code == 0 and out["metrics"]["state"] == "running"


def test_works_are_lined_up_after_what_they_wait_for_then_by_the_file_order():
    # I35: ファイルの並びが b・a・c で b が c の後なら、a・c・b に並ぶ
    works = [work("b", [1], after=("c",)), work("a", [2]), work("c", [3])]
    assert [w["name"] for w in plan.work_order(works)] == ["a", "c", "b"]
    assert [w["name"] for w in plan.work_order(works[1:])] == ["a", "c"]


def test_after_names_a_work_of_a_sprint_plan_lane_by_its_name():
    works = {"lfac": {"review-scope": "r1", "issue-3010": "r2"}}
    assert plan.resolve_after(["lfac/review-scope", "lfac", "ldoc/r2"], works) == (["lfac/r1", "lfac", "ldoc/r2"], [])
    # 作業のレーンの行はキーで指せない（r1 という作業が無ければ断る）
    _, errs = plan.resolve_after(["lfac/r1"], works)
    assert len(errs) == 1 and "lfac/r1" in errs[0] and "I21" in errs[0]


def test_a_lone_sprint_plan_is_built_into_a_plan_of_one_lane():
    built = plan.single_plan_doc(sprint_doc("s1", work("a", [1])))
    assert built == {"version": 1, "name": "s1", "rules": [], "lanes": [{"name": "s1", "sprint_plan": "s1"}]}
    assert contracts.schema_errors(built, plan.PLAN_SCHEMA) == []


_ONE = {"s1": sprint_doc("s1", work("a", [1]))}


@pytest.mark.parametrize(
    ("body", "sprint_plans", "rule"),
    [
        (_doc(sprint_decl("x", "s1")), {"s1": sprint_doc("s1", work("a", [1]), work("a", [2]))}, "I31"),
        (_doc(sprint_decl("x", "s1")), {"s1": sprint_doc("s1", work("a", [1], after=("z",)))}, "I32"),
        (_doc(sprint_decl("x", "s1")), {"s1": sprint_doc("s1", work("a", [1], after=("b",)), work("b", [2], after=("a",)))}, "I32"),
        (_doc(sprint_decl("x", "s1")), {"s1": sprint_doc("s1", work("a", [1]), work("b", [1]))}, "I33"),
        (_doc(sprint_decl("x", "s1")), {}, "I34"),
        (_doc(sprint_decl("x", "s1"), sprint_decl("y", "s1")), _ONE, "I34"),
        (_doc(_decl("x", [[2]])), _ONE, "I34"),
        (_doc(sprint_decl("x", "s1"), _decl("y", [[2]], touches=("docs/",), after=("x/r1",))), _ONE, "I21"),
    ],
    ids=["same-work-name", "after-nowhere", "after-cycle", "same-issue", "not-given", "two-lanes", "not-pointed", "row-key"],
)
def test_creation_from_plans_that_disagree_leaves_nothing(opened, refused, body, sprint_plans, rule):
    assert rule in refused(opened, lambda conn: plan.create_plan(conn, REPO, body, True, sprint_plans))
    with store.transaction(opened) as conn:
        assert store.read_machine(conn, plan.plan_id(REPO, "p6")) is None


def test_cli_init_makes_a_plan_from_the_two_plans_or_from_a_lone_sprint_plan(no_git, capsys, tmp_path):
    code, out = _cli(capsys, "init", str(_write(tmp_path / "p1.json", P1)), str(_write(tmp_path / "s2400.json", S2400)))
    assert code == 0 and out["metrics"]["plan"] == "p1"
    _, out = _cli(capsys, "status", "p1")
    assert [r["work"] for i in out["items"] if i["lane"] == "lfac" for r in i["rows"]] == ["review-scope", "issue-3010"]
    # 単独のスプリント実行計画は、同じ名前のレーン 1 つの計画になる（組んだ計画は I34 の (4) に当てない）
    lone = sprint_doc("s1", work("only", [7]))
    code, out = _cli(capsys, "init", str(_write(tmp_path / "s1.json", lone)))
    assert code == 0 and out["metrics"]["plan"] == "s1"
    _, out = _cli(capsys, "status", "s1")
    assert [(i["lane"], i["goal"], [r["work"] for r in i["rows"]]) for i in out["items"]] == [("s1", lone["goal"], ["only"])]
    # 単独のスプリント実行計画に続けてファイルを渡すと、何も作らずに断る
    code, out = _cli(capsys, "init", str(_write(tmp_path / "s2.json", sprint_doc("s2", work("a", [8])))), str(tmp_path / "s1.json"))
    assert out["cause"]["kind"] == "invalid" and code == causes.exit_code("invalid")
    _, out = _cli(capsys, "status", "s2")
    assert out["cause"]["kind"] == "refused"


def test_cli_status_of_an_unknown_plan_is_refused(repo, capsys):
    code, out = _cli(capsys, "status", "nothing")
    assert out["cause"]["kind"] == "refused" and code != 0


# --- 現状固定（I-005: 停止の変換 `_stopped` を `ndf progress` の側と一つにする前） -------------------------------

_CPE = subprocess.CalledProcessError(128, ["git", "rev-parse"])
_GIT_OUTSIDE = f"git の中で打つ（チェックアウトの保存先を求められない）: {_CPE}"


class _ReasonedStop(durable.StoreStopped):
    reason = "locked"


@pytest.mark.parametrize(
    ("exc", "kind", "detail", "items", "metrics"),
    [
        (model.Refused("断った"), "refused", "断った", [], {}),
        (model.Refused("既にある", current_id="m-1"), "refused", "既にある", [], {"current_id": "m-1"}),
        (lane.FormatMismatch("形が違う"), "format_mismatch", "形が違う", [], {}),
        (
            durable.StoreStopped("保存先が壊れた", (Path("/s/a"), Path("/s/b"))),
            "store_broken",
            "保存先が壊れた",
            [{"path": "/s/a"}, {"path": "/s/b"}],
            {},
        ),
        (_ReasonedStop("使えない", (Path("/s/a"),)), "store_broken", "使えない", [{"path": "/s/a", "reason": "locked"}], {}),
        (store.StoreUnreachable("繋げない"), "store_unreachable", "繋げない", [], {}),
        # 本文（SQL など）は出さず、種類の名前だけを出す
        (
            sa.exc.OperationalError("SELECT secret", {}, Exception("x")),
            "store_unreachable",
            "ステートマシンの DB を使えない: OperationalError",
            [],
            {},
        ),
        # NOTE: 現状固定。IdentityError の kind（ここでは legacy_running）を見ずに config_broken にする（`ndf progress` も同じ）
        (identity.IdentityError("名前が無い", kind="legacy_running"), "config_broken", "名前が無い", [], {}),
        (_CPE, "precondition", _GIT_OUTSIDE, [], {}),
        (contracts.ContractError("形が違う"), "invalid", "形が違う", [], {}),
        # NOTE: 現状固定。`ndf progress` は errors を items に載せるが、`ndf lanes` は載せない
        (definition.WorkflowDefError(["a", "b"]), "invalid", "工程の定義が検査を通らない: a; b", [], {}),
        (GitError("git が失敗"), "invalid", "git が失敗", [], {}),
    ],
)
@pytest.mark.parametrize("argv", [("status", "p6"), ("stop", "p6", "--reason", "r")])
def test_cli_turns_each_stoppable_error_into_a_stopped_result(monkeypatch, capsys, argv, exc, kind, detail, items, metrics):
    def boom(cwd):
        raise exc

    monkeypatch.setattr(command, "store_root_of", boom)
    code, out = _cli(capsys, *argv)
    assert code == causes.exit_code(kind)
    assert out == {
        "tool": plan.TOOL,
        "status": "stopped",
        "summary": detail,
        "items": items,
        "metrics": metrics,
        "cause": {"kind": kind, "detail": detail},
    }


def test_cli_lets_an_error_outside_the_stoppable_kinds_through(monkeypatch, capsys):
    def boom(cwd):
        raise ValueError("想定の外")

    monkeypatch.setattr(command, "store_root_of", boom)
    with pytest.raises(ValueError, match="想定の外"):
        plan_cli.main(["status", "p6"])


# --- 現状固定（I-006: 保存先を求める `_where` を `ndf progress` の側と一つにする前） ----------------------------


@pytest.fixture
def advanced(monkeypatch):
    """`lanes run` が耐久ワークフローへ渡す保存先（`run.Where`）を記録し、進めずに断る。"""
    seen = []

    def advance(where, name, policy, before=None):
        seen.append(where)
        raise model.Refused("進めない")

    monkeypatch.setattr(plan_run, "advance", advance)
    return seen


def test_cli_run_hands_the_checkout_store_and_the_repo_path(repo, capsys, advanced):
    code, out = _cli(capsys, "run", "p6")
    assert out["cause"]["kind"] == "refused" and code == causes.exit_code("refused")
    root = command.store_root_of(repo)
    assert root.is_dir() and root.parents[2] == repo
    assert advanced == [plan_run.Where(root=root, url=f"{durable.SQLITE_PREFIX}{root / store.DB_NAME}", repo=str(repo), cwd=repo)]


def test_cli_run_names_the_repo_by_its_remote_without_userinfo(repo, capsys, advanced):
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "https://u:tok@example.com/o/r.git"], check=True)
    _cli(capsys, "run", "p6")
    assert [w.repo for w in advanced] == ["https://example.com/o/r.git"]


def test_cli_run_uses_the_given_progress_db(repo, capsys, advanced, monkeypatch, tmp_path):
    url = f"{durable.SQLITE_PREFIX}{tmp_path / 'other.sqlite'}"
    monkeypatch.setenv("NDF_PROGRESS_DB", url)
    _cli(capsys, "run", "p6")
    assert [(w.url, w.root) for w in advanced] == [(url, command.store_root_of(repo))]


@pytest.mark.parametrize(
    ("url", "detail"),
    [
        ("sqlite://", "ステートマシンの DB の SQLite の URL にファイルのパスが無い: sqlite://"),
        (
            "sqlite:///x.db?timeout=3",
            "ステートマシンの DB の SQLite の URL にクエリは書けない（ファイルのパスだけを書く）: sqlite:///x.db?timeout=3",
        ),
    ],
)
@pytest.mark.parametrize("argv", [("run", "p6"), ("status", "p6"), ("stop", "p6", "--reason", "r")])
def test_cli_refuses_an_unsupported_db_url_before_preparing_the_store(repo, capsys, advanced, monkeypatch, argv, url, detail):
    monkeypatch.setenv("NDF_PROGRESS_DB", url)
    code, out = _cli(capsys, *argv)
    assert code == causes.exit_code("invalid") and out["cause"] == {"kind": "invalid", "detail": detail}
    # フォルダは求めた時点で作る。保存先の用意（形の番号を書く）はしない
    assert not (places.resolve("ndf-state", repo) / "format.json").exists() and advanced == []


# --- 現状固定（I-012: `_cmd_row` の振り分けを一つの表にする前） -----------------------------------------------


def _ok_row(out: dict) -> tuple[str, dict]:
    assert out["status"] == "ok" and out["items"] == []
    return out["summary"], out["metrics"]


def test_cli_row_start_resumed_end_by_sprint(repo, capsys, tmp_path):
    _cli(capsys, "start", _plan_file(tmp_path / "plan.json", _doc(_decl("a", [[1], [2]]))))
    sid = _sprint_of_lane(repo, "a", "s1")
    code, out = _cli(capsys, "row", "start", "p6", "a", "r2", "--sprint", sid)
    assert code == causes.exit_code("refused")
    assert out["cause"] == {"kind": "refused", "detail": "行 a/r2 はレーンの次に始める行でない（次の行: r1）"}
    code, out = _cli(capsys, "row", "start", "p6", "a", "r1", "--sprint", sid)
    assert code == 0 and _ok_row(out) == ("レーン a の行 r1 を実行中にした", {"row": "r1", "sprint_id": sid})
    assert "warnings" not in out
    _, out = _cli(capsys, "answered", sid, "--answer", "はい")
    assert out["metrics"] == {"seq": 4}
    code, out = _cli(capsys, "row", "resumed", sid)
    assert code == 0 and _ok_row(out) == (f"スプリント {sid} の回答の後の next を記録した", {"seq": 5})
    code, out = _cli(capsys, "row", "end", sid, "--outcome", "completed")
    next_row = {"lane": "a", "row": "r2", "input": {"kind": "sprint", "issues": [2]}, "waiting_after": []}
    assert code == 0 and _ok_row(out) == (f"スプリント {sid} の行を完了にした", {"next_row": next_row})
    # #4558 の条件 5: 最後の行を終えると ok と次の行 null を返す（「次の行が無い」を「行が無い」と取り違えない）
    last = _sprint_of_lane(repo, "a", "s2")
    _cli(capsys, "row", "start", "p6", "a", "r2", "--sprint", last)
    code, out = _cli(capsys, "row", "end", last, "--outcome", "completed")
    assert code == 0 and _ok_row(out) == (f"スプリント {last} の行を完了にした", {"next_row": None})
    # #4558 の条件 6: 終わった行へ同じ ID で再度 end しても、何も書かずに ok を返す（冪等）
    before = _event_counts(repo, "p6")
    code, out = _cli(capsys, "row", "end", last, "--outcome", "completed")
    assert code == 0 and _ok_row(out) == (f"スプリント {last} の行を完了にした", {"next_row": None})
    assert _event_counts(repo, "p6") == before


@pytest.mark.parametrize("which", ["unknown", "row_name", "outside"])
def test_cli_row_end_and_resumed_refuse_an_id_without_a_lane_row(repo, capsys, tmp_path, which):
    # #4558 の条件 1〜4: どのレーンの行にも無い ID（ステートマシンの無い ID・行の名前・レーンの子でないスプリント）は、
    # 何も書かずに refused（終了コード 1）で断り、渡した ID とスプリントのステートマシンの ID を渡す案内を返す
    _cli(capsys, "start", _plan_file(tmp_path / "plan.json", _doc(_decl("a", [[1]]))))
    sid = {"unknown": lambda: "nothing", "row_name": lambda: "r1", "outside": lambda: _outside_sprint(repo)}[which]()
    before = _event_counts(repo, "p6")
    for argv in (("end", sid, "--outcome", "completed"), ("resumed", sid)):
        code, out = _cli(capsys, "row", *argv)
        assert out["status"] == "stopped" and code == causes.exit_code("refused") == 1
        assert out["cause"]["kind"] == "refused" and sid in out["cause"]["detail"]
        assert "スプリントのステートマシンの ID" in out["cause"]["detail"]
    assert _event_counts(repo, "p6") == before


@pytest.mark.parametrize(
    "argv",
    [
        ("add", "nothing", "a", "--issues", "1", "--reason", "x"),
        ("move", "nothing", "a", "r1", "--index", "0", "--reason", "x"),
        ("cancel", "nothing", "a", "r1", "--reason", "x"),
        ("carry", "nothing", "a", "r1", "--issues", "1", "--reason", "x"),
        ("start", "nothing", "a", "r1", "--sprint", "s"),
    ],
)
def test_cli_row_by_plan_refuses_an_unknown_plan(repo, capsys, argv):
    code, out = _cli(capsys, "row", *argv)
    assert code == causes.exit_code("refused") and out["cause"]["kind"] == "refused"
    assert out["cause"]["detail"].startswith("計画のステートマシン ") and out["cause"]["detail"].endswith(":nothing は無い")


def test_lane_question_copies_the_source_but_not_the_reading_into_the_request(opened):
    pid = _two(opened)
    wrapper = launch.wrapper_name(REPO, "p6", "b")
    with store.transaction(opened) as conn:
        key, _ = plan.ask_request(conn, pid, wrapper, {**QUESTION, "source": "gate:design", "reading": "ok"})
    view, _ = _view(opened, pid)
    assert view.requests[key].body["source"] == "gate:design" and "reading" not in view.requests[key].body


def test_cli_status_leaves_out_finished_lanes_and_counts_them(repo, capsys, tmp_path):
    # 終わったレーンは items に載せず、数だけ metrics.finished_lanes に残す
    _cli(capsys, "start", _plan_file(tmp_path / "plan.json", _doc(_decl("a", [[1]]), _decl("b", [[2]], touches=("docs/",)))))
    _cli(capsys, "row", "start", "p6", "a", "r1", "--sprint", (sid := _sprint_of_lane(repo, "a", "s1")))
    _cli(capsys, "row", "end", sid, "--outcome", "completed")
    out = _cli(capsys, "status", "p6")[1]
    assert [i["lane"] for i in out["items"]] == ["b"] and out["metrics"]["finished_lanes"] == 1
