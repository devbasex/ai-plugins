"""工程が決まった時間進まない `ndf run`（止まり）の扱い: 止めてから判断へ渡し、同じ止まりを繰り返し数えない（#5880）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ndf.domains.queue import events, observe, plan, shape

from .test_queue_plan import LIMITS, MAIN, Fake, _close, _entry, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む


def test_工程が決まった時間進まない_ndf_run_は止めてから止まりとして判断へ渡し_空いたスロットに次を流す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3]), answer(queue=[2, 3])], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states[1] = (shape.STALLED, "build", "工程 build が 130 分進んでいない")
    state = plan.turn(tmp_path, world)
    assert world.calls[:2] == [("stop", (1,)), ("judge", ("出来事: #1 が止まった（no_progress: 工程 build が 130 分進んでいない）",))]
    assert world.calls[2:] == [("launch", 3)]  # 止めた 1 の代わりに空いたスロットへキューの先頭を流す
    entry = state["repos"][MAIN]
    assert (entry["running"], entry["queue"]) == ([2, 3], [])


def test_止まりを確かめられない_ndf_run_はスロットを空けず_次の周で止まりを確かめてから判断へ渡す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3]), answer(queue=[2, 3])], concurrency=2)
    state = plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states[1] = (shape.STALLED, "build", "工程 build が 130 分進んでいない")
    world.unstoppable = {1}  # 止める求めは書いたが、プロセスはまだ動いている
    entry = state["repos"][MAIN]
    assert observe.observe_repo(world, MAIN, entry, None) == []  # 止まりとして判断へ渡さない
    assert world.calls == [("stop", (1,))]
    assert (entry["running"], entry["queue"], entry["stuck"]) == ([1, 2], [3], [])  # 1 のスロットを空けず、3 は待つ
    assert shape.slots_used(state) == 2
    world.unstoppable = set()  # 次の周で止まりを確かめた
    state = plan.turn(tmp_path, world)
    assert world.calls[1:] == [
        ("stop", (1,)),
        ("judge", ("出来事: #1 が止まった（no_progress: 工程 build が 130 分進んでいない）",)),
        ("launch", 3),
    ]
    assert state["repos"][MAIN]["running"] == [2, 3]


def test_起動し直した後に工程を記録せず固まった_ndf_run_は止めて判断を待たずに流し直し_続けば固まった時刻を理由に止まりとする() -> None:
    world, entry = Fake([]), _entry(running=[1023], queue=[1129])
    world.frozen = {1023}
    why = "固まっている: 工程 merge が 77 分進んでいない（上限 20 分。最後に工程を記録した時刻 2026-12-17T19:32:00+00:00）"
    for _ in range(LIMITS["same_failures"]):  # 流し直すたびに、また固まる
        world.states[1023] = (shape.STALLED, "merge", why)
        assert observe.observe_repo(world, MAIN, entry, None) == []  # 判断を待たない
        assert (entry["running"], entry["again"], entry["stuck"]) == ([1023], [1023], [])
        entry["again"], entry[shape.PATROL] = [], []  # 続きを起動した
    world.states[1023] = (shape.STALLED, "merge", why)
    assert observe.observe_repo(world, MAIN, entry, None) == [f"#1023 が止まった（frozen: {why}）"]
    assert entry["running"] == [] and entry["stuck"] == [{"issue": 1023, "state": "frozen", "step": "merge", "reason": why}]
    assert [c for c in world.calls if c[0] == "stop"] == [("stop", (1023,))] * 3


def _observe_stall(world: Fake, state: dict[str, Any], number: int) -> list[str]:
    """`number` を流し直した周 1 つ分の読み取り。判断へ渡す出来事を返し、事象は `state` に残る。"""
    entry = state["repos"][MAIN]
    entry["running"] = [number]
    happened = observe.observe_repo(world, MAIN, entry, None)
    events.note_ended(state, MAIN, [number])
    return happened


def _stuck_events(state: dict[str, Any]) -> list[str]:
    return [e["reason"] for e in state["events"] if e["kind"] == events.STUCK]


def test_同じ_Issue_同じ工程の進まない止まりは_10_周続いても事象は_1_件で_判断の出来事も_1_回() -> None:
    world, state = Fake([]), {**shape.initial(), "repos": {MAIN: shape.new_entry()}}
    happened = []
    for minutes in range(130, 140):  # 流し直しても記録が変わらず、経過の分だけが増える
        world.states[1] = (shape.STALLED, "merge", f"工程 merge が {minutes} 分進んでいない")
        happened.append(_observe_stall(world, state, 1))
    assert len(_stuck_events(state)) == 1
    assert [h for h in happened if h] == [["#1 が止まった（no_progress: 工程 merge が 130 分進んでいない）"]]


def test_工程か種類が変わった止まりと_動き出した後の止まりは新しい事象として出る() -> None:
    world, state = Fake([]), {**shape.initial(), "repos": {MAIN: shape.new_entry()}}
    changes = [
        (shape.STALLED, "merge", "工程 merge が 130 分進んでいない"),
        (shape.STALLED, "check", "工程 check が 130 分進んでいない"),  # 別の工程
        ("stopped", "check", "検査が落ちた"),  # 別の種類
        ("running", None, None),  # 動き出した
        (shape.STALLED, "check", "工程 check が 130 分進んでいない"),
    ]
    for got in changes:
        world.states[1] = got
        _observe_stall(world, state, 1)
    assert _stuck_events(state) == [r for s, _step, r in changes if s != "running"]


def test_判断が流し直した_Issue_が同じ工程でまた進まなければ判断を起動せず_空いたスロットに次を流す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2]), answer(queue=[1, 2])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = (shape.STALLED, "merge", "工程 merge が 130 分進んでいない")
    plan.turn(tmp_path, world)  # 止めて判断へ渡し、判断が 1 を流し直す
    world.calls.clear()
    world.states[1] = (shape.STALLED, "merge", "工程 merge が 131 分進んでいない")
    state = plan.turn(tmp_path, world)
    assert world.calls == [("stop", (1,)), ("launch", 2)]
    assert state["repos"][MAIN]["stuck"][0]["issue"] == 1  # 扱いは次の判断が決める
