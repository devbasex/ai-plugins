"""`ndf supervisor` の同じ失敗の繰り返し（`repeated`）から戻す道・種類のキーの揺れ・束ねない理由・後から加わった Issue の知らせ（#6292）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import failures, issue_rows, notices, observe, plan, referee, scope, settle, shape
from ndf.domains.release.ndf_settings import QUEUE_DEFAULTS
from ndf.domains.run import record, stops, upgrade

from .test_queue_plan import MAIN, Fake, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _repeated(issues: list[int], version: Any) -> dict[str, Any]:
    return {"kind": "check: 落ちた", "step": "check", "reason": "落ちた", "issues": issues, "version": version}


def test_NDF_のバージョンが変わると_流すのをやめた_Issue_を人の操作無しにキューの先頭へ戻す() -> None:
    kept = {**_repeated([5], upgrade.OWN_VERSION), "kind": "review: 別", "reason": "別"}
    stuck = [{"issue": n, "state": "stopped", "step": "check", "reason": "落ちた"} for n in (1, 2)]
    entry = {**shape.new_entry(), "queue": [4], "stuck": stuck, "repeated": [_repeated([1, 2], "0.0.1"), kept]}
    observe.observe_repo(Fake([]), MAIN, entry, None)
    assert (entry["repeated"], entry["queue"], entry["stuck"]) == ([kept], [1, 2, 4], [])


def test_NDF_のバージョンが変わって戻すとき_閉じた_Issue_はキューに入らない() -> None:
    world = Fake([])
    world.closed.add(1)  # 流すのをやめた #1 は GitHub で閉じ、#2 は開いている
    entry = {**shape.new_entry(), "queue": [4], "repeated": [_repeated([1, 2], "0.0.1")]}
    observe.observe_repo(world, MAIN, entry, None)
    assert (entry["repeated"], entry["queue"]) == ([], [2, 4])


def test_判断が流すのをやめた_Issue_をキューへ入れても流さず_理由を残す() -> None:
    entry = {**shape.new_entry(), scope.AUTHORS: scope.ALL, "repeated": [_repeated([3], upgrade.OWN_VERSION)]}
    errors = settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=[3, 4])}, [])
    assert entry["queue"] == [4]
    assert [e for e in errors if e.startswith("#3 ")] != []


def test_AI_が何も変えなかった止まりは_回数を超えても種類に束ねず_ほかの_Issue_を止めない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3])] + [answer(queue=[1, 2, 3])] * 2, concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("stopped", "pr", stops.NO_CHANGE)
    world.states[2] = ("stopped", "pr", stops.NO_CHANGE)  # 回数は 2
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (entry["failures"], entry["repeated"]) == ({}, [])


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (
            "工程 build が 20 分進んでいない（上限 20 分。最後に変わった時刻 2026-12-16T01:00:00+00:00）",
            "工程 build が 21 分進んでいない（上限 20 分。最後に変わった時刻 2026-12-16T02:30:00+00:00）",
        ),
        (
            "GitError: worktree add に失敗した: /work/repo/.worktrees/run/6088",
            "GitError: worktree add に失敗した: /work/repo/.worktrees/run/6089",
        ),
    ],
    ids=["日本語の経過時間", "Issue ごとのパス"],
)
def test_経過時間と_Issue_ごとのパスだけが違う理由は同じ失敗と数える(tmp_path: Path, first: str, second: str) -> None:
    world = Fake([answer(queue=[1, 2, 3])] + [answer(queue=[1, 2, 3])] * 2, concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("stopped", "build", first)
    world.states[2] = ("stopped", "build", second)  # 回数は 2
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert [r["issues"] for r in entry["repeated"]] == [[1, 2]]


def test_流すのをやめた種類に後から加わった_Issue_も判断へ渡し_人へ知らせ直す() -> None:
    entry = {**shape.new_entry(), "repeated": [_repeated([1, 2], upgrade.OWN_VERSION)]}
    before = {key for key, *_rest in notices._repo_notices(MAIN, entry)}
    assert failures.count_failure(Fake([]), MAIN, entry, 3, "check", "落ちた") != []
    after = notices._repo_notices(MAIN, entry)
    assert [(key in before, text) for key, *_m, text in after] == [(False, "同じ失敗（check: 落ちた）で #1 #2 #3 を流すのをやめた")]
    assert failures.count_failure(Fake([]), MAIN, entry, 3, "check", "落ちた") == []  # 同じ Issue の 2 回目は出来事にしない


def _wish(text: str) -> list[dict[str, Any]]:
    return [{"kind": "request", "repo": MAIN, "text": text}]


def test_人が流し直すと頼むと_流すのをやめた種類を外し_止めていた_Issue_をキューへ戻す() -> None:
    entry = {**shape.new_entry(), scope.AUTHORS: scope.ALL, "queue": [4], "repeated": [_repeated([2, 3], upgrade.OWN_VERSION)]}
    errors = settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=[3, 4])}, _wish("#3 を流し直す"))
    assert (entry["repeated"], entry["queue"], errors) == ([], [3, 4, 2], [])


def test_流し直した後に同じ失敗がまた続けば_今と同じ回数でやめる() -> None:
    entry = {**shape.new_entry(), scope.AUTHORS: scope.ALL, "repeated": [_repeated([2, 3], upgrade.OWN_VERSION)]}
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=[2, 3])}, _wish("#2 を流し直す"))
    events = [failures.count_failure(Fake([]), MAIN, entry, n, "check", "落ちた") for n in (2, 3)]  # 回数は 2
    assert (events[0], [r["issues"] for r in entry["repeated"]]) == ([], [[2, 3]])


def test_人の頼みが無ければ_判断がキューへ入れても_バージョンが変わるまで流さない() -> None:
    entry = {**shape.new_entry(), scope.AUTHORS: scope.ALL, "repeated": [_repeated([3], upgrade.OWN_VERSION)]}
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=[3, 4])}, _wish("#4 を先に"))
    assert (entry["queue"], shape.repeated_issues(entry)) == ([4], {3})


def test_流し直すとき_閉じた_Issue_はキューへ戻さず_repeated_からも消す() -> None:
    facts = [{"issue": 1, "title": "題 1", "closed": True, "blocked_by": []}]
    entry = {**shape.new_entry(), scope.AUTHORS: scope.ALL, "facts": facts, "repeated": [_repeated([1, 2, 3], upgrade.OWN_VERSION)]}
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=[2])}, _wish("#2 を流し直す"))
    assert (entry["repeated"], entry["queue"]) == ([], [2, 3])


def _failed(issue: int, at: str) -> dict[str, Any]:
    return {"issue": issue, "at": at}


def test_閉じた_Issue_の失敗があっても_開いている_Issue_の1回目の失敗は_repeated_にならない() -> None:
    world = Fake([])
    world.closed.add(1)  # 前に同じ失敗で止まった #1 は、後で PR がマージされて閉じた
    entry = {**shape.new_entry(), "failures": {"build: 落ちた": [_failed(1, record.now())]}}
    assert failures.count_failure(world, MAIN, entry, 3, "build", "落ちた") == []
    assert (entry["repeated"], entry["failures"]) == ([], {"build: 落ちた": [_failed(3, entry["failures"]["build: 落ちた"][0]["at"])]})


def test_決めた時間より前の失敗と_時刻を持たない前の形の失敗は_続いた失敗に数えない() -> None:
    entry = {**shape.new_entry(), "failures": {"build: 落ちた": [_failed(1, "2000-01-01T00:00:00+00:00"), 2]}}
    assert failures.count_failure(Fake([]), MAIN, entry, 3, "build", "落ちた") == []
    assert entry["repeated"] == []


def test_repeated_の名前と束ねた番号に_閉じた_Issue_が入らない() -> None:
    world = Fake([])
    world.closed.add(1)
    rows = [_failed(n, record.now()) for n in (1, 2)]
    entry = {**shape.new_entry(), "failures": {"build: 落ちた": rows}}
    assert failures.count_failure(world, MAIN, entry, 3, "build", "落ちた") != []  # 開いている #2 と #3 で回数の 2 に達する
    assert [r["issues"] for r in entry["repeated"]] == [[2, 3]]
    assert [name for _key, _main, _kind, name, _text in notices._repo_notices(MAIN, entry)] == ["#2"]


def test_流すのをやめた種類の_Issue_が閉じたら_その種類から外し_残らなければ種類ごと外す() -> None:
    facts = [{"issue": n, "title": f"題 {n}", "closed": True, "blocked_by": []} for n in (1, 4)]
    kept = {**_repeated([1, 2], upgrade.OWN_VERSION), "kind": "review: 別"}
    entry = {**shape.new_entry(), "facts": facts, "repeated": [_repeated([4], upgrade.OWN_VERSION), kept]}
    observe.drop_closed(entry)
    assert [(r["kind"], r["issues"]) for r in entry["repeated"]] == [("review: 別", [2])]


def test_済んだ実行の前の失敗は_続いた失敗に数えない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2])] + [answer(queue=[1, 2])] * 3, concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("stopped", "build", "落ちた")  # #1 の 1 回目の失敗
    plan.turn(tmp_path, world)
    world.states[1] = ("done", "close", None)  # 流し直した #1 は済んだ
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert entry["failures"] == {}


STALL = "固まっている: 工程 check が 77 分進んでいない"


def _stalled_plan() -> dict[str, Any]:
    """固まった #1・#2 を同じ失敗として流すのをやめた計画。"""
    stuck = [{"issue": n, "state": "frozen", "step": "check", "reason": STALL} for n in (1, 2)]
    kind = {"kind": failures.same_failure_key("check", STALL), "step": "check", "reason": STALL, "issues": [1, 2]}
    return {**shape.new_entry(), "stuck": stuck, "repeated": [{**kind, "version": upgrade.OWN_VERSION}]}


def test_直に流した実行が別の理由で止まったら_計画の止まりも新しい理由に替わる() -> None:
    world, entry = Fake([]), _stalled_plan()
    world.states[1] = ("stopped", "merge", "KeyError: 'split'")  # 人が直に流した
    world.states[2] = ("lost", "check", None)  # 流し直していない
    happened = observe.observe_repo(world, MAIN, entry, None)
    assert [e for e in happened if "KeyError: 'split'" in e] != []
    rows = {(kind, n): why for kind, n, why in issue_rows.issue_rows(entry, {})}
    assert rows == {("stuck", 1): "KeyError: 'split'", ("repeated", 2): f"同じ失敗: check: {failures._steady(STALL)}"}
    assert observe.observe_repo(world, MAIN, entry, None) == []  # 次の周では同じ止まりを知らせ直さない


@pytest.mark.parametrize(
    "state",
    [("running", None, None), ("stopped_by_user", "check", "人が止めた"), ("stopped", "check", STALL.replace("77", "80"))],
    ids=["流している途中", "固まった実行を計画が止めた記録", "経過の時間だけが違う同じ理由"],
)
def test_別の理由の失敗で止まった記録でなければ_計画の止まりを替えない(state: Any) -> None:
    world, entry = Fake([]), _stalled_plan()
    world.states.update({1: state, 2: state})
    before = (list(entry["stuck"]), list(entry["repeated"]))
    observe.observe_repo(world, MAIN, entry, None)
    assert (entry["stuck"], entry["repeated"]) == before


def test_起動の失敗の止まりを_前の実行の記録の理由で上書きしない() -> None:
    row = {"issue": 1, "state": shape.LAUNCH, "reason": "起動できない"}
    world, entry = Fake([]), {**shape.new_entry(), "stuck": [row]}
    world.states[1] = ("stopped", "check", "前の実行の理由")
    observe.observe_repo(world, MAIN, entry, None)
    assert entry["stuck"] == [row]


DEFAULT_LIMIT = QUEUE_DEFAULTS["same_failures"]
FELL = ("stopped", "check", "落ちた")


def _default_world(answers: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch, **over: Any) -> Fake:
    """`same_failures` が NDF の決めた回数の偽の外の口。"""
    world = Fake(answers, **over)
    limits = {**world.limits(MAIN), "same_failures": DEFAULT_LIMIT}
    monkeypatch.setattr(world, "limits", lambda _main: limits)
    return world


def _stop_again(tmp_path: Path, world: Fake, times: int) -> dict[str, Any]:
    """流した #1 が同じ工程・同じ理由で `times` 回止まった後の計画の状態。"""
    state = plan.turn(tmp_path, world, [MAIN])
    for _ in range(times):
        assert state["repos"][MAIN]["running"] == [1]
        world.states[1] = FELL
        state = plan.turn(tmp_path, world)
    return state


@pytest.mark.parametrize("last", [answer(queue=[1]), answer()], ids=["判断が流し直すと返す", "判断が捌きを返さない"])
def test_1_つの_Issue_だけが既定の回数止まると_判断の回答によらず_escalated_だけに出て_人へ知らせない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, last: dict[str, Any]
) -> None:
    world = _default_world([answer(queue=[1])] * (1 + referee.TRIES) + [last], monkeypatch)
    state = _stop_again(tmp_path, world, DEFAULT_LIMIT)
    entry = state["repos"][MAIN]
    assert [(kind, n) for kind, n, _why in issue_rows.issue_rows(entry, {})] == [("escalated", 1)]
    assert (entry["repeated"], entry["failures"], entry["queue"], entry["running"]) == ([], {}, [], [])
    assert [e["name"] for e in state["events"] if e["kind"] == "escalated"] == ["#1"]
    assert [kind for kind, _text in world.notices if kind == "failure"] == []


def test_違う_Issue_が既定の回数止まると_repeated_に出て_人へ知らせる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _default_world([answer(queue=[1, 2, 3]), answer()], monkeypatch, concurrency=3)
    plan.turn(tmp_path, world, [MAIN])
    world.states = {n: FELL for n in (1, 2, 3)}
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert [(kind, n) for kind, n, _why in issue_rows.issue_rows(entry, {})] == [("repeated", n) for n in (1, 2, 3)]
    assert [kind for kind, _text in world.notices] == ["failure"]


def test_レフェリーが捌き終えた_Issue_も_ほかの_Issue_と同じ失敗なら_repeated_だけに出す() -> None:
    row = {"issue": 1, "state": "stopped", "step": "check", "reason": "落ちた"}
    tries = {referee.stop_key(row): referee.TRIES}
    entry = {**shape.new_entry(), scope.AUTHORS: scope.ALL, "stuck": [row], shape.REFEREE_TRIES: tries}
    entry["repeated"] = [_repeated([1, 2], upgrade.OWN_VERSION)]
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer()}, [])
    assert [(kind, n) for kind, n, _why in issue_rows.issue_rows(entry, {})] == [("repeated", 1), ("repeated", 2)]
