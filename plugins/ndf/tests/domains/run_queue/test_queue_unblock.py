"""blocked by で流せない Issue を、相手が閉じたら次の判断を待たずに流し直す（#6068）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import plan, settle, wish_runs
from ndf.domains.queue import world as world_mod
from ndf.domains.queue.shape import UNBLOCK, new_entry, requeue_unblocked
from ndf.domains.run import halt, record

from .test_queue_plan import MAIN, Fake, _quick_rest, answer  # noqa: F401 周の休みを短くする


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def test_止まった_Issue_は_blocked_by_が閉じたら_判断を回さずに流し直す(tmp_path: Path) -> None:
    found = [{"issue": 1, "by": 9, "evidence": "1 は 9 の直しが前提"}]
    world = Fake([answer(queue=[1, 2, 3]), answer(queue=[3], blocked_by=found)], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("stopped", "check", "検査が落ちた")
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (entry["running"], entry[UNBLOCK]) == ([2, 3], [1])
    world.waiting_for = {1: [{"repo": "o/r", "number": 9}]}
    world.states[2] = ("done", None, None)
    world.calls.clear()
    rounds = iter(range(100))
    real = world.run_states

    def states(main: str, numbers: Any) -> Any:
        if next(rounds) == 2:
            world.waiting_for = {}  # 9 が閉じた
        return real(main, numbers)

    world.run_states = states  # type: ignore[method-assign]
    world.answers = [answer()]  # キューが空いた出来事の判断（1 は材料で blocked のまま）
    plan.turn(tmp_path, world)
    world.calls.clear()
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert world.calls == [("launch", 1)]  # judge を呼ばない
    assert (entry["running"], entry[UNBLOCK], entry["stuck"]) == ([3, 1], [], [])


def _settled(entry: dict[str, Any], wish: str = "", **over: Any) -> list[int]:
    entry = {**new_entry(), "authors": "all", "blocked": [1], **entry}
    world = Fake([])
    world.waiting_for = {1: [{"repo": "o/r", "number": 9}]}  # 読み直しても #1 の blocked by は残る
    settle.settle_answer(world, MAIN, entry, {"answer": answer(**over)}, [{"text": wish}] if wish else [])  # type: ignore[arg-type]
    return list(entry[UNBLOCK])


def test_流し直しを待つのは_流すと決めたか止まった_blocked_な_Issue_だけにする() -> None:
    stuck = {"issue": 1, "state": "stopped", "reason": "検査が落ちた"}
    assert _settled({"stuck": [stuck]}) == [1]
    assert _settled({}, queue=[1, 2]) == [1]
    assert _settled({UNBLOCK: [1]}) == [1]
    assert _settled({}) == []
    assert _settled({"stuck": [{**stuck, "state": halt.USER_STOP}]}) == []  # 人が止めた
    assert _settled({UNBLOCK: [1]}, wish="#1 を先に", queue=[1]) == [1]
    assert _settled({UNBLOCK: [1]}, close=[{"issue": 1, "why": "done", "evidence": "PR 70"}]) == []
    assert _settled({UNBLOCK: [1]}, ask=[{"issue": 1, "question": "?", "why": "information"}]) == []


def test_要望が番号に触れただけの待つ_Issue_はunblock_に残り_blocked_by_が閉じたら先頭へ戻る() -> None:
    wishes = [{"text": "#2 を先頭に戻す。#1 はその次のまま"}]
    entry = {**new_entry(), "authors": "all", "blocked": [1], UNBLOCK: [1]}
    errors = settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=[2])}, wishes)  # type: ignore[arg-type]
    assert (entry["queue"], entry[UNBLOCK], errors) == ([2], [1], [])
    entry["blocked"] = []  # 相手が閉じた
    requeue_unblocked(entry)
    assert (entry["queue"], entry[UNBLOCK]) == ([1, 2], [])


MERGE = {"title": "まとめ", "body": "本文", "issues": [1, 2], "evidence": "同じファイル"}


@pytest.mark.parametrize(
    ("over", "why"),
    [
        ({"drop": [{"issue": 1, "why": "人の要望でやらない"}]}, "人の要望でやらない"),
        ({"close": [{"issue": 1, "why": "done", "evidence": "PR 70"}]}, "閉じた"),
        ({"merge": [MERGE]}, "まとめる"),
        ({"ask": [{"issue": 1, "question": "?", "why": "information"}]}, "人に問う"),
        ({"wait_human": [{"issue": 1, "work": "実機で確かめる"}]}, "着手の条件"),
    ],
)
def test_判断が外すと回答した待つ_Issue_はunblock_から外れ_番号と理由が残り_要望は断りにならない(over: dict[str, Any], why: str) -> None:
    wishes = [{"text": "#1 はやらない"}]
    entry = {**new_entry(), "authors": "all", "blocked": [1], UNBLOCK: [1]}
    world = Fake([])
    world.wait_for_people = lambda *_: None  # type: ignore[attr-defined]
    errors = settle.settle_answer(world, MAIN, entry, {"answer": answer(**over)}, wishes)  # type: ignore[arg-type]
    assert entry[UNBLOCK] == []
    assert len(errors) == 1 and errors[0].startswith("#1 ") and why in errors[0]
    assert [o["result"] for o in wish_runs.outcomes(entry, wishes, errors)] == [wish_runs.REFLECTED]


def test_まとめた_Issue_と人が止めた_Issue_は_要望が触れてもunblock_に入らない() -> None:
    stopped = {"issue": 1, "state": halt.USER_STOP, "reason": "人が止めた"}
    assert _settled({"stuck": [stopped]}, wish="#1 はその次のまま") == []
    assert _settled({"queue": [1, 2]}, wish="#1 はその次のまま", merge=[MERGE]) == []


def test_流している_Issue_はキューへ重ねて戻さない() -> None:
    entry = {**new_entry(), UNBLOCK: [1, 2, 3], "blocked": [3], "running": [2], "queue": [4]}
    requeue_unblocked(entry)
    assert (entry["queue"], entry[UNBLOCK]) == ([1, 4], [3])


def test_判断が同じリポジトリの_blocked_by_を外すと回答すると_同じ判断で依存を外して流す(tmp_path: Path) -> None:
    removal = {"issue": 1, "by": 9, "evidence": "9 の確かめに 1 が必要"}  # 前のバージョンの回答は repo を持たない
    world = Fake([answer(queue=[1], remove_blocked_by=[removal])])
    world.waiting_for = {1: [{"repo": "o/r", "number": 9}]}
    entry = plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]
    reason = "## ndf supervisor が blocked by から #9 を外した理由\n\n9 の確かめに 1 が必要\n"
    assert [c for c in world.calls if c[0] != "judge"] == [("unblock", 1, "o/r", 9), ("rewrite", 1, reason), ("launch", 1)]
    assert (entry["running"], entry["blocked"]) == ([1], [])


def test_流してよい範囲の外の_Issue_の_blocked_by_は外さない() -> None:
    world = Fake([])
    entry = {**new_entry(), "authors": "write", "in_scope": [2], "blocked": [1]}
    told = answer(remove_blocked_by=[{"issue": 1, "by": 9, "evidence": "理由"}])
    errors = settle.settle_answer(world, MAIN, entry, {"answer": told}, [])  # type: ignore[arg-type]
    assert world.calls == []
    assert len(errors) == 1 and errors[0].startswith("#1 は流してよい範囲の外")


class DepHub:
    """Issue の id を GET で返し、依存の DELETE を記録する GitHub。"""

    repo = "o/r"

    def __init__(self) -> None:
        self.sent: list[tuple[Any, ...]] = []

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        self.sent.append((method, path, payload))
        ids = {"/repos/o/r/issues/1508": 111, "/repos/devbasex/nd-factory/issues/1508": 222}
        return {"id": ids[path]} if method == "GET" else None


@pytest.mark.parametrize(
    ("repo", "got", "blocker_id"),
    [("devbasex/nd-factory", "devbasex/nd-factory", 222), (None, "o/r", 111)],  # 別のリポジトリと、同じリポジトリ
)
def test_blocked_by_は相手のリポジトリと番号で外し_同じ番号の計画のリポジトリの_Issue_と取り違えない(
    monkeypatch: pytest.MonkeyPatch, repo: Any, got: str, blocker_id: int
) -> None:
    hub = DepHub()
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    assert world.unblock("/repo", 6585, 1508, repo) == got
    assert hub.sent == [
        ("GET", f"/repos/{got}/issues/1508", None),
        ("DELETE", f"/repos/o/r/issues/6585/dependencies/blocked_by/{blocker_id}", None),
    ]


OTHER = {"repo": "devbasex/nd-factory", "number": 1508}
REMOVAL = {"issue": 6585, "repo": "devbasex/nd-factory", "by": 1508, "evidence": "人の要望で外す"}
WISHES = [{"text": "#6585 の blocked by を外して流して"}]


def _remove(world: Fake, removal: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    entry = {**new_entry(), "authors": "all", "blocked": [6585]}
    told = answer(queue=[6585], remove_blocked_by=[removal])
    return entry, settle.settle_answer(world, MAIN, entry, {"answer": told}, WISHES)  # type: ignore[arg-type]


def test_要望で別のリポジトリの依存を外せば_理由を残し_同じ判断でキューへ入れ_blocked_by_が残ると断らない() -> None:
    world = Fake([])
    world.waiting_for = {6585: [OTHER]}
    entry, errors = _remove(world, REMOVAL)
    reason = "## ndf supervisor が blocked by から devbasex/nd-factory#1508 を外した理由\n\n人の要望で外す\n"
    assert world.calls == [("unblock", 6585, "devbasex/nd-factory", 1508), ("rewrite", 6585, reason)]
    assert (entry["queue"], entry["blocked"], errors) == ([6585], [], [])
    assert [o["result"] for o in wish_runs.outcomes(entry, WISHES, errors)] == [wish_runs.REFLECTED]


def test_同じ番号の計画のリポジトリの_Issue_が相手に残れば_外しても待たせる() -> None:
    world = Fake([])
    world.waiting_for = {6585: [{"repo": "o/r", "number": 1508}, OTHER]}
    entry, errors = _remove(world, REMOVAL)
    assert world.waiting_for == {6585: [{"repo": "o/r", "number": 1508}]}
    assert (entry["queue"], entry["blocked"]) == ([], [6585])
    assert (
        "rewrite",
        6585,
        "## ndf supervisor が blocked by から devbasex/nd-factory#1508 を外した理由\n\n人の要望で外す\n",
    ) in world.calls


def test_外した後も依存が残れば誤りとして記録し_外した理由を本文に書かない() -> None:
    world = Fake([])
    world.fixed = False
    world.waiting_for = {6585: [OTHER]}
    entry, errors = _remove(world, REMOVAL)
    assert [c[0] for c in world.calls] == ["unblock"]
    assert entry["blocked"] == [6585]
    assert any("devbasex/nd-factory#1508 を外せない" in e and "残る" in e for e in errors)
