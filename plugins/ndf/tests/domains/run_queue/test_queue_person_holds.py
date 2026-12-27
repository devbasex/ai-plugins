"""人が保留した Issue（`ndf supervisor --hold`）と、待ちを空にする操作（`--clear-queue`）。どちらも判断の AI を通さない（#6986）。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.core import places
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import person_holds, plan, runner, settle, shape, starts, status
from ndf.domains.queue import scope as scope_mod
from ndf.domains.run import flow, halt, record, report

from .test_queue_cli import _last, repo  # noqa: F401 fixture を持ち込む
from .test_queue_plan import MAIN, Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む

AT = "2026-12-22T13:22:00+00:00"
HELD_STOP = (halt.USER_STOP, "check", halt.HOLD_REASON)  # 保留の求めで工程の境目に止まった


def _again(folder: Path, world: Fake) -> dict[str, Any]:
    """変更の量で判断を回して、もう 1 周流した計画。"""
    world.lines += 1200
    return plan.turn(folder, world)["repos"][MAIN]


def _rows(folder: Path, monkeypatch: pytest.MonkeyPatch, number: int) -> list[str]:
    """`--status` の Issue `number` の行の result。偽のリポジトリは `ndf run` の記録の保存先を持たない。"""
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status, "running_facts", lambda _main, _entry: {"reason": {}, "merge_phase": {}})
    return [i["result"] for i in status.state_result("queue", folder, None)["items"] if i.get("name") == f"#{number}"]


def _launched(world: Fake, number: int) -> int:
    return world.calls.count(("launch", number))


def _running_5(folder: Path) -> Fake:
    """#5 を流している計画。後の判断は、毎回 #5 をキューへ入れると回答する。"""
    world = Fake([answer(queue=[5]) for _ in range(9)], concurrency=2)
    plan.turn(folder, world, [MAIN])
    assert _launched(world, 5) == 1
    return world


def _held_5(folder: Path) -> tuple[Fake, dict[str, Any]]:
    """流している #5 を保留し、工程の境目で止まるまで流した計画。"""
    world = _running_5(folder)
    person_holds.add_holds(folder, MAIN, [5], AT)
    _again(folder, world)
    world.states[5] = HELD_STOP
    return world, _again(folder, world)


def test_判断の途中に保留した_Issue_は_同じ周の起動の直前に読んで始めない(tmp_path: Path) -> None:
    class Judging(Fake):
        def judge(self, main: str, *args: Any) -> Any:
            person_holds.add_holds(tmp_path, main, [5], AT)  # コマンドが成功で戻った後に、判断が #5 を流すと回答する
            return super().judge(main, *args)

    world = Judging([answer(queue=[5, 6])], concurrency=2)
    entry = plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]
    assert (_launched(world, 5), _launched(world, 6)) == (0, 1)
    assert (entry["running"], entry["stuck"], entry["queue"]) == ([6], [], [])


@pytest.mark.parametrize(
    ("kind", "place"),
    [
        (starts.START, {"queue": [5]}),
        (shape.AGAIN, {"running": [5], shape.AGAIN: [5]}),
        (starts.APPROVE, {shape.ANSWERS: [{"issue": 5, "approved": True, "reason": None}]}),
    ],
)
def test_保留した_Issue_は_キューからも続きも承認の回答も起動を選ばず_外すと選ぶ(kind: str, place: dict[str, Any]) -> None:
    entry = {**shape.new_entry(), scope_mod.AUTHORS: scope_mod.ALL, "name": "o/r", **place}
    state = {**shape.initial(), "repos": {MAIN: entry}}
    world = Fake([], concurrency=2)
    assert (MAIN, 5, kind) in starts.plan_starts(state, world, False)
    entry[shape.PERSON_HOLDS] = [{"issue": 5, "at": AT, "queued": False}]
    assert starts.plan_starts(state, world, False) == []


def test_流している_Issue_は工程の境目で止める求めを受け_止まっても事象にも止まりにもならず_保留中の_1_行だけで出る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _running_5(tmp_path)
    person_holds.add_holds(tmp_path, MAIN, [5], AT)
    assert _rows(tmp_path, monkeypatch, 5) == [person_holds.ON_HOLD]  # 周が読む前から 1 行
    _again(tmp_path, world)
    assert ("hold_back", (5,)) in world.calls
    assert _rows(tmp_path, monkeypatch, 5) == [person_holds.ON_HOLD]  # まだ動いている間も running と重ならない
    world.states[5] = HELD_STOP
    world.lines += 1200
    state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    assert (entry["running"], entry["stuck"], entry["queue"], entry[shape.ESCALATED]) == ([], [], [], [])
    assert not [e for e in state["events"] if e["name"] == "#5" and e["kind"] in ("stuck", "done")]
    assert _rows(tmp_path, monkeypatch, 5) == [person_holds.ON_HOLD]


def test_止まっていた_Issue_を保留すると_止まりと対処の頼みが消えて_保留中の_1_行だけになる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Fake([answer(queue=[5]), *(answer() for _ in range(8))], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.states[5] = (halt.USER_STOP, "pr", halt.REASON)  # 人が ndf run --stop で止めた
    assert [s["issue"] for s in plan.turn(tmp_path, world)["repos"][MAIN]["stuck"]] == [5]
    person_holds.add_holds(tmp_path, MAIN, [5], AT)
    entry = _again(tmp_path, world)
    assert (entry["stuck"], entry[shape.ESCALATED]) == ([], [])
    assert _rows(tmp_path, monkeypatch, 5) == [person_holds.ON_HOLD]


def test_止める求めは_先にある人の停止を書き換えず_保留を外すと保留の求めだけを消す(tmp_path: Path) -> None:
    halt.request(tmp_path, 7)
    person_holds.ask_stop(tmp_path, [5, 7])
    asked = halt.read(tmp_path, 5)
    assert asked is not None and (asked["reason"], asked["now"]) == (halt.HOLD_REASON, False)  # 緊急停止でなく工程の境目
    person_holds.withdraw_stop(tmp_path, [5, 7])
    assert (halt.requested(tmp_path, 5), halt.requested(tmp_path, 7)) == (False, True)


def test_保留は_後の判断と起動し直しでは外れず_外すと止まった工程の続きを流す(tmp_path: Path) -> None:
    world, _ = _held_5(tmp_path)
    record.stop_dbos()  # 計画を起動し直す
    entry = _again(tmp_path, world)  # 判断は #5 をキューへ入れると回答する
    assert (_launched(world, 5), entry["queue"]) == (1, [])
    assert any("#5 は人が保留している" in e for j in plan.last_cycle(tmp_path).data["judgments"] for e in j.get("errors", []))  # type: ignore[union-attr]
    assert person_holds.remove_holds(tmp_path, MAIN) == [5]
    world.states[5] = ("running", None, None)
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (_launched(world, 5), entry["running"]) == (2, [5])  # 同じ番号の ndf run は記録の止まった工程から続く


@pytest.mark.parametrize("enter", ["着手の条件", "blocked by", "要望"])
def test_着手の条件か_blocked_by_が揃っても_前に送った要望を反映しても_保留は外れない(tmp_path: Path, enter: str) -> None:
    entry = {**shape.new_entry(), scope_mod.AUTHORS: scope_mod.ALL, "name": "o/r"}
    person_holds.copy_holds(entry, {5: AT})
    if enter == "着手の条件":
        entry["queue"] = [5]  # `read_waits` が揃った Issue をキューの先頭へ戻す
    elif enter == "blocked by":
        entry[shape.UNBLOCK] = [5]
        shape.requeue_unblocked(entry)
        assert entry["queue"] == [5]
    else:
        wish = {"kind": "request", "repo": MAIN, "text": "#5 を流す", "at": AT}
        settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=[])}, [wish])
    state = {**shape.initial(), "repos": {MAIN: entry}}
    plan._arrange_queues(state)
    assert (entry["queue"], shape.person_held(entry), starts.plan_starts(state, Fake([]), False)) == ([], {5}, [])


def test_始めていなかった_Issue_は_保留を外すとキューへ戻る(tmp_path: Path) -> None:
    world = Fake([answer(queue=[5, 6]), *(answer() for _ in range(5))], concurrency=0)
    plan.turn(tmp_path, world, [MAIN])
    person_holds.add_holds(tmp_path, MAIN, [5], AT)
    assert _again(tmp_path, world)["queue"] == [6]
    person_holds.remove_holds(tmp_path, MAIN, [5])
    assert sorted(_again(tmp_path, world)["queue"]) == [5, 6]


def test_計画に無い_Issue_の保留を外すと_判断に候補として渡す() -> None:
    entry = shape.new_entry()
    person_holds.copy_holds(entry, {5: AT})
    assert person_holds.copy_holds(entry, {}) == [5]
    assert entry["queue"] == []


def test_最後の工程まで流し終えた_Issue_の保留は残さない(tmp_path: Path) -> None:
    world = _running_5(tmp_path)
    person_holds.add_holds(tmp_path, MAIN, [5], AT)
    world.states[5] = (flow.DONE, None, None)  # 止まる前に最後の工程が済んだ
    world.answers = [answer() for _ in range(5)]
    _again(tmp_path, world)
    assert person_holds.held_since(tmp_path, MAIN) == {}


# --- コマンド -------------------------------------------------------------------------------


@pytest.fixture
def desk(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:  # noqa: F811
    """計画の項目を決めて、コマンドを打てるようにする。返りは計画の保存先。送ったメッセージは `sent` が持つ。"""

    def ready(records: Any = (), **entry: Any) -> Path:
        planned = {**shape.new_entry(), scope_mod.AUTHORS: scope_mod.ALL, "name": "o/r", **entry}
        monkeypatch.setattr(queue_cli, "_planned_entry", lambda _folder, _main: planned)
        monkeypatch.setattr(report, "issue_records", lambda _folder, _numbers=(): list(records))
        monkeypatch.setattr(report, "busy_elsewhere", lambda d: d["status"] == flow.RUNNING)
        monkeypatch.setattr(plan, "send_message", lambda *_args, **_kw: None)
        return places.prepare("ndf-queue", repo)

    return ready


def _run(number: int, step: str) -> dict[str, Any]:
    return {"issue": number, "status": flow.RUNNING, "mode": "standard", "step": step}


def test_hold_は判断も計画への配達も待たずに記録し_流しているものだけに止まる求めを書く(
    repo: Path,  # noqa: F811
    desk: Callable[..., Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = desk([_run(5, "check")], running=[5], queue=[6])
    assert queue_cli.main(["--hold", "5", "#6"]) == 0
    assert _last(capsys)["metrics"]["held"] == [5, 6]
    assert list(person_holds.held_since(folder, str(repo))) == [5, 6]
    runs = places.resolve("ndf-run", repo)
    assert (halt.requested(runs, 5), halt.requested(runs, 6)) == (True, False)
    assert queue_cli.main(["--unhold", "5", "9"]) == 0
    got = _last(capsys)["metrics"]
    assert (got["unheld"], got["ignored"]) == ([5], [9])
    assert (list(person_holds.held_since(folder, str(repo))), halt.requested(runs, 5)) == ([6], False)


def test_except_merge_は_マージの工程にいる_Issue_を保留しない(
    repo: Path,  # noqa: F811
    desk: Callable[..., Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = desk([_run(5, "check"), _run(7, "merge"), _run(8, "deploy")], running=[5, 7, 8], queue=[6])
    assert queue_cli.main(["--hold", "all", "--except", "merge"]) == 0
    got = _last(capsys)["metrics"]
    assert (got["held"], got["excepted"]) == ([5, 6], [7, 8])
    assert list(person_holds.held_since(folder, str(repo))) == [5, 6]
    assert not halt.requested(places.resolve("ndf-run", repo), 7)


def test_計画に無いリポジトリの_hold_all_は断り_保留を足さない(
    repo: Path,  # noqa: F811
    desk: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = desk()
    monkeypatch.setattr(queue_cli, "_planned_entry", lambda _folder, _main: None)
    assert queue_cli.main(["--hold", "all"]) != 0
    assert _last(capsys)["cause"]["kind"] == "precondition"
    assert person_holds.held_since(folder, str(repo)) == {}


def test_閉じている_Issue_が混ざる_hold_は断り_1_件も保留しない(
    repo: Path,  # noqa: F811
    desk: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = desk(queue=[6])
    facts = [{"issue": 9, "closed": True}]
    monkeypatch.setattr(queue_cli, "_tracker_at", lambda _main: SimpleNamespace(repo="o/r", issue_facts=lambda _numbers: facts))
    assert queue_cli.main(["--hold", "6", "9"]) != 0
    got = _last(capsys)
    assert got["cause"]["kind"] == "precondition" and "#9 は閉じている" in got["summary"]
    assert person_holds.held_since(folder, str(repo)) == {}


# NOTE: 現状固定（#7376）。文は人が端末で読む知らせで、部分の有無と順を固定する
@pytest.mark.parametrize(
    ("argv", "records", "entry", "summary"),
    [
        (["all"], [], {}, "保留する Issue は無い。この後に計画へ入る Issue は保留しない（すべて止めるなら ndf supervisor --pause）"),
        (["6", "6"], [], {"queue": [6]}, "#6 を保留した。ndf supervisor --unhold で外すまで流さない"),
        (
            ["all", "--except", "merge"],
            [(5, "check"), (7, "merge")],
            {"running": [5, 7], "queue": [6]},
            "#5 #6 を保留した。ndf supervisor --unhold で外すまで流さない。流している #5 は工程の境目で止まり、作業場所・ブランチ・PR・記録は残る"
            "。マージの工程にいる #7 は保留せず、そのまま進める"
            "。この後に計画へ入る Issue は保留しない（すべて止めるなら ndf supervisor --pause）",
        ),
    ],
)
def test_hold_の結果の文は_保留したもの_止まるもの_進めるものの順に並ぶ(
    argv: list[str],
    records: list[tuple[int, str]],
    entry: dict[str, Any],
    summary: str,
    desk: Callable[..., Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    desk([_run(*r) for r in records], **entry)
    assert queue_cli.main(["--hold", *argv]) == 0
    assert _last(capsys)["summary"] == summary


@pytest.mark.parametrize("argv", [["--except", "merge"], ["--out-of-scope"], ["--hold", "all", "5"], ["--hold", "x"]])
def test_意味の無い組の引数は断る(argv: list[str], repo: Path) -> None:  # noqa: F811
    with pytest.raises(SystemExit):
        queue_cli.main(argv)


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    monkeypatch.setattr(runner, "send_or_wait", lambda _folder, message: found.append(message) or "queue-cycle-1")
    return found


def test_clear_queue_は判断を通さずに待ちだけを空にし_外した番号と_次の判断でまた入ることを返す(
    desk: Callable[..., Path], sent: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    desk(running=[5], queue=[6, 7], **{shape.UNBLOCK: [8]})
    assert queue_cli.main(["--clear-queue"]) == 0
    got = _last(capsys)
    assert got["metrics"]["cleared"] == [6, 7, 8]
    assert "--hold" in got["summary"]
    entry = {**shape.new_entry(), "running": [5], "queue": [6, 7], shape.UNBLOCK: [8], shape.NAMED: [6]}
    state = {**shape.initial(), "repos": {sent[0]["repo"]: entry}}
    plan._absorb(state, sent[0])
    assert (entry["running"], entry["queue"], entry[shape.UNBLOCK], entry[shape.NAMED]) == ([5], [], [], [])


def test_out_of_scope_は_名指しで頼まれたものを含めて範囲の外だけを外す(
    repo: Path,  # noqa: F811
    desk: Callable[..., Path],
    sent: list[dict[str, Any]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    allowed = {"kind": "label", "name": "merge-flow"}
    scoped = {shape.NAMED: [7], scope_mod.INSIDE: [6]}
    desk(queue=[6, 7, 8], **{**scoped, scope_mod.SCOPE: None})
    scope_mod.set_scope(str(repo), allowed, {**queue_cli.os.environ})
    assert queue_cli.main(["--clear-queue", "--out-of-scope"]) != 0  # 決めた範囲を計画がまだ読んでいない
    assert (_last(capsys)["status"], sent) == ("stopped", [])
    desk(queue=[6, 7, 8], **{**scoped, scope_mod.SCOPE: allowed})
    assert queue_cli.main(["--clear-queue", "--out-of-scope"]) == 0
    assert _last(capsys)["metrics"]["cleared"] == [7, 8]
