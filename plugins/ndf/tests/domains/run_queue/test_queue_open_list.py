"""`ndf supervisor` の開いている Issue の一覧と判断の材料（#6155）: 開いた Issue が数百件でも、一覧の取得は周に 1 回（2 周目からは
差分だけ）で、判断の AI へ渡す材料は流せる候補の数に比例し、開いた Issue の総数に比例しない。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.domains.queue import authors, judge_materials, open_list, plan, shape
from ndf.domains.queue import world as world_mod
from ndf.domains.run import record

from .test_queue_plan import Fake, answer

MAIN = "/repo"
BY = {"user": {"login": "w", "id": 1}, "author_association": "MEMBER"}
OLD, NEW = "2026-12-01T00:00:00Z", "2026-12-15T00:00:00Z"
# 範囲で絞るリポジトリ（流してよいラベル）
SCOPED = {"kind": "label", "name": "go"}


def issue(number: int, updated: str = OLD, state: str = "open", labels: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "number": number,
        "title": f"題 {number}",
        "body": "本文" * 200,
        "state": state,
        "labels": [{"name": name} for name in labels],
        "updated_at": updated,
        "created_at": OLD,
        "html_url": f"https://github.com/o/r/issues/{number}",
        **BY,
    }


class Hub:
    """開いている Issue の一覧を返す偽の GitHub。読んだ一覧の要求（絞り込み）を `listed` に残す。"""

    repo = "o/r"

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = {r["number"]: r for r in rows}
        self.listed: list[dict[str, Any]] = []

    def pages(self, path: str, query: dict[str, Any]) -> list[dict[str, Any]]:
        assert path == "/repos/o/r/issues"
        self.listed.append(dict(query))
        if "since" in query:
            return [r for r in self.rows.values() if r["updated_at"] >= query["since"]]
        return [r for r in self.rows.values() if r["state"] == "open"]


def world_of(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, hub: Hub) -> world_mod.World:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world, "rules", lambda main: judge_materials.repo_rules({}, "main"))
    monkeypatch.setattr(world, "limits", lambda main: {"authors": "all", "go_label": "go"})
    monkeypatch.setattr(world, "assignee", lambda main: "all")  # 担当者の絞り（既定）は test_queue_assignee.py が見る
    monkeypatch.setattr(world_mod.report, "progress_rows", lambda folder, numbers=(): [])
    monkeypatch.setattr(world, "_base", lambda main: SimpleNamespace(branch="main"))
    monkeypatch.setattr(world_mod.base_span, "pulls_merged_after", lambda hub, branch, at: [])
    for name in ("downstream", "release_scope"):
        monkeypatch.setattr(world, name, lambda main: [])
    return world


def one_cycle(world: world_mod.World, entry: dict[str, Any]) -> dict[str, Any]:
    """周の中で一覧を読む口をすべて通り、判断の材料を返す。"""
    world.fresh_issues()
    world.blocked(MAIN)
    world.parents(MAIN)
    world.in_scope(MAIN, SCOPED)
    return world.materials(MAIN, entry, {"reasons": [], "metrics": None}, [])


def entry_of(inside: list[int], judged_at: str, stocktake_at: str) -> dict[str, Any]:
    return {
        **shape.new_entry(),
        "scope": SCOPED,
        "authors": "all",
        "in_scope": inside,
        "last": {"at": judged_at},
        shape.STOCKTAKE_AT: stocktake_at,
    }


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def test_400_件の開いた_Issue_でも_一覧の取得は周に_1_回で_2_周目からは差分だけを読む(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub([issue(n) for n in range(1, 401)])
    world = world_of(monkeypatch, tmp_path, hub)
    entry = entry_of([], now(), now())
    one_cycle(world, entry)
    assert hub.listed == [{"state": "open", "per_page": 100}]
    hub.listed.clear()
    hub.rows[7] = issue(7, NEW, labels=("go",))  # 周の間に 1 件にラベルが付いた
    one_cycle(world, entry)
    assert hub.listed == [{"state": "all", "since": OLD, "per_page": 100}]
    assert world.in_scope(MAIN, SCOPED).numbers == [7]  # 差分を写しへ重ねた


def test_差分に閉じた_Issue_があれば全部を読み直し_閉じた_Issue_は一覧から消える(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = Hub([issue(n) for n in range(1, 401)])
    world = world_of(monkeypatch, tmp_path, hub)
    one_cycle(world, entry_of([], now(), now()))
    hub.listed.clear()
    hub.rows[3] = issue(3, NEW, state="closed")
    got = one_cycle(world, entry_of([], now(), now()))
    assert hub.listed == [{"state": "all", "since": OLD, "per_page": 100}, {"state": "open", "per_page": 100}]
    assert got["held"]["count"] == 399


def test_全部を読んでから決まった秒が過ぎたら_差分でなく全部を読み直す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock, real = [0.0], open_list.OpenList
    monkeypatch.setattr(world_mod.open_list, "OpenList", lambda: real(lambda: clock[0]))
    hub = Hub([issue(1)])
    world = world_of(monkeypatch, tmp_path, hub)
    one_cycle(world, entry_of([], now(), now()))
    clock[0] = open_list.limits.seconds(open_list.FULL)
    one_cycle(world, entry_of([], now(), now()))
    assert hub.listed == [{"state": "open", "per_page": 100}] * 2


def _issues_size(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, total: int, candidates: int) -> tuple[int, dict[str, Any]]:
    hub = Hub([issue(n, labels=("go",) if n <= candidates else ()) for n in range(1, total + 1)])
    world = world_of(monkeypatch, tmp_path, hub)
    got = one_cycle(world, entry_of(list(range(1, candidates + 1)), "2026-11-30T00:00:00+00:00", now()))
    return len(json.dumps(got["issues"], ensure_ascii=False)), got


def test_判断の材料の字数は流せる候補の数に比例し_開いた_Issue_の総数に比例しない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    size_400, got = _issues_size(monkeypatch, tmp_path, 400, 20)
    size_800, _got = _issues_size(monkeypatch, tmp_path, 800, 20)
    size_40, _got = _issues_size(monkeypatch, tmp_path, 400, 40)
    assert size_400 == size_800
    assert size_40 == pytest.approx(2 * size_400, rel=0.05)
    assert [i["number"] for i in got["issues"]] == list(range(1, 21))
    assert got["held"] == {
        "outside": list(range(21, 401)),
        "locked": [],
        "blocked": [],
        "handed": [],
        "person_held": [],
        "count": 380,
    }  # 流せない Issue は番号と件数だけ
    assert got["stocktake"] is False


def test_本文の先頭は前の判断の後に変わった_Issue_だけに付き_棚卸しの周はすべての_Issue_を本文つきで渡す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub([issue(1, labels=("go",)), issue(2, NEW, labels=("go",)), issue(3)])
    world = world_of(monkeypatch, tmp_path, hub)
    got = one_cycle(world, entry_of([1, 2], "2026-12-10T00:00:00+00:00", now()))
    assert {i["number"]: i["body"] is not None for i in got["issues"]} == {1: False, 2: True}
    due = (datetime.now(timezone.utc) - timedelta(seconds=world_mod.limits.seconds(world_mod.STOCKTAKE) + 60)).isoformat()
    got = one_cycle(world, entry_of([1, 2], "2026-12-10T00:00:00+00:00", due))
    assert got["stocktake"] is True and got["held"]["count"] == 0
    assert {i["number"]: i["body"] is not None for i in got["issues"]} == {1: True, 2: True, 3: True}


class Stocktaking(Fake):
    """棚卸しの周の材料を返す。"""

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        return {**super().materials(main, entry, looked, wishes), "stocktake": entry[shape.STOCKTAKE_AT] is None}

    def in_scope(self, main: str, scope: Any) -> authors.Inside:
        return authors.Inside("all", [], {})


def test_棚卸しの周の判断を実行したら時刻を計画に残し_次の判断は棚卸しにしない(tmp_path: Path) -> None:
    world = Stocktaking([answer(), answer()])
    state = plan.turn(tmp_path, world, ["/repo/a"])
    at = state["repos"]["/repo/a"][shape.STOCKTAKE_AT]
    assert at is not None and at <= record.now()
