"""`ndf run` が分けた先の Issue は、元の Issue が流れ始めたときの待機中の位置を引き継ぐ（#7623）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import plan, shape, starts
from ndf.domains.run import flow, record

from .test_queue_plan import MAIN, _quick_rest, answer  # noqa: F401 周の休みを短くする
from .test_queue_theme_order import cycled, planned, reflected, told, wish
from .test_queue_themes import Themed, after, issue, split

# 待機中の Issue（元の Issue は #1）と、#1 から分けた先
WAITING = [issue(n, f"単独の {n}") for n in (1, 2, 3, 4)]
CLOSED = [issue(1, "単独の 1", closed="2026-12-26"), *WAITING[1:]]
PARTS = [issue(n, f"残り {n}", split(1)) for n in (11, 12)]


def started(entry: dict[str, Any], number: int, failed: Optional[str] = None) -> dict[str, Any]:
    """キューの Issue `number` の `ndf run` を起動した後の計画のリポジトリ。"""
    starts.settle_start({"repos": {MAIN: entry}}, MAIN, number, starts.START, failed)
    return entry


def divided(queue: list[int], parts: list[int], origin: int = 1, **over: Any) -> dict[str, Any]:
    """`queue` から `origin` が始まって `parts` を分けて閉じ、判断の AI が分けた先を末尾に `parts` の順で入れた後の計画のリポジトリ。"""
    entry = started(planned(WAITING, queue, **over), origin)
    entry["running"] = []
    entry["queue"] = [*entry["queue"], *parts]
    return entry


def ordered(entry: dict[str, Any], *numbers: int) -> None:
    told(entry, {"kind": plan.ORDER, "issues": list(numbers)})


def test_先頭から流れた_Issue_の分けた先は_後ろだった_Issue_より前に入る() -> None:
    entry = divided([1, 2, 3, 4], [11])
    assert cycled(entry, [*CLOSED, *PARTS])["queue"] == [11, 2, 3, 4]
    entry["queue"] = [4, 3, 2, 11]  # 判断の AI が、また末尾へ並べ直した
    assert cycled(entry, [*CLOSED, *PARTS])["queue"][0] == 11


def test_始まったときに前にいた_Issue_は_追い越さない() -> None:
    entry = divided([2, 1, 3, 4], [11])  # #2 はロックなどで始められず、#1 が先に流れた
    assert cycled(entry, [*CLOSED, *PARTS])["queue"] == [2, 11, 3, 4]


def test_分けた先が複数あれば_分けた順に並ぶ() -> None:
    entry = divided([1, 2, 3, 4], [12, 11])
    assert cycled(entry, [*CLOSED, *PARTS])["queue"] == [11, 12, 2, 3, 4]


def test_着手の条件を待つ分けた先は_条件が揃ってキューへ入ると同じ位置に入る() -> None:
    waiting = [PARTS[0], issue(12, "残り 12", split(1) + after(11))]
    entry = divided([2, 1, 3, 4], [11])
    assert cycled(entry, [*CLOSED, *waiting])["queue"] == [2, 11, 3, 4]
    started(entry, 11)["running"] = []
    entry["queue"] = [12, *entry["queue"]]  # 条件の揃った Issue は、キューの先頭へ戻る
    issues = [*CLOSED, issue(11, "残り 11", split(1), closed="2026-12-27"), waiting[1]]
    assert cycled(entry, issues)["queue"] == [2, 12, 3, 4]


def test_人が決めた並びの中の_Issue_が分かれても_ほかの_Issue_どうしの並びは変わらない() -> None:
    entry = planned(WAITING, [1, 2, 3, 4])
    ordered(entry, 4, 1, 3)
    before = list(cycled(entry, WAITING)["queue"])
    started(entry, 1)["running"] = []
    entry["queue"] = [*entry["queue"], 11, 12]
    for _ in range(3):  # 並べ直すたびにずれない
        queue = cycled(entry, [*CLOSED, *PARTS])["queue"]
        assert queue == [n for m in before for n in ([11, 12] if m == 1 else [m])]


def test_人が並べ替えた分けた先は_その位置を保つ() -> None:
    entry = cycled(divided([1, 2, 3, 4], [11, 12]), [*CLOSED, *PARTS])
    ordered(entry, 12, 2, 3, 11)
    assert entry["queue"] == [12, 2, 3, 11, 4]
    for _ in range(2):
        assert cycled(entry, [*CLOSED, *PARTS])["queue"] == [12, 2, 3, 11, 4]


def test_人が分けた先より前へ並べ替えた_Issue_は_挙げていない分けた先にも追い越されない() -> None:
    entry = cycled(divided([1, 2, 3, 4], [11, 12]), [*CLOSED, *PARTS])
    ordered(entry, 3, 11)
    assert entry["queue"] == [3, 12, 2, 11, 4]
    assert cycled(entry, [*CLOSED, *PARTS])["queue"] == [3, 12, 2, 11, 4]


def test_要望で後ろへ動かした分けた先は_元の位置へ戻らない() -> None:
    entry = cycled(divided([1, 2, 3, 4], [11]), [*CLOSED, *PARTS])
    reflected(entry, wish("#11 を #3 の次に"))
    queue = cycled(entry, [*CLOSED, *PARTS])["queue"]
    assert queue.index(11) == queue.index(3) + 1


def test_要望で先に流すと頼んだ_Issue_は_分けた先より前に来る() -> None:
    entry = cycled(divided([1, 2, 3, 4], [11]), [*CLOSED, *PARTS])
    reflected(entry, wish("#3 を先に"))
    assert cycled(entry, [*CLOSED, *PARTS])["queue"] == [3, 11, 2, 4]


def test_急ぎの_Issue_は_分けた先より前に来る() -> None:
    entry = divided([1, 2, 3, 4], [11])
    entry[shape.URGENT] = [4]
    assert cycled(entry, [*CLOSED, *PARTS])["queue"] == [4, 11, 2, 3]


@pytest.mark.parametrize(("placed", "queue"), [(False, [9, 11, 2]), (True, [11, 9, 2])], ids=["順を決めていない", "人が順を決めた"])
def test_リファクタリングの_Issue_は_人が元の_Issue_の順を決めたときだけ後に回る(placed: bool, queue: list[int]) -> None:
    refactoring = issue(9, "リファクタリング")
    entry = planned(WAITING, [1, 2])
    entry[shape.PERSON_PLACED] = [{"issue": 1, "first": True}] if placed else []
    started(entry, 1)["running"] = []
    entry["queue"] = [2, 9, 11]
    entry[shape.DEBTS] = [{"issue": 9, "filed_at": "2026-12-26T00:00:00+00:00", "started_at": None}]
    assert cycled(entry, [*CLOSED, refactoring, PARTS[0]])["queue"] == queue


def test_分けた先がさらに分かれても_残りの分けた先より前に入る() -> None:
    entry = cycled(divided([1, 2, 3, 4], [11, 12]), [*CLOSED, *PARTS])
    started(entry, 11)["running"] = []
    entry["queue"] = [*entry["queue"], 21]
    issues = [*CLOSED, issue(11, "残り 11", split(1), closed="2026-12-27"), PARTS[1], issue(21, "残り 21", split(11))]
    assert cycled(entry, issues)["queue"] == [21, 12, 2, 3, 4]


def test_始められなかった_Issue_と_閉じて分けた先の残らない_Issue_の位置は残さない() -> None:
    entry = started(planned(WAITING, [1, 2, 3, 4]), 1, failed="起動できない")
    assert entry[shape.SPLIT_PLACES] == []
    entry = cycled(divided([1, 2, 3, 4], [11]), [*CLOSED, *PARTS])
    ended = [issue(n, f"残り {n}", split(1), closed="2026-12-27") for n in (11, 12)]
    assert cycled(entry, [*CLOSED, *ended])[shape.SPLIT_PLACES] == []


def test_計画の周の中で分かれた_Issue_の分けた先が_判断の_AI_が末尾へ入れても次に始まる(tmp_path: Path) -> None:
    world = Themed([answer(queue=[1, 2, 3, 4]), answer(queue=[2, 3, 4, 11])])
    world.concurrency, world.issues = 1, WAITING
    try:
        plan.turn(tmp_path, world, [MAIN])
        world.states[1], world.issues = (flow.DONE, None, None), [*CLOSED, PARTS[0]]
        world.lines = 10**6  # もう一度判断させる
        entry = plan.turn(tmp_path, world)["repos"][MAIN]
    finally:
        record.stop_dbos()
    assert (entry["running"], entry["queue"]) == ([11], [2, 3, 4])
