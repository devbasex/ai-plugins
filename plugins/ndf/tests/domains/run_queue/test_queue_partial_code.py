"""`ndf supervisor` の partial の後（#6557・#6608）: 残りにコードの作業がある partial は確かめ待ちに置かず、続きがあることを出来事にして
判断が今の優先順位で流す。キューに別の Issue があっても、続きは低い Issue の後ろで止まらない。
残りが確かめだけの partial を確かめ待ちに置くのは `test_queue_plan` が確かめる。外の口は `test_queue_plan` の偽物を使う。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import events, plan, shape, status, wait
from ndf.domains.queue import cli as queue_cli
from ndf.domains.run import record, stops

from .test_queue_plan import MAIN, Fake, answer

# 1 が partial で終わり、残りにコードの作業がある受け入れ条件が 2 件
PARTIAL = ("partial", "merge", "選ぶ口が未実装")


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture(autouse=True)
def _quick_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    real = plan.limits.value
    monkeypatch.setattr(plan.limits, "value", lambda name, key: 0.05 if name == plan.LIMIT else real(name, key))


def _end_partial(world: Fake) -> None:
    world.states[1] = PARTIAL
    world.code_left = lambda main, numbers: {n: 2 for n in numbers if n == 1}
    world.calls.clear()


def _status(folder: Path, monkeypatch: pytest.MonkeyPatch, state: dict[str, Any]) -> list[dict[str, Any]]:
    state = {**state, "repos": {str(folder): state["repos"][MAIN]}}  # 状態の保存先を読めるリポジトリに置く
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status, "running_facts", lambda _main, _entry: {"reason": {}, "merge_phase": {}})  # 流している 2 の記録は読まない
    monkeypatch.setattr(status, "emergency_stops", lambda _main, _entry: {})
    got = status.state_result("queue", folder, None)
    assert queue_cli.result.emit(got) == 0  # 結果のスキーマに通る
    return got["items"]


def test_残りにコードの作業がある_partial_は確かめ待ちに置かず_直後の判断が流す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1]), answer(queue=[1])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    _end_partial(world)
    state = plan.turn(tmp_path, world)  # 1 が partial で終わり、キューが空いたので判断する
    entry = state["repos"][MAIN]
    assert entry["verifying"] == []
    assert [c[0] for c in world.calls] == ["judge", "launch"]  # 直後の判断が残りの続きを流す
    assert state["judgments"][-1]["errors"] == []


def test_キューに別の_Issue_があっても_続きは判断を経て_優先順位の低い_Issue_より先に流れる(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2]), answer(queue=[1, 2])], concurrency=1)  # 2 は 1 より優先順位が低い
    plan.turn(tmp_path, world, [MAIN])
    _end_partial(world)
    state = plan.turn(tmp_path, world)  # 1 が partial で終わる。キューには 2 が残る
    judged = [c for c in world.calls if c[0] == "judge"]
    assert len(judged) == 1 and "出来事: #1 の続きがある（残り 2 件）" in judged[0][1]
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 1)]  # 低い 2 の後ろに回らない
    assert state["repos"][MAIN]["queue"] == [2]


def test_続きを流すまで_wait_と_status_は終わったでなく残りの件数を添えて続きがあると出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Fake([answer(queue=[1, 2]), answer(queue=[2])], concurrency=1)  # 判断が続きを後に回した
    plan.turn(tmp_path, world, [MAIN])
    after = events.last_number(plan.last_cycle(tmp_path).data)
    _end_partial(world)
    state = plan.turn(tmp_path, world)
    found = [e for e in events.events_of(state) if e["seq"] > after]
    got = wait.wait_result("queue", wait.Seen(state, found, after, events.last_number(state), wait.EVENT))
    assert [(i["result"], i["reason"]) for i in got["items"] if i["name"] == "#1"] == [(shape.CONTINUES, "続きがある（残り 2 件）")]
    assert "続きがある" in got["summary"] and "終わった" not in got["summary"]
    rows = [(i["result"], i["reason"]) for i in _status(tmp_path, monkeypatch, state) if i["name"] == "#1"]
    assert rows == [(shape.CONTINUES, "続きがある（残り 2 件）")]


def test_続きが何も変えずに止まれば止まりとして判断へ渡し_続きの出来事にせず流し続けない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2]), answer(queue=[1, 2]), answer(queue=[2])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    _end_partial(world)
    plan.turn(tmp_path, world)  # 続きを流す
    world.states[1] = ("stopped", "implement", stops.NO_CHANGE)
    world.calls.clear()
    state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    judged = [c for c in world.calls if c[0] == "judge"]
    assert len(judged) == 1 and not any("続きがある" in r for r in judged[0][1])
    assert [s["issue"] for s in entry["stuck"]] == [1]
    assert entry[shape.CONTINUES] == []
    assert ("launch", 1) not in world.calls  # 判断が流すと決めない限り、続きを流し直さない
