"""検証困難から切り出した Issue（ラベル `ndf: watch`）を `ndf run` で流さず、検知だけを続ける（#6890）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import plan, settle, shape, verify_cycle, verify_results
from ndf.domains.queue import scope as scope_mod
from ndf.domains.queue import world as world_mod

from .test_queue_open_list import Hub, entry_of, issue, now, one_cycle, world_of
from .test_queue_plan import MAIN, Fake, _close, _quick_rest, _turn_with_wish, answer  # noqa: F401 自動で使う fixture も持ち込む

QUERY = "repo:o/r is:issue 起きた"
BODY = f"## 着手の条件\n\n- [ ] count: `{QUERY}` >= 1\n"
STOP = ("stopped", "build", "着手の条件が成り立っていない")


def _launched(world: Fake) -> list[int]:
    return [c[1] for c in world.calls if c[0] == "launch"]


@pytest.mark.parametrize("stocktake", [False, True])
def test_切り出した_Issue_と止まった記録は_棚卸しの周でも判断の材料に入らない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stocktake: bool
) -> None:
    world = world_of(monkeypatch, tmp_path, Hub([issue(1, labels=("go",)), issue(2, labels=("go", verify_results.WATCH_LABEL))]))
    run = {"result": "stopped", "pr": None, "reason": STOP[2], "step": STOP[1]}
    monkeypatch.setattr(world_mod.report, "progress_rows", lambda folder, numbers=(): [{"name": f"#{n}", **run} for n in (1, 2)])
    old = (datetime.now(timezone.utc) - timedelta(seconds=world_mod.limits.seconds(world_mod.STOCKTAKE) + 60)).isoformat()
    got = one_cycle(world, entry_of([1, 2], now(), old if stocktake else now()))
    assert got["stocktake"] is stocktake
    assert ([i["number"] for i in got["issues"]], [r["name"] for r in got["runs"]]) == ([1], ["#1"])


def test_判断がキューへ入れても_切り出した_Issue_は流さず理由を残す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[5, 6])], concurrency=3)
    world.watching = [{"number": 5, "body": BODY}]
    state = plan.turn(tmp_path, world, [MAIN])
    assert _launched(world) == [6] and state["repos"][MAIN]["queue"] == []
    assert any(e.startswith("#5 ") and "検知" in e for e in state["judgments"][-1]["errors"])


def test_blocked_by_が残る切り出した_Issue_を判断が選んでも_閉じるのを待つ列に入れない() -> None:
    entry = {**shape.new_entry(), scope_mod.AUTHORS: scope_mod.ALL, "blocked": [5]}
    entry[shape.VERIFY] = {**verify_cycle.new_verify(), "watch": [5]}
    world = Fake([])
    world.waiting_for = {5: [{"repo": "o/r", "number": 3}]}
    settle.settle_answer(world, MAIN, entry, {"answer": answer(queue=[5])}, [])
    assert (entry["queue"], entry[shape.UNBLOCK]) == ([], [])


def test_blocked_by_が閉じるか着手の条件が揃って待ちから戻っても_切り出した_Issue_は流さない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[5]), *(answer() for _ in range(3))], concurrency=3)
    world.waiting_for = {5: [{"repo": "o/r", "number": 3}]}
    assert plan.turn(tmp_path, world, [MAIN])["repos"][MAIN][shape.UNBLOCK] == [5]  # ラベルを読む前のバージョンの計画
    world.watching = [{"number": n, "body": BODY} for n in (5, 7)]
    world.waiting_for = {}
    world.waiting = {7: {"updated_at": "t1", "body": BODY}}
    world.counts = {QUERY: 1}
    entry = _turn_with_wish(tmp_path, world, "続ける")["repos"][MAIN]
    assert _launched(world) == []
    assert (entry["queue"], entry[shape.UNBLOCK], entry[shape.WAITS]) == ([], [], [])


def test_止まりと待ちに残る切り出した_Issue_は計画から外れ_後の判断にも上がらない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[5]), *(answer() for _ in range(5))], concurrency=3)
    plan.turn(tmp_path, world, [MAIN])
    world.states[5] = STOP
    world.waiting = {7: {"updated_at": "t1", "body": BODY}}
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert ([s["issue"] for s in entry["stuck"]], shape.waiting_issues(entry)) == ([5], {7})
    world.watching = [{"number": n, "body": BODY} for n in (5, 7)]
    for _ in range(2):
        state = _turn_with_wish(tmp_path, world, "続ける")
        entry = state["repos"][MAIN]
        assert (entry["stuck"], entry[shape.WAITS], entry["queue"], entry[shape.FAILURES]) == ([], [], [], {})
        assert not any("#5" in r or "#7" in r for r in state["judgments"][-1]["reasons"])
    assert _launched(world) == [5]


@pytest.mark.parametrize("blocking", [0, 1])
def test_流さない切り出した_Issue_も_blocked_by_の有無に関わらず検知し_count_が成り立てば閉じる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocking: int
) -> None:
    row: dict[str, Any] = {**issue(5, labels=(verify_results.WATCH_LABEL,)), "body": BODY}
    row["issue_dependencies_summary"] = {"blocked_by": blocking, "blocking": 0, "total_blocked_by": blocking, "total_blocking": 0}
    real = world_of(monkeypatch, tmp_path, Hub([row]))
    closed: list[int] = []
    monkeypatch.setattr(real, "close", lambda main, number, why, evidence: closed.append(number))
    world = Fake([])
    world.verify_settings = lambda main: (True, {})
    world.usage_records = lambda main, positions: ([], {})  # type: ignore[attr-defined]
    world.arrivals = lambda main, rows: {}  # type: ignore[attr-defined]
    world.prune_lacking = lambda main: None  # type: ignore[attr-defined]
    world.watch_rows, world.settle_watch = real.watch_rows, real.settle_watch  # type: ignore[method-assign,attr-defined]
    counts = {QUERY: 0}
    world.watch_counts = lambda main, queries: {q: counts[q] for q in queries}  # type: ignore[attr-defined]
    entry = {**shape.new_entry(), "queue": [5], "blocked": [5] if blocking else []}
    for found, want in ((0, []), (1, [5])):
        counts[QUERY] = found
        verify_cycle.read_watched(world, MAIN, entry)
        verify_cycle.drop_watched(entry)
        entry[shape.VERIFY]["watch_at"] = None  # 次に読む時期が来た
        verify_cycle.observe_verify(world, MAIN, entry)
        assert (closed, entry["queue"]) == (want, [])


def test_材料は決まった順の項目を持ち_前の判断が無ければ入った_PR_を探さず_並びのかたよりはキューがあるときだけ数える(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 現状固定（#7811）: 構造を直す前の出力をそのまま期待値にした
    world = world_of(monkeypatch, tmp_path, Hub([issue(1, labels=("go",))]))
    pulls = [{"number": 7, "title": "入った", "body": "本文"}]
    searched: list[tuple[str, str]] = []
    monkeypatch.setattr(world_mod.base_span, "pulls_merged_after", lambda hub, branch, at: searched.append((branch, at)) or pulls)
    looked = {"reasons": [], "metrics": None}
    judged_at = now()
    entry = entry_of([1], judged_at, now())
    got = world.materials(MAIN, {**entry, "queue": [1, 3, 4]}, looked, [])
    assert (got["merged_pulls"], searched) == (pulls, [("main", judged_at)])
    none = {"verify_issues": [], "normal": 0, "verify": 0, "head": 0, "head_verify": 0, "want_verify": 0, "skewed": False}
    assert got["queue_mix"] == {**none, "normal": 3, "head": 3}
    before = ["repo", "rules", "reasons", "metrics", "wishes", "plan", "stocktake", "issues", "held", "merged_pulls", "runs"]
    after = ["ndf_faults", "verifying", "downstream", "unreleased", "foreign", "queue_mix", "check_waits", "verify_environments"]
    assert list(got) == [*before, *after, "waiting_checks"]
    bare = {k: v for k, v in entry.items() if k != "queue"}
    first = world.materials(MAIN, {**bare, "last": None}, looked, [])
    assert (first["merged_pulls"], len(searched)) == ([], 1)
    assert first["queue_mix"] == none
