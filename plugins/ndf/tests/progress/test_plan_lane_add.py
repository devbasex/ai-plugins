"""レーンの追加と作業の行の移動（#4550 の受け入れ条件 3）: `lane add` のスプリント実行計画・`set` の作業の名前・`lane add --replace`。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf.contracts import causes
from ndf.progress import lane, plan, store
from ndf.progress.lane import launch
from ndf.progress.lane.types import LaneRow
from ndf.progress.plan import cli as plan_cli
from plan_decls import REPO, doc, sprint_decl, sprint_doc, work
from plan_decls import decl as _decl
from result_json import last_result


def _doc(*lanes):
    return doc(*lanes, rules=["develop へ出す"])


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


def _write(path: Path, body: dict) -> str:
    path.write_text(json.dumps(body), encoding="utf-8")
    return str(path)


def _cli(capsys, *argv: str) -> tuple[int, dict]:
    code = plan_cli.main(list(argv))
    return code, last_result(capsys.readouterr().out)


SA = sprint_doc("sa", work("w1", [1], ("src/a/",)), work("w2", [2], ("src/b/",)), work("w3", [3], ("src/c/",)))


def _sprint_file(tmp_path: Path, body: dict) -> plan.PlanFile:
    return plan.read_plan_file(Path(_write(tmp_path / f"{body['name']}.json", body)))


def _moved(name="w3", issues=(3,), touches=("src/c/",)) -> dict:
    """作業から作った行の移し先の、作業 1 つのスプリント実行計画 sb。"""
    return sprint_doc("sb", work(name, issues, touches))


def _with_sa(opened, *others, after=()):
    with store.transaction(opened) as conn:
        return plan.create_plan(conn, REPO, _doc(sprint_decl("la", "sa", after=after), *others), True, {"sa": SA})


def _open_request(opened, pid):
    with store.transaction(opened) as conn:
        return plan.open_request(conn, pid, {"lane": "la", "want": "レーンを足す"}, "課題が増えた", "workflow")


def test_a_lane_of_another_sprint_plan_is_added_without_the_files_of_the_lanes_already_there(opened, tmp_path):
    pid = _with_sa(opened)
    sb = sprint_doc("sb", work("v1", [5], ("docs/",)), goal="文書を直す")
    with store.transaction(opened) as conn:
        plan.add_lane(conn, pid, sprint_decl("lb", "sb", after=("la/w2",)), sprint_plan=_sprint_file(tmp_path, sb))
    view, rows = _view(opened, pid)
    spec = view.lanes["lb"]
    assert (spec.sprint_plan, spec.goal, spec.touches, spec.after) == ("sb", "文書を直す", ("docs/",), ("la/r2",))
    assert [(r.key, r.work, r.input) for r in rows["lb"]] == [("r1", "v1", {"kind": "sprint", "issues": [5]})]


_SB = sprint_doc("sb", work("v1", [5], ("docs/",)))


@pytest.mark.parametrize(
    ("decl", "body", "found"),
    [
        (sprint_decl("lb", "sa"), sprint_doc("sa", work("v1", [5], ("docs/",))), "2 つのレーン"),
        (sprint_decl("lb", "sb"), None, "渡されていない"),
        (_decl("lb", [[5]], touches=("docs/",)), _SB, "どのレーンも指さない"),
        (sprint_decl("lb", "sb", after=("la/nothing",)), _SB, "la/nothing"),
    ],
    ids=["same-as-a-lane-there", "not-given", "not-pointed", "no-such-work"],
)
def test_a_lane_that_disagrees_with_its_sprint_plan_is_not_added_and_the_request_stays_open(opened, refused, tmp_path, decl, body, found):
    pid = _with_sa(opened)
    req = _open_request(opened, pid)
    given = None if body is None else _sprint_file(tmp_path, body)
    assert found in refused(opened, lambda conn: plan.add_lane(conn, pid, decl, req, given))
    view, _ = _view(opened, pid)
    assert list(view.lanes) == ["la"] and view.requests[req].closed is None


def test_set_after_names_a_work_and_is_saved_by_its_row_key(opened, refused):
    pid = _with_sa(opened, _decl("x", [[9]], touches=("docs/",)))
    with store.transaction(opened) as conn:
        plan.change_lane(conn, pid, "x", {"after": ["la/w2"]}, "w2 の後に回す")
    assert _view(opened, pid)[0].lanes["x"].after == ("la/r2",)
    assert "la/nothing" in refused(opened, lambda conn: plan.change_lane(conn, pid, "x", {"after": ["la/nothing"]}, "回す"))
    assert _view(opened, pid)[0].lanes["x"].after == ("la/r2",)


def test_a_row_added_to_a_sprint_plan_lane_moves_to_another_lane(opened):
    # 作業を持たない行（row add で足した行）は、作業から作った行のレーンにあっても今どおり移せる（I37 の外）
    pid = _with_sa(opened, _decl("x", [[9]], touches=("docs/",)))
    with store.transaction(opened) as conn:
        key = lane.add_row(conn, pid, "la", {"kind": "sprint", "issues": [4]}, lane.RowChange("conductor", "足す"))
        moved = plan.move_row(conn, pid, ("la", key), "x", "x で流す")
    _, rows = _view(opened, pid)
    assert rows["la"][-1].state == "cancelled" and [(r.key, r.input["issues"]) for r in rows["x"]] == [("r1", [9]), (moved, [4])]


def _replace(conn, tmp_path, pid, src, body=None, decl=None, request=None, given=True):
    """`lane add --replace` で、元の行 `src` をスプリント実行計画 sb（既定は `_moved()`）を指すレーン lb へ移す。"""
    file = _sprint_file(tmp_path, _moved() if body is None else body) if given else None
    return plan.add_lane(conn, pid, sprint_decl("lb", "sb") if decl is None else decl, request, file, src)


def _replaced(opened, tmp_path, pid, src, body=None):
    with store.transaction(opened) as conn:
        return _replace(conn, tmp_path, pid, src, body)


def _wakeable(opened, pid):
    """起動できる行のうち、実装のフェーズへ入れる行。スプリントの行は after を見ずに始まり、after は実装の前で待つ（#4050 の決定 2）。"""
    view, rows = _view(opened, pid)
    return [(n, k) for n, k in lane.wakeable_lanes(view, rows) if not lane.implementation_wait(view, rows, n, k)]


def test_replace_moves_the_last_row_and_repoints_the_afters_that_wait_for_it(opened, tmp_path):
    # 元の行を指す after は移動先の行へ付け替わり、元のレーン全体を指す after には移動先の行が加わる
    others = (_decl("x", [[9]], touches=("docs/",), after=("la/w3",)), _decl("z", [[8]], touches=("lib/",), after=("la",)))
    pid = _with_sa(opened, *others)
    _run_sprint(opened, pid, "la", "r1", "s-la1")
    _run_sprint(opened, pid, "la", "r2", "s-la2")
    _replaced(opened, tmp_path, pid, ("la", "r3"))
    view, rows = _view(opened, pid)
    assert [r.state for r in rows["la"]] == ["completed", "completed", "cancelled"]
    assert [(r.key, r.work, r.input["issues"]) for r in rows["lb"]] == [("r1", "w3", [3])]
    assert (view.lanes["lb"].after, view.lanes["x"].after, view.lanes["z"].after) == ((), ("lb/r1",), ("la", "lb/r1"))
    assert _wakeable(opened, pid) == [("lb", "r1")]
    _run_sprint(opened, pid, "lb", "r1", "s-lb1")
    assert _wakeable(opened, pid) == [("x", "r1"), ("z", "r1")]


def test_replace_hands_what_the_row_waited_for_to_the_added_lane(opened, tmp_path):
    # 元のレーンで前にある終わっていない行と、元のレーンの満たされていない after を、足すレーンが待つ
    pid = _with_sa(opened, _decl("lroot", [[8]], touches=("lib/",)), after=("lroot",))
    _replaced(opened, tmp_path, pid, ("la", "r3"))
    view, _ = _view(opened, pid)
    assert view.lanes["lb"].after == ("la/r1", "la/r2", "lroot") and view.lanes["la"].after == ("lroot",)
    assert _wakeable(opened, pid) == [("lroot", "r1")]
    _run_sprint(opened, pid, "lroot", "r1", "s-root")
    _run_sprint(opened, pid, "la", "r1", "s-la1")
    assert _wakeable(opened, pid) == [("la", "r2")]
    _run_sprint(opened, pid, "la", "r2", "s-la2")
    assert _wakeable(opened, pid) == [("lb", "r1")]


def test_replace_makes_the_rows_behind_wait_for_the_moved_work(opened, tmp_path):
    # 元の行の後ろに未着手の行があれば、元のレーンが移動先の行を待つ
    pid = _with_sa(opened)
    _replaced(opened, tmp_path, pid, ("la", "r1"), _moved("w1", (1,), ("src/a/",)))
    view, rows = _view(opened, pid)
    assert view.lanes["la"].after == ("lb/r1",) and view.lanes["lb"].after == ()
    assert [r.state for r in rows["la"]] == ["cancelled", "pending", "pending"]
    assert _wakeable(opened, pid) == [("lb", "r1")]
    _run_sprint(opened, pid, "lb", "r1", "s-lb1")
    assert _wakeable(opened, pid) == [("la", "r2")]


def test_after_naming_the_moved_work_by_its_original_lane_is_refused_and_points_to_the_new_lane(opened, refused, tmp_path):
    # 中止した元の行は after を満たしたとみなされるので、元のレーンの作業の名前では指せず、移した先を案内する
    pid = _with_sa(opened, _decl("x", [[9]], touches=("docs/",)))
    _replaced(opened, tmp_path, pid, ("la", "r3"))
    found = refused(opened, lambda conn: plan.change_lane(conn, pid, "x", {"after": ["la/w3"]}, "w3 の後に回す"))
    assert "la/w3" in found and "lb/w3" in found
    later = sprint_decl("lc", "sc", after=("la/w3",))
    sc = _sprint_file(tmp_path, sprint_doc("sc", work("v1", [5], ("docs/",))))
    assert "lb/w3" in refused(opened, lambda conn: plan.add_lane(conn, pid, later, sprint_plan=sc))
    with store.transaction(opened) as conn:
        plan.change_lane(conn, pid, "x", {"after": ["lb/w3"]}, "w3 の後に回す")
    assert _view(opened, pid)[0].lanes["x"].after == ("lb/r1",)


_OTHER_REPO = {**sprint_decl("lb", "sb"), "repo": "https://example.invalid/o/other"}
_TWO_WORKS = sprint_doc("sb", work("w3", [3], ("src/c/",)), work("w4", [4], ("src/d/",)))


@pytest.mark.parametrize(
    ("src", "body", "decl", "given", "prep", "found"),
    [
        (("la", "r1"), _moved("w1", (1,), ("src/a/",)), None, True, ("la", "r1"), "実行中か終わった行"),
        (("la", "r9"), None, None, True, None, "r9"),
        (("la", "r3"), _moved(issues=(4,)), None, True, None, "課題"),
        (("la", "r3"), _TWO_WORKS, None, True, None, "ちょうど 1 つ"),
        (("la", "r3"), None, _OTHER_REPO, True, None, "リポジトリ"),
        (("la", "r3"), None, _decl("lb", [[3]], touches=("src/c/",)), False, None, "スプリント実行計画を指すレーン"),
        (("la", "r3"), _moved(touches=("lib/x",)), None, True, ("y", "r1"), "I13"),
        (("la", "r2"), _moved("w2", (2,), ("src/b/",)), None, True, None, "I21"),
    ],
    ids=["running", "no-row", "other-issues", "two-works", "other-repo", "not-a-sprint-plan-lane", "I13", "I21"],
)
def test_replace_that_breaks_a_rule_writes_nothing(opened, refused, tmp_path, src, body, decl, given, prep, found):
    # 断ったときは、元の行も、元の行を指す別のレーンの after も、元のレーンの after も、リクエストもそのまま残る
    pid = _with_sa(opened, _decl("x", [[9]], touches=("docs/",), after=("la/w3",)), _decl("y", [[7]], touches=("lib/",)))
    if prep is not None:
        _run_sprint(opened, pid, *prep, "s-prep", outcome=None)
    req = _open_request(opened, pid)
    before = _view(opened, pid)
    assert found in refused(opened, lambda conn: _replace(conn, tmp_path, pid, src, body, decl, req, given))
    assert _view(opened, pid) == before


def test_cli_lane_add_takes_a_sprint_plan_file_and_the_row_to_replace(no_git, capsys, tmp_path):
    _cli(capsys, "start", _write(tmp_path / "p6.json", _doc(sprint_decl("la", "sa"))), _write(tmp_path / "sa.json", SA))
    lane_file = _write(tmp_path / "lb.json", sprint_decl("lb", "sb"))
    sb = _write(tmp_path / "sb.json", _moved())
    # --replace の値は <レーン>/<行> の形で、3 つ目のファイルはスプリント実行計画だけを受ける
    assert plan_cli.main(["lane", "add", "p6", lane_file, sb, "--replace", "la"]) == causes.exit_code("invalid")
    capsys.readouterr()
    code, out = _cli(capsys, "lane", "add", "p6", lane_file, str(tmp_path / "p6.json"), "--replace", "la/r3")
    assert out["cause"]["kind"] == "invalid" and "スプリント実行計画" in out["summary"]
    code, out = _cli(capsys, "lane", "add", "p6", lane_file, sb, "--replace", "la/r3")
    assert code == 0, out
    _, out = _cli(capsys, "status", "p6")
    items = {i["lane"]: i for i in out["items"]}
    assert [r["state"] for r in items["la"]["rows"]] == ["pending", "pending", "cancelled"]
    assert [(r["row"], r["work"]) for r in items["lb"]["rows"]] == [("r1", "w3")] and items["lb"]["after"] == ["la/r1", "la/r2"]


def _added_row(capsys, tmp_path, *args: str) -> LaneRow:
    """計画 p6 のレーン la へ `row add` で行を足し、足した行を状態の表示から読む（#5055）。"""
    _cli(capsys, "start", _write(tmp_path / "p6.json", _doc(sprint_decl("la", "sa"))), _write(tmp_path / "sa.json", SA))
    code, out = _cli(capsys, "row", "add", "p6", "la", "--issues", "9", *args, "--reason", "続きを足す")
    assert code == 0 and out["status"] == "ok", out
    _, status = _cli(capsys, "status", "p6")
    row = status["items"][0]["rows"][-1]
    return LaneRow(key=row["row"], input=row["input"], state=row["state"])


def _new_argv(row: LaneRow) -> list[str]:
    new, *_ = launch.start_commands("p6", "la", "lane-id", row)
    return new["argv"]


@pytest.mark.parametrize(("args", "recorded"), [(("--args", "a", "b"), ["a", "b"]), ((), [])])
def test_row_add_records_plain_args_as_before(no_git, capsys, tmp_path, args, recorded):
    row = _added_row(capsys, tmp_path, *args)
    assert row.input["args"] == recorded
    # 行の引数に --mode が無ければ、起動の指示に既定のモードが足される
    argv = _new_argv(row)
    assert argv[argv.index("--mode") + 1] == launch.DEFAULT_MODE and argv.count("--mode") == 1
    assert argv[len(argv) - len(recorded) :] == recorded


def test_row_add_records_hyphen_values_given_one_by_one_in_order_and_the_start_passes_them_on(no_git, capsys, tmp_path):
    given = ["--disable", "要求と受け入れ条件=r1で済んだ", "--carry", "sprint:abc:p9-le2e-r1"]
    row = _added_row(capsys, tmp_path, *(f"--args={v}" for v in given))
    assert row.input["args"] == given
    # 行を始めるコマンドの並びで、ndf progress new の後ろに同じ順で並ぶ
    argv = _new_argv(row)
    assert argv[1:3] == ["progress", "new"] and argv[-len(given) :] == given
