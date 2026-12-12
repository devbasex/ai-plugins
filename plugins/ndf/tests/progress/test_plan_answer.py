"""リクエストへの回答の記録（`ndf lanes answer`。#4304 の I2・I11 と受け入れ条件 12）。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from ndf.contracts import causes
from ndf.domains.relay import signals
from ndf.domains.release import cli as release_cli
from ndf.domains.release import trail
from ndf.progress import gate, lane, model, plan, store
from ndf.progress.gate import asking
from ndf.progress.gate import entry as gate_entry
from ndf.progress.lane import launch
from ndf.progress.plan import cli as plan_cli
from ndf.progress.plan import run_decide
from plan_decls import REPO, doc
from plan_decls import decl as _decl
from result_json import last_result
from plan_rows import record_start, start_row_sprint

# `no_git` が固定するリポジトリの識別
LANE_REPO = "https://example.invalid/o/work"
HEAD = "a" * 40
SHA = "b" * 64


def _planned_two(st):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, doc(_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",))), True)


def _start_row(conn, repo, pid):
    """レーン a の r1 を実行中にして、スプリントの ID を返す。"""
    return start_row_sprint(conn, pid, "a", "r1", repo)


def _running(st, pid):
    with store.transaction(st) as conn:
        return _start_row(conn, REPO, pid)


def _lane_answers(conn, pid):
    view, _ = lane.read_plan(conn, pid)
    return [e.draft for e in store.read_events(conn, view.lanes["a"].machine_id) if e.draft.kind == "row_answered"]


def _written(conn, pid):
    """（計画の回答の記録の数, レーン a の回答の数）。"""
    return sum(e.draft.kind == "request_answered" for e in store.read_events(conn, pid)), len(_lane_answers(conn, pid))


def _question(conn, pid, **body):
    return plan.open_request(conn, pid, {"lane": "a", "kind": plan.QUESTION_KIND, **body}, "質問", "workflow")


SHOWN = {"repo": "o/r", "presentation": 11, "after": 0}


def _release_ready(conn, pid):
    body = {"kind": run_decide.RELEASE_READY, "pr": 900, "head": HEAD, "material_sha256": SHA, **SHOWN}
    return plan.open_request(conn, pid, body, "まとめたリリースの承認", "workflow")


# --- 記録の関数 ------------------------------------------------------------------------------------------


def test_an_answer_is_recorded_once_with_the_running_row_of_the_lane(opened, refused):
    # I2: 回答の記録は 1 回だけ。同じ回答の打ち直しは何も書かず、違う回答は断る
    pid = _planned_two(opened)
    sid = _running(opened, pid)
    with store.transaction(opened) as conn:
        key = _question(conn, pid)
        first = plan.answer_request(conn, pid, key, plan.RequestAnswer("A 案", "推奨", "human"))
        again = plan.answer_request(conn, pid, key, plan.RequestAnswer("A 案", "打ち直し", "human"))
        view, _ = lane.read_plan(conn, pid)
        (row_answer,) = _lane_answers(conn, pid)
        written = _written(conn, pid)
    assert (first, again, written) == ((True, True), (False, True), (1, 1))
    assert view.requests[key].answer == {"result": "A 案", "reason": "推奨", "by": "human", "row": "r1", "sprint_id": sid}
    assert view.requests[key].closed is None  # 受け取った記録ができるまで閉じない（I1）
    assert row_answer.row_key == "r1" and row_answer.payload == {"answer": {"answer": "A 案", "request": key, "reason": "推奨"}}
    other = plan.RequestAnswer("B 案", "x", "human")
    assert "A 案" in refused(opened, lambda conn: plan.answer_request(conn, pid, key, other))
    with store.transaction(opened) as conn:
        plan.close_request(conn, pid, key, "渡した")
    for gone in (key, "request-9"):
        assert "開いているリクエスト" in refused(opened, lambda conn: plan.answer_request(conn, pid, gone, other))


ANSWER = plan.RequestAnswer("A 案", "推奨", "human")


@pytest.mark.parametrize("named", [False, True], ids=["running_row_of_the_lane", "sprint_of_the_request"])
@pytest.mark.parametrize("state", ["no_running_row", "recorded_a_sprint_it_does_not_own"])
def test_an_answer_without_a_row_to_receive_it_writes_nothing(opened, refused, named, state):
    # #4685 の I2: 行へ記録するリクエストで、載せる作業が決まらなければ、計画にも行にも書かない
    pid = _planned_two(opened)
    sid = "sprint:nothing"
    if state != "no_running_row":
        with store.transaction(opened) as conn:
            record_start(conn, pid, "a", "r1", sid)
    with store.transaction(opened) as conn:
        key = _question(conn, pid, **({"sprint_state": sid} if named else {}))
    assert "復旧してから回答し直す" in refused(opened, lambda conn: plan.answer_request(conn, pid, key, ANSWER))
    with store.transaction(opened) as conn:
        assert _written(conn, pid) == (0, 0)


def test_an_answer_naming_the_sprint_of_another_plan_writes_nothing_to_either(opened, refused):
    pid = _planned_two(opened)
    with store.transaction(opened) as conn:
        other = plan.create_plan(conn, REPO, doc(_decl("a", [[9]]), name="p7"), True)
        sid = start_row_sprint(conn, other, "a", "r1", REPO)
        key = _question(conn, pid, sprint_state=sid)
    refused(opened, lambda conn: plan.answer_request(conn, pid, key, ANSWER))
    with store.transaction(opened) as conn:
        assert (_written(conn, pid), _written(conn, other)) == ((0, 0), (0, 0))


def test_an_answer_for_another_row_than_the_expected_one_writes_nothing(opened, refused):
    pid = _planned_two(opened)
    sid = _running(opened, pid)
    with store.transaction(opened) as conn:
        key = _question(conn, pid)
    detail = refused(opened, lambda conn: plan.answer_request(conn, pid, key, ANSWER, expected=("r2", "sprint:x")))
    assert "計画とレーンには書いていない" in detail
    with store.transaction(opened) as conn:
        assert _written(conn, pid) == (0, 0)
        assert plan.answer_request(conn, pid, key, ANSWER, expected=("r1", sid)) == (True, True)


@pytest.mark.parametrize(("named", "searches"), [(False, 0), (True, 1)])
def test_an_answer_is_written_to_the_selected_row_without_searching_again(opened, monkeypatch, named, searches):
    pid = _planned_two(opened)
    sid = _running(opened, pid)
    with store.transaction(opened) as conn:
        key = _question(conn, pid, **({"sprint_state": sid} if named else {}))
    calls, search = [], lane.sprint_row
    monkeypatch.setattr(lane, "sprint_row", lambda *a, **k: (calls.append(a), search(*a, **k))[1])
    with store.transaction(opened) as conn:
        assert plan.answer_request(conn, pid, key, ANSWER) == (True, True)
    assert len(calls) == searches


def test_the_row_of_the_answer_comes_from_the_sprint_of_the_request_first(opened):
    pid = _planned_two(opened)
    sid = _running(opened, pid)
    with store.transaction(opened) as conn:
        # リクエストのレーン b に実行中の作業は無く、中身の `sprint_state` がレーン a の作業を指す
        key = plan.open_request(conn, pid, {"lane": "b", "sprint_state": sid}, "リリースのリクエスト", "workflow")
        got = plan.answer_request(conn, pid, key, plan.RequestAnswer("released", "出す", "human"))
        written = _written(conn, pid)
    assert got == (True, True) and written == (1, 1)


@pytest.mark.parametrize("source", ["ndf-gate:1", "ndf-ask:irreversible", "ndf-ask:cost", "release_ready"])
@pytest.mark.parametrize(
    ("result", "by"),
    [("approved", "organizer"), ("rejected", "organizer"), ("approved", "conductor"), ("approved", "")],
)
def test_an_approval_is_recorded_only_as_the_answer_of_a_human(opened, refused, source, result, by):
    # I11: 区分つきの質問とリリースの承認は、`--by human` のほかはレーンへ戻す returned しか記録しない
    pid = _planned_two(opened)
    _running(opened, pid)
    with store.transaction(opened) as conn:
        key = _release_ready(conn, pid) if source == "release_ready" else _question(conn, pid, source=source)
    refused(opened, lambda conn: plan.answer_request(conn, pid, key, plan.RequestAnswer(result, "x", by)))
    with store.transaction(opened) as conn:
        assert _written(conn, pid) == (0, 0)


def test_the_organizer_returns_a_question_and_a_release_is_not_returned(opened, refused):
    pid = _planned_two(opened)
    _running(opened, pid)
    with store.transaction(opened) as conn:
        gate_key = _question(conn, pid, source="ndf-gate:1")
        ready = _release_ready(conn, pid)
        got = plan.answer_request(conn, pid, gate_key, plan.RequestAnswer("returned", "図を足す", "organizer"))
    assert got == (True, True)
    for answer in (plan.RequestAnswer("returned", "x", "organizer"), plan.RequestAnswer("returned", "x", "human")):
        assert "request close" in refused(opened, lambda conn: plan.answer_request(conn, pid, ready, answer))
    other = plan.RequestAnswer("later", "x", "human")
    assert "approved" in refused(opened, lambda conn: plan.answer_request(conn, pid, ready, other))
    with store.transaction(opened) as conn:
        # 戻す先のレーンが無いので、レーンの行へは載せない
        assert plan.answer_request(conn, pid, ready, plan.RequestAnswer("approved", "出す", "human")) == (True, False)
        assert _written(conn, pid) == (2, 1)


# --- サブコマンド ----------------------------------------------------------------------------------------


class _Planned:
    """`ndf lanes start` で作った計画の、保存先を開いて読み書きする口。"""

    def __init__(self, root: Path) -> None:
        self.root, self.pid = root, plan.plan_id(LANE_REPO, "p6")

    def run(self, fn):
        with store.open_store(store.default_url(self.root), self.root) as st, store.transaction(st) as conn:
            return fn(conn)

    def sprint(self) -> str:
        return self.run(lambda conn: _start_row(conn, LANE_REPO, self.pid))

    def question(self, **body) -> str:
        return self.run(lambda conn: _question(conn, self.pid, **body))

    def written(self) -> tuple[int, int]:
        return self.run(lambda conn: _written(conn, self.pid))


def _cli(capsys, *argv: str) -> tuple[int, dict]:
    code = plan_cli.main(list(argv))
    return code, last_result(capsys.readouterr().out)


@pytest.fixture
def planned(no_git, capsys, tmp_path, monkeypatch):
    """レーンの環境の外で作った、レーン a の計画。"""
    for name in ("NDF_RELAY_PLAN", "NDF_ORGANIZER_DIR"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(doc(_decl("a", [[1]]))), encoding="utf-8")
    assert _cli(capsys, "start", str(path))[0] == 0
    return _Planned(tmp_path / "store")


class _Commands(list):
    """`ndf lanes answer` が打つ自分のサブコマンドの記録。`ndf answer` は同じプロセスで流し、`ndf release-steps` は打たない。"""

    # `answering.answer` の呼び出し（ステートマシンの ID, 回答）と、それを断らせる例外
    given: list
    fail: Exception | None = None
    release = {"tool": "release", "status": "ok", "summary": "届いた"}


@pytest.fixture
def commands(monkeypatch, capsys):
    calls = _Commands()
    calls.given = []

    def answer(st, machine_id, a, observe, post, outward):
        if calls.fail is not None:
            raise calls.fail
        calls.given.append((machine_id, a))
        return {"tool": "answer", "status": "ok", "summary": "ok", "items": [], "metrics": {}}

    def probe(argv, run):
        words = argv[1:]
        calls.append(words)
        if words[0] != "answer":
            return calls.release
        gate.main(words[1:])
        return last_result(capsys.readouterr().out)

    monkeypatch.setattr(gate_entry, "answer", answer)
    monkeypatch.setattr(launch, "_probe", probe)
    return calls


def _answer(capsys, key: str, result: str = "approved", by: str = "human", *more: str):
    return _cli(capsys, "answer", "p6", key, "--result", result, "--reason", "r", "--by", by, *more)


@pytest.mark.parametrize("name", ["NDF_RELAY_PLAN", "NDF_ORGANIZER_DIR"])
@pytest.mark.parametrize("by", ["human", "organizer"])
def test_cli_answer_is_refused_from_a_lane(planned, commands, capsys, monkeypatch, name, by):
    planned.sprint()
    key = planned.question(source="ndf-gate:1")
    monkeypatch.setenv(name, "x")
    code, out = _answer(capsys, key, "returned" if by == "organizer" else "approved", by, "--gate", "g1")
    assert code == causes.exit_code("refused") and "レーンからは回答できない" in out["cause"]["detail"]
    assert planned.written() == (0, 0) and commands == []


def test_cli_answer_does_not_default_who_answered(planned, commands, capsys):
    key = planned.question()
    assert plan_cli.main(["answer", "p6", key, "--result", "A", "--reason", "r"]) == causes.exit_code("invalid")
    assert planned.written() == (0, 0) and commands == []


def test_cli_answer_of_a_gate_question_gives_the_gate_answer_first(planned, commands, capsys):
    sid = planned.sprint()
    key = planned.question(source="ndf-gate:1")
    code, out = _answer(capsys, key, "approved", "human", "--gate", "g1", "--head", HEAD, "--drop", "4304", "--presentation", "p1")
    assert code == 0 and out["metrics"] == {"request": key, "result": "approved"}
    ((machine_id, a),) = commands.given
    assert (machine_id, a.gate_id, a.value, a.by, a.key, a.drop) == (sid, "g1", "approved", "human", f"lanes:{key}", (4304,))
    assert (a.seen.head, a.seen.presentation, a.seen.material) == (HEAD, "p1", None)
    assert planned.written() == (1, 1)
    # 同じ回答の打ち直しは、承認ゲートの回答も事象も増やさずに成功で返す
    code, out = _answer(capsys, key, "approved", "human", "--gate", "g1")
    assert code == 0 and "記録してある" in out["summary"] and len(commands) == 1 and planned.written() == (1, 1)
    code, out = _answer(capsys, key, "rejected", "human", "--gate", "g1")
    assert code == causes.exit_code("refused") and len(commands) == 1


def test_cli_answer_refuses_a_gate_question_without_the_values_of_its_routes(planned, commands, capsys):
    # 提示した承認の対象と資料がある質問では、routes が固定した値を省けない。今の値では埋めない
    sid = planned.sprint()
    key = planned.question(source="ndf-gate:1")
    shown = asking.Question("g1", sid, "design", "gate", "design", ("approved",))
    held = asking.presented_path(planned.root, shown)
    held.parent.mkdir(parents=True)
    held.write_text(json.dumps({"head": HEAD, "body_sha256": "b", "title_sha256": "t", "presentation": "p1"}), encoding="utf-8")
    asking.material_path(planned.root, replace(shown, target=asking.Target(HEAD))).write_text("資料", encoding="utf-8")
    code, out = _answer(capsys, key)
    assert code == causes.exit_code("invalid") and "--gate" in out["cause"]["detail"] and commands == []
    code, out = _answer(capsys, key, "approved", "human", "--gate", "g1")
    assert code == causes.exit_code("invalid")
    for name in ("--head", "--material-sha256", "--body-sha256", "--title-sha256", "--presentation"):
        assert name in out["cause"]["detail"]
    assert commands.given == [] and planned.written() == (0, 0)


def test_cli_answer_returned_by_the_organizer_gives_no_gate_answer(planned, commands, capsys):
    planned.sprint()
    key = planned.question(source="ndf-gate:1")
    code, _ = _answer(capsys, key, "approved", "organizer", "--gate", "g1", "--head", HEAD)
    assert code == causes.exit_code("refused") and planned.written() == (0, 0)
    code, _ = _answer(capsys, key, "returned", "organizer")
    assert code == 0 and planned.written() == (1, 1) and commands == []


def test_cli_answer_is_not_recorded_when_the_gate_answer_is_refused(planned, commands, capsys):
    planned.sprint()
    key = planned.question(source="ndf-gate:1")
    commands.fail = model.Refused("回答した後に対象が変わった")
    code, out = _answer(capsys, key, "approved", "human", "--gate", "g1", "--head", HEAD)
    assert code == causes.exit_code("refused") and "対象が変わった" in out["cause"]["detail"]
    assert planned.written() == (0, 0)


def test_cli_answer_of_a_lane_question_without_a_running_row_is_refused(planned, commands, capsys):
    key = planned.question()
    code, out = _answer(capsys, key, "A 案")
    assert code == causes.exit_code("refused") and commands == []
    assert planned.written() == (0, 0)


def test_cli_answer_of_a_gate_question_is_not_recorded_when_the_row_changes_while_answering(planned, commands, capsys, monkeypatch):
    # #4685 の決定 2: スプリントへ書いた承認は残し、別の行へは回答を記録しない
    sid = planned.run(lambda conn: _start_row(conn, LANE_REPO, planned.pid))
    key = planned.question(source="ndf-gate:1")
    probe = launch._probe

    def answer_then_advance(argv, run):
        got = probe(argv, run)
        planned.run(lambda conn: lane.end_row(conn, sid, "completed", "workflow"))
        planned.run(lambda conn: start_row_sprint(conn, planned.pid, "a", "r2", LANE_REPO))
        return got

    monkeypatch.setattr(launch, "_probe", answer_then_advance)
    planned.run(lambda conn: lane.add_row(conn, planned.pid, "a", {"kind": "sprint", "issues": [2]}, lane.RowChange("conductor", "r")))
    code, out = _answer(capsys, key, "approved", "human", "--gate", "g1")
    assert code == causes.exit_code("refused") and "承認はスプリントに記録済み" in out["cause"]["detail"]
    assert len(commands.given) == 1 and planned.written() == (0, 0)


def test_cli_answer_of_a_release_writes_the_trail_by_release_steps_answer(planned, commands, capsys):
    # 受け入れ条件 12: 証跡は `ndf release-steps answer --by user` が書くので、同じ形になる
    key = planned.run(lambda conn: _release_ready(conn, planned.pid))
    code, out = _answer(capsys, key)
    assert code == 0 and "warnings" not in out and planned.written() == (1, 0) and commands.given == []
    (argv,) = commands
    assert argv == [
        "release-steps", "answer", "--repo", "o/r", "--pr", "900", "--answer", "approved", "--by", "user",
        "--presented", HEAD, "--material-sha256", SHA, "--presentation", "11", "--after", "none",
    ]  # fmt: skip
    parsed = release_cli._parser().parse_args(argv[1:])
    assert (parsed.pr, parsed.answer, parsed.by, parsed.presented) == (900, "approved", trail.USER_BY, HEAD)


def test_cli_answer_of_a_release_is_not_recorded_when_the_trail_is_refused(planned, commands, capsys):
    key = planned.run(lambda conn: _release_ready(conn, planned.pid))
    commands.release = {"status": "stopped", "summary": "x", "cause": {"kind": "refused", "detail": "PR の head が動いた"}}
    code, out = _answer(capsys, key)
    assert code == causes.exit_code("refused") and "head が動いた" in out["cause"]["detail"]
    assert planned.written() == (0, 0)


def test_cli_answer_of_a_question_written_by_the_hook_gives_the_gate_answer(planned, commands, capsys, tmp_path):
    # hook の入力の `metadata.source` が、質問のファイルと `ndf lanes question` を通って回答の記録まで届く
    sid = planned.sprint()
    payload = {"tool_use_id": "t1", "tool_input": {"questions": [{"question": "q"}], "metadata": {"source": "ndf-gate:1"}}}
    question = tmp_path / signals.QUESTION_FILE
    assert signals.write_question(question, "s1", payload, 0.1)
    wrapper = launch.wrapper_name(LANE_REPO, "p6", "a")
    code, out = _cli(capsys, "question", "p6", "--wrapper", wrapper, "--question", str(question))
    assert code == 0
    code, _ = _answer(capsys, out["metrics"]["request"], "approved", "human", "--gate", "g1", "--head", HEAD)
    assert code == 0 and planned.written() == (1, 1)
    ((machine_id, a),) = commands.given
    assert (machine_id, a.gate_id, a.seen.head) == (sid, "g1", HEAD)


@pytest.mark.parametrize("more", [("--gate", "g1"), ("--head", HEAD)])
def test_cli_answer_does_not_drop_gate_values_of_a_question_without_a_source(planned, commands, capsys, more):
    planned.sprint()
    key = planned.question()
    code, out = _answer(capsys, key, "approved", "human", *more)
    assert code == causes.exit_code("refused") and "確かめられず" in out["cause"]["detail"]
    assert planned.written() == (0, 0) and commands == []


def test_cli_answer_of_a_release_writes_no_trail_while_the_same_request_is_being_answered(planned, commands, capsys, monkeypatch):
    # I2: 証跡を書いている間の違う回答は、証跡も記録も書かずに断る。打ち直しは記録済みの回答を読んで断る
    key = planned.run(lambda conn: _release_ready(conn, planned.pid))
    probe, during = launch._probe, []

    def answer_while_writing(argv, run):
        if not during:
            during.append(None)  # 排他が無いときに、内側の呼び出しがさらに入れ子にならないようにする
            during[0] = _answer(capsys, key, "rejected")
        return probe(argv, run)

    monkeypatch.setattr(launch, "_probe", answer_while_writing)
    assert _answer(capsys, key)[0] == 0
    assert during[0][0] == causes.exit_code("refused")
    assert _answer(capsys, key, "rejected")[0] == causes.exit_code("refused")
    assert len(commands) == 1 and planned.written() == (1, 0)
