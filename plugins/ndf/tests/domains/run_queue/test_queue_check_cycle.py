"""`ndf supervisor` の確かめのサイクル（AI を使わない）と判断のサイクル（AI を使う）を分ける（#6185）。

確かめのサイクルは `queue.rest` の間隔ごとに `ndf run` の状態を読み、終わった run の後に次を起動する。AI の判断は前の判断から
`queue.judge-interval` の秒が経つまで呼ばず、その間の出来事は次の判断へまとめて渡す。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import plan, trigger
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, _turn_with_wish, answer

HOUR = 3600


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture(autouse=True)
def _quick_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    real = plan.limits.value
    monkeypatch.setattr(plan.limits, "value", lambda name, key: 0.05 if name == plan.LIMIT else real(name, key))


def _judge_interval(monkeypatch: pytest.MonkeyPatch, gaps: Any) -> None:
    """判断の最短の間隔を、確かめのサイクルごとに `gaps` の順の値にする。"""
    real = plan.limits.seconds
    monkeypatch.setattr(plan.limits, "seconds", lambda name: next(gaps) if name == plan.JUDGE_INTERVAL else real(name))


def _cycles(world: Fake, monkeypatch: pytest.MonkeyPatch, change_at: int, state: Any) -> list[int]:
    """確かめのサイクルの回数を数え、`change_at` 回目の読みで Issue 1 の `ndf run` の状態を `state` にする。"""
    seen: list[int] = []
    real = world.run_states

    def counted(main: str, numbers: Any) -> dict[int, Any]:
        seen.append(len(seen) + 1)
        if len(seen) == change_at:
            world.states[1] = state
        return real(main, numbers)

    monkeypatch.setattr(world, "run_states", counted)
    return seen


@pytest.mark.parametrize("ended", [("done", None, None), ("stopped", "check", "検査が落ちた")])
def test_run_が終わる_止まると_判断の間隔を待たずに_その確かめのサイクルで次を起動する(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ended: Any
) -> None:
    world = Fake([answer(queue=[1, 2])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])  # 初めての判断で 1 を流す
    _judge_interval(monkeypatch, iter(lambda: HOUR, None))  # 判断はこの間 1 回も来ない
    world.calls.clear()
    seen = _cycles(world, monkeypatch, 3, ended)  # 2 回は流れたまま休み、3 回目の確かめで 1 が終わる・止まる
    state = plan.turn(tmp_path, world)
    assert len(seen) == 3  # 終わりを読んだ確かめのサイクルで起動し、次の間隔を待たない
    assert ("launch", 2) in world.calls
    assert [c for c in world.calls if c[0] == "judge"] == []  # 判断は間隔を待つ
    assert state["repos"][MAIN]["running"] == [2]


def test_確かめのサイクルを何回回しても_判断の間隔の内は判断せず_間隔が経つと貯めた出来事で_1_回だけ判断する(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Fake([answer(queue=[1]), answer()], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])  # 初めての判断で 1 を流す（キューは空）
    # 1 が止まった後、5 回の確かめのサイクルは間隔の内で、6 回目に間隔が経つ
    _judge_interval(monkeypatch, iter([HOUR] * 5 + [0] * 100))
    world.calls.clear()
    seen = _cycles(world, monkeypatch, 1, ("stopped", "check", "検査が落ちた"))
    state = plan.turn(tmp_path, world)
    judged = [c for c in world.calls if c[0] == "judge"]
    assert len(seen) == 6
    assert judged == [("judge", ("出来事: #1 が止まった（stopped: 検査が落ちた）",))]  # 6 回読んでも出来事は 1 回
    assert state["repos"][MAIN]["unjudged"] == []  # 判断へ渡した出来事は残さない


def test_人の要望は判断の間隔を待たずに判断する(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Fake([answer(), answer()], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    _judge_interval(monkeypatch, iter(lambda: HOUR, None))
    world.calls.clear()
    _turn_with_wish(tmp_path, world, "3 を先に")
    assert [c for c in world.calls if c[0] == "judge"] == [("judge", ("出来事: 人の要望: 3 を先に",))]


def test_判断の時期は前の判断からの秒で決まり_初めての判断は待たない() -> None:
    at = datetime(2026, 12, 15, tzinfo=timezone.utc)
    last = {"commit": "c0", "at": at.isoformat()}
    assert trigger.judge_due(None, at, 300)
    assert not trigger.judge_due(last, at + timedelta(seconds=299), 300)
    assert trigger.judge_due(last, at + timedelta(seconds=300), 300)
