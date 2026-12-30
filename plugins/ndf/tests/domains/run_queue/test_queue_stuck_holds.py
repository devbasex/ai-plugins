"""人の要望で待たせた Issue を、停止理由によらず止まり（`stuck`）から外し、待たせる 1 行（`waiting_on`）だけで出す。
待ちが外れたら、キューへ戻すか、止まった記録から止まりへ戻す（#6803）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import holds, issue_rows, plan, shape, status
from ndf.domains.run import halt, record

from .test_queue_holds import HOLD, WISH, Holding, _send
from .test_queue_plan import MAIN, _quick_rest, answer  # noqa: F401 周の休みを短くする

USER_STOP = (halt.USER_STOP, "pr", halt.REASON)  # 人かオーガナイザーが ndf run --stop で止めた
AI_STOP = ("stopped", "impl", "AI が進められないと返した: 前提の実装が無い")
STOPS = pytest.mark.parametrize("stop", [USER_STOP, AI_STOP], ids=["人が止めた", "AI が進められないと返した"])
TARGET = ("o/x", 3)
NOT_YET = {holds.CLOSED: False, holds.STARTED: False}


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _stuck(tmp_path: Path, stop: tuple[str, str, str]) -> tuple[Holding, dict[str, Any]]:
    """#5 を流し、`stop` で止まりに入った周まで流す。止まりの判断は何も決めず、次の判断は #5 を待たせ、後の判断は何も決めない。"""
    world = Holding([answer(queue=[5]), answer(), answer(hold=HOLD), *(answer() for _ in range(8))], concurrency=2)
    world.targets[TARGET] = dict(NOT_YET)
    plan.turn(tmp_path, world, [MAIN])
    world.states[5] = stop
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert [s["issue"] for s in entry["stuck"]] == [5]
    return world, entry


def _held(tmp_path: Path, stop: tuple[str, str, str]) -> tuple[Holding, dict[str, Any]]:
    """止まった #5 を、人の要望で o/x#3 が始まるまで待たせた周まで流す。"""
    world, _ = _stuck(tmp_path, stop)
    _send(tmp_path, WISH)
    return world, plan.turn(tmp_path, world)["repos"][MAIN]


def _rows_of(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, number: int) -> list[str]:
    """`ndf supervisor --status` の項目のうち、Issue `number` の行の result。偽のリポジトリは止める記録の保存先を持たない。"""
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    return [i["result"] for i in status.state_result("queue", tmp_path, None)["items"] if i.get("name") == f"#{number}"]


@STOPS
def test_止まった_Issue_を人の要望で待たせると_止まりから外れ_状態に待たせる_1_行だけ出る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: tuple[str, str, str]
) -> None:
    world, entry = _held(tmp_path, stop)
    assert (entry["stuck"], holds.holding(entry)) == ([], {5})
    assert _rows_of(tmp_path, monkeypatch, 5) == [issue_rows.WAITING_ON]
    world.lines += 1200  # 次の周も判断が回るが、止まった記録から止まりへ置き直さず、流し直さない
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (entry["stuck"], entry["queue"]) == ([], [])
    assert _rows_of(tmp_path, monkeypatch, 5) == [issue_rows.WAITING_ON]
    assert world.calls.count(("launch", 5)) == 1


@STOPS
def test_待たせている_Issue_が後から止まっても_止まりの行は残らない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: tuple[str, str, str]
) -> None:
    world = Holding([answer(queue=[5]), answer(hold=HOLD), *(answer() for _ in range(8))], concurrency=2)
    world.targets[TARGET] = dict(NOT_YET)
    plan.turn(tmp_path, world, [MAIN])
    _send(tmp_path, WISH)  # 流している間に待たせる
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (entry["running"], holds.holding(entry)) == ([5], {5})
    world.states[5] = stop
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (entry["running"], entry["stuck"], holds.holding(entry)) == ([], [], {5})
    assert _rows_of(tmp_path, monkeypatch, 5) == [issue_rows.WAITING_ON]


@STOPS
def test_待つ相手が始まったら_止まりにも待ちにも残さず流し直す(tmp_path: Path, stop: tuple[str, str, str]) -> None:
    world, _ = _held(tmp_path, stop)
    world.targets[TARGET] = {holds.CLOSED: False, holds.STARTED: True}
    world.states[5] = ("running", None, None)  # 本物の ndf run は止まった工程の続きから流す
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert world.calls.count(("launch", 5)) == 2
    assert (entry[shape.HOLDS], entry["stuck"], entry["running"]) == ([], [], [5])


def test_人が流すよう頼み直すと_待ちを外してキューから流し直す(tmp_path: Path) -> None:
    world, _ = _held(tmp_path, AI_STOP)
    _send(tmp_path, "#5 を流す")
    world.states[5] = ("running", None, None)
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert world.calls.count(("launch", 5)) == 2
    assert (entry[shape.HOLDS], entry["stuck"]) == ([], [])


def test_待ちが外れてもキューに入らなければ_止まった記録から止まりへ戻る(tmp_path: Path) -> None:
    world, _ = _held(tmp_path, AI_STOP)
    world.targets[TARGET] = {holds.CLOSED: False, holds.STARTED: True}
    world.waiting[5] = {"updated_at": "t1", "body": "本文\n\n## 着手の条件\n\n- after: #9\n"}  # 同じ周に本文の条件待ちにも入った
    world.lines += 1200  # 待ちが外れるだけでは出来事にならないので、変更の量で判断を回して周を終える
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (entry[shape.HOLDS], entry["queue"], entry["stuck"], shape.waiting_issues(entry)) == ([], [], [], {5})
    world.waiting.pop(5)  # 人がラベルを外した
    world.lines += 1200
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert [(s["issue"], s["state"], s["step"], s["reason"]) for s in entry["stuck"]] == [(5, *AI_STOP)]


@STOPS
def test_待たせていない止まりは止まりのまま出る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: tuple[str, str, str]) -> None:
    world, _ = _stuck(tmp_path, stop)
    world.lines += 1200
    world.answers = [answer() for _ in range(8)]  # 待たせる頼みは届かない
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert [(s["issue"], s["state"], s["reason"]) for s in entry["stuck"]] == [(5, stop[0], stop[2])]
    assert _rows_of(tmp_path, monkeypatch, 5) == ["stuck"]
