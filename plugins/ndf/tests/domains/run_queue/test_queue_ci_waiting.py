"""マージを待つ `ndf run` はスロットを使わず、AI の工程へ戻る前に取り直す（#6641）: 計画の側の数え方と順。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import plan, settle, shape, starts, status, verify_cycle
from ndf.domains.queue.world import World
from ndf.domains.run import queue_slot, record

from .test_queue_order import _verify_entry
from .test_queue_plan import MAIN, OTHER, Fake, _entry, _quick_rest, answer  # noqa: F401 fixture
from .test_queue_waits import _items


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _starts(concurrency: int, usage: Any = None, **repos: Any) -> list[tuple[str, int, str]]:
    state = {**shape.initial(), "repos": {MAIN: _entry(authors="all", **repos)}, "usage": usage}
    return starts.plan_starts(state, Fake([], concurrency=concurrency), False)


def test_CI_を待つ_ndf_run_があると_その分も上限まで新しい_Issue_を始める() -> None:
    assert _starts(2, running=[1, 2, 3], ci_waiting=[1, 2], queue=[4, 5]) == [(MAIN, 4, "start")]
    assert _starts(2, running=[1, 2], ci_waiting=[1, 2], queue=[4, 5, 6]) == [(MAIN, 4, "start"), (MAIN, 5, "start")]


def test_流している数と_CI_を待つ数の合計が上限の_2_倍に達したら新しい_Issue_を始めない() -> None:
    assert _starts(2, running=[1, 2, 3], ci_waiting=[1, 2, 3], queue=[4, 5]) == [(MAIN, 4, "start")]
    assert _starts(2, running=[1, 2, 3, 7], ci_waiting=[1, 2, 3, 7], queue=[4, 5]) == []


def test_急ぎと指定した_Issue_は_マージ待ちが満杯でも空きスロットの数だけ始める() -> None:
    full = {"running": [1, 2, 3, 7], "ci_waiting": [1, 2, 3, 7], "queue": [4, 5, 6, 8]}
    assert _starts(2, **full, urgent=[5, 8]) == [(MAIN, 5, "start"), (MAIN, 8, "start")]
    assert _starts(1, **full, urgent=[5, 8]) == [(MAIN, 5, "start")]
    assert _starts(2, **{**full, "running": [1, 2, 3, 7, 9, 10]}, urgent=[5]) == []  # 空きスロットが無い


def _verify_starts(concurrency: int, queue: list[int], waiting: int, held: int = 0) -> list[tuple[str, int, str]]:
    """同じ環境の確かめの Issue 201・202 を持つ計画で、マージを待つものが `waiting` 件、スロットを使うものが `held` 件のときに始まるもの。"""
    numbers = list(range(50, 50 + waiting + held))
    entry = {**_verify_entry(queue, [201, 202]), "running": numbers, "ci_waiting": numbers[:waiting]}
    return starts.plan_starts({**shape.initial(), "repos": {MAIN: entry}}, Fake([], concurrency=concurrency), False)


def test_マージ待ちが満杯でも_確かめの_Issue_はキューの順で始まり_実装の_Issue_は始まらない() -> None:
    verify = (MAIN, 201, verify_cycle.KIND)
    assert _verify_starts(2, [4, 201, 5, 202], 4) == [verify]  # 202 は同じ環境が空くのを待つ
    assert _verify_starts(2, [4, 201, 5], 3) == [(MAIN, 4, "start"), verify]  # 合計の残りの 1 本は、先に並ぶ実装が使う
    assert _verify_starts(2, [4, 201], 4, held=2) == []  # 空きスロットが無い


def test_status_はマージ待ちが満杯でも_確かめの_Issue_の待つ理由にその上限を出さない() -> None:
    entry = _verify_entry([4, 201], [201])
    waits = {n: [w["kind"] for w in status._waiting_reasons(entry, n, [starts.MERGE_FULL])] for n in (4, 201)}
    assert waits == {4: ["merge_full"], 201: ["slot"]}


@pytest.mark.parametrize(
    ("texts", "launched"),
    [
        (["#5 は急ぎ。空きがあれば始める"], [5]),
        (["#5 は急ぎではない"], []),
        (["#5 は急ぎ", "#5 は後回しにする"], []),  # 後の要望が外す
    ],
)
def test_人が急ぎと頼んだ_Issue_は_マージ待ちが満杯でも始まる(tmp_path: Path, texts: list[str], launched: list[int]) -> None:
    entry = {**shape.new_entry(), "authors": "all", "queue": [4, 5]}
    for text in texts:
        settle._keep_urgent(entry, [{"text": text}])
    entry.update(running=[1, 2], ci_waiting=[1, 2])
    state = {**shape.initial(), "repos": {MAIN: entry}}
    assert [n for _main, n, _kind in starts.plan_starts(state, Fake([], concurrency=1), False)] == launched
    waits = {n: [w["kind"] for w in status._waiting_reasons(entry, n, [starts.MERGE_FULL])] for n in (4, 5)}
    assert waits == {4: ["merge_full"], 5: ["slot"] if launched else ["merge_full"]}


def test_回答と見回りの続きは空きが無くても起動し_超えている間は新しい_Issue_を始めず_起動し直しの続きは空きを待つ() -> None:
    given = [{"issue": 3, "approved": True, "reason": None}]
    repos = {MAIN: _entry(running=[1, 2], again=[1, 2], answers=given), OTHER: _entry(running=[11], queue=[12], authors="all")}
    state = {**shape.initial(), "repos": repos}
    assert starts.plan_starts(state, Fake([], concurrency=1), False) == [(MAIN, 3, "approve")]  # 11 がスロットを埋めていても
    assert starts.plan_starts(state, Fake([], concurrency=3), False) == [(MAIN, 3, "approve"), (MAIN, 1, "again")]
    assert starts.plan_starts(state, Fake([], concurrency=5), False)[3:] == [(OTHER, 12, "start")]
    repos[MAIN][shape.PATROL] = [2]  # 見回りで流し直す続き
    assert starts.plan_starts(state, Fake([], concurrency=1), False) == [(MAIN, 3, "approve"), (MAIN, 2, "again")]
    repos[MAIN][shape.PATROL] = []
    repos[MAIN]["base_red"] = {"branch": "main", "issue": 2}
    assert starts.plan_starts(state, Fake([], concurrency=1), False) == [(MAIN, 3, "approve"), (MAIN, 2, "again")]


def test_待つ数が上限に達していても_続きと_AI_の工程へ戻る実行は始める() -> None:
    full = {"running": [1, 2, 3, 7, 8], "ci_waiting": [1, 2, 3, 7], "queue": [4]}
    assert _starts(2, **full, again=[8]) == [(MAIN, 8, "again")]
    assert _starts(2, **full, again=[8], slot_wanted=[3]) == [(MAIN, 3, "give_slot"), (MAIN, 8, "again")]


def test_AI_の工程へ戻る実行は_ほかのリポジトリの続きと新しい_Issue_より先にスロットを取り_空きを超えて渡さない() -> None:
    waiting = {"running": [1, 2, 3], "ci_waiting": [1, 2, 3], "slot_wanted": [1, 2, 3]}
    repos = {MAIN: _entry(running=[11], again=[11], queue=[12], authors="all"), OTHER: _entry(**waiting, authors="all")}
    state = {**shape.initial(), "repos": repos}
    assert starts.plan_starts(state, Fake([], concurrency=2), False) == [(OTHER, 1, "give_slot"), (OTHER, 2, "give_slot")]
    assert starts.plan_starts(state, Fake([], concurrency=4), False)[3:] == [(MAIN, 11, "again")]


def test_スロットがすべて使われていれば_戻る実行にも渡さない() -> None:
    assert _starts(2, running=[1, 2, 3], ci_waiting=[1], slot_wanted=[1], queue=[4]) == []


def test_すべてのアカウントが上限の間は_戻る実行にも渡さない() -> None:
    limited = {"state": "limited", "slots": 0, "reset_at": None}
    assert _starts(2, usage=limited, running=[1], ci_waiting=[1], slot_wanted=[1]) == []


def test_計画を回すと_CI_を待つ間に次を始め_CI_が落ちた実行は空いたスロットを新しい_Issue_より先に取り直す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3, 4])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()

    def turn_calls() -> list[tuple[Any, ...]]:
        world.calls.clear()
        state = plan.turn(tmp_path, world)
        assert shape.slots_used(state) <= 1  # AI の工程が動く本数は上限を超えない
        return list(world.calls)

    world.slots[1] = queue_slot.FREED  # 1 が merge の工程に入った
    assert turn_calls() == [("launch", 2)]
    world.slots[1] = queue_slot.WANTED  # 1 の CI が落ちた。2 はまだスロットを使っている
    world.states[2] = ("done", None, None)
    assert turn_calls() == [("give_slot", 1)]  # 待機中の 3 より先
    world.slots[1] = queue_slot.FREED  # 直して merge へ戻った
    assert turn_calls() == [("launch", 3)]


def test_計画は_ndf_run_が書いたスロットの状態を読み_渡すと取り直しの待ちが終わる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    queue_slot.hold_slot(tmp_path, 1)
    queue_slot.give_back(tmp_path, 1)
    assert world.run_slots(MAIN, [1, 2]) == {1: queue_slot.FREED, 2: None}  # 状態の無い実行は、スロットを使っていると数える
    world.give_slot(MAIN, 1)
    assert not queue_slot.slot_returned(tmp_path, 1)


def test_status_は_スロットを使う実行と_CI_を待つ実行の数を分けて出す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    got = _items(tmp_path, monkeypatch, running=[1, 2, 3], ci_waiting=[1, 2])
    assert (got["metrics"]["running"], got["metrics"]["ci_waiting"]) == (1, 2)
    assert "ndf run は 1 件" in got["summary"] and "待つ ndf run は 2 件" in got["summary"]


def test_status_の行は_スロットの状態を出し_使っている行の数と内訳が_running_と合う(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """流し直しを待つ続きはスロットを持たず、行の無い棚卸し・課題発見の分は内訳に出る（#6766）。"""
    over = {
        "running": [1, 2, 3, 4, 5],
        "ci_waiting": [1, 2],
        "slot_wanted": [2],
        "again": [4],
        shape.STOCKTAKE_RUN: {"state": "running", "why": "差分"},
        shape.DISCOVER_RUN: {"state": "running", "at": "2026-12-21T05:00:00+00:00"},
    }
    got = _items(tmp_path, monkeypatch, **over)
    slots = {i["name"]: i["slot"] for i in got["items"] if i["kind"] == "issue" and i["result"] == "running"}
    assert slots == {"#1": "freed", "#2": "wanted", "#3": "held", "#4": "no_slot", "#5": "held"}
    by = got["metrics"]["running_by"]
    assert by == {"run": 2, "verify": 0, "stocktake": 1, "discover": 1}
    assert by["run"] == sum(s == "held" for s in slots.values())
    assert sum(by.values()) == got["metrics"]["running"]


def test_status_の行は_merge_の工程の中で何をしているかを_ndf_run_の行から出す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [{"name": "#1", "result": "running", "merge_phase": "resolving_conflict"}, {"name": "#2", "result": "running"}]
    monkeypatch.setattr(status.report, "progress_rows", lambda _folder, _numbers: rows)
    got = _items(tmp_path, monkeypatch, running=[1, 2])
    phases = {i["name"]: i.get("merge_phase") for i in got["items"] if i["kind"] == "issue"}
    assert phases == {"#1": "resolving_conflict", "#2": None}


def test_現状固定_デフォルトブランチを直す_Issue_は_キューの先頭にあるときだけ空きを待たない() -> None:
    red = {"branch": "main", "issue": 90}
    assert _starts(1, running=[1], queue=[90, 3], base_red=red) == [(MAIN, 90, "start")]
    assert _starts(1, running=[1], queue=[3, 90], base_red=red) == []


def test_現状固定_ほかのリポジトリが起票した_Issue_は_どのリポジトリの_Issue_よりも後に始め_外すリポジトリからは始めない() -> None:
    row = {"issue": 10, "from": "o/unknown", "at": datetime.now(timezone.utc).isoformat()}
    repos = {
        MAIN: _entry(authors="all", queue=[10, 4], foreign=[row]),
        OTHER: _entry(authors="all", queue=[11]),
        "/repo/leaving": _entry(authors="all", queue=[12], leaving=True),
    }
    begun = [(MAIN, 4, "start"), (OTHER, 11, "start"), (MAIN, 10, "start")]
    for concurrency in (2, 3, 4):
        state = {**shape.initial(), "repos": repos}
        assert starts.plan_starts(state, Fake([], concurrency=concurrency), False) == begun[:concurrency]
