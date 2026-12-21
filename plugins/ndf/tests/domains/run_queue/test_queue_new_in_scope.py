"""手の空いたリポジトリで、流してよい範囲に新しい Issue が入ったら、人の要望が無くても判断の最短の間隔の後に判断する（#6508）。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import authors, observe, plan, shape
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, answer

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


def _scope_by_cycle(world: Fake, monkeypatch: pytest.MonkeyPatch, inside_at: Callable[[int], list[int]]) -> list[int]:
    """範囲の中の Issue を、範囲を読む確かめのサイクルの回数ごとに `inside_at(回数)` にする。読んだ回数を返す。"""
    seen: list[int] = []

    def read(main: str, scope: Any) -> authors.Inside:
        seen.append(len(seen) + 1)
        return authors.Inside("all", inside_at(len(seen)), {})

    monkeypatch.setattr(world, "in_scope", read)
    return seen


def _judged(world: Fake) -> list[tuple[Any, ...]]:
    return [c for c in world.calls if c[0] == "judge"]


def test_キューも実行も空のリポジトリに範囲の_Issue_が_1_件増えると_要望が無くても最短の間隔の後に判断する(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Fake([answer(), answer()])
    plan.turn(tmp_path, world, [MAIN])  # 初めての判断。キューも実行も空のまま
    _judge_interval(monkeypatch, iter([HOUR] * 3 + [0] * 100))  # 3 回の確かめのサイクルは間隔の内
    world.calls.clear()
    reads = _scope_by_cycle(world, monkeypatch, lambda n: [6504])  # 1 回目の確かめで起票を読む
    state = plan.turn(tmp_path, world)
    assert len(reads) >= 4  # 間隔の内は判断せず、間隔が経った確かめのサイクルで判断した
    assert _judged(world) == [("judge", ("出来事: 流してよい範囲に新しい Issue: #6504",))]
    entry = state["repos"][MAIN]
    assert entry["unjudged"] == [] and observe.new_in_scope(entry) == []  # 判断へ渡した Issue は、もう出来事にしない


def test_最短の間隔の中で続けて_3_件起票しても_判断は_1_回にまとまる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Fake([answer(), answer()])
    plan.turn(tmp_path, world, [MAIN])
    _judge_interval(monkeypatch, iter([HOUR] * 5 + [0] * 100))
    world.calls.clear()
    filed = [6504, 6505, 6506]
    _scope_by_cycle(world, monkeypatch, lambda n: filed[:n])  # 確かめのサイクルごとに 1 件ずつ起票される
    plan.turn(tmp_path, world)
    judged = _judged(world)
    assert len(judged) == 1
    assert sorted(judged[0][1]) == [f"出来事: 流してよい範囲に新しい Issue: #{n}" for n in filed]


def _judged_entry(**over: Any) -> dict[str, Any]:
    """前の判断のときに範囲の中の Issue が #1 だけだった、キューも実行も空のリポジトリ。"""
    return {**shape.new_entry(), "last": {"commit": "c0", "at": "2026-12-19T00:00:00+00:00", "in_scope": [1]}, **over}


def _observed(inside: list[int], outside: list[int], **over: Any) -> list[str]:
    world = Fake([])
    world.in_scope = lambda main, scope: authors.Inside("all", inside, {"scope": outside})  # type: ignore[method-assign]
    return observe.observe_repo(world, MAIN, _judged_entry(**over), None)


def test_範囲の外の_Issue_が増えても判断へ渡す出来事にしない() -> None:
    assert _observed([1], [7, 8, 9]) == []
    assert _observed([1, 2], [7, 8, 9]) == ["流してよい範囲に新しい Issue: #2"]  # 範囲の中なら出来事にする


def test_キューに残りがあれば_範囲に入った_Issue_は出来事にせず_空いてから渡す() -> None:
    assert _observed([1, 2], 0, queue=[1]) == []
