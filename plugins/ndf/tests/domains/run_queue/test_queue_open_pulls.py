"""`ndf run` が作った開いている PR の上限（#6979）: 上限に達したリポジトリでは、キューから新しい Issue を始めない。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from ndf.core.json_files import write_json
from ndf.domains.queue import open_pulls, plan, shape, starts
from ndf.domains.queue import world as world_mod
from ndf.domains.release import ndf_settings
from ndf.domains.run import record

from .test_queue_plan import MAIN, OTHER, Fake, _entry, answer
from .test_queue_waits import _items

REPO = "o/r"


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _row(number: int, ref: str, repo: str = REPO, draft: bool = False, labels: tuple[str, ...] = ()) -> dict[str, Any]:
    """GitHub の REST の開いている PR の 1 行。"""
    return {"number": number, "head": {"ref": ref, "repo": {"full_name": repo}}, "draft": draft, "labels": [{"name": n} for n in labels]}


def _pulls(count: int, limit: int = 6) -> dict[str, Any]:
    return {"limit": limit, "pulls": [{"pr": 100 + i, "issue": i} for i in range(count)]}


def _starts(concurrency: int = 4, **repo: Any) -> list[tuple[str, int, str]]:
    state = {**shape.initial(), "repos": {MAIN: _entry(authors="all", **repo)}}
    return starts.plan_starts(state, Fake([], concurrency=concurrency), False)


def test_CI_マージ_衝突を待つ_PR_もほかのマシンの_PR_も数え_人の承認だけを待つ下書きと_ndf_run_でない_PR_は数えない() -> None:
    rows = [
        _row(11, "run/1"),  # CI・マージ・衝突の解消を待つ（どのマシンが作ったかは問わない）
        _row(12, "run/2", draft=True, labels=("ndf: drafted",)),  # 人の承認だけを待つ設計の PR
        _row(13, "run/3", draft=True),  # 人が下書きにした PR は数える
        _row(14, "run/release-v1.2.3"),  # 版上げの PR
        _row(15, "feature/x"),  # 人の PR
        _row(16, "run/4", repo="fork/r"),  # フォークの同名ブランチ
        {**_row(17, "run/5"), "head": {"ref": "run/5", "repo": None}},  # 消えたフォーク
    ]
    assert open_pulls.run_pulls(rows, REPO) == [{"pr": 11, "issue": 1}, {"pr": 13, "issue": 3}]


def test_外の口は_GitHub_の開いている_PR_とリポジトリの設定の上限を読む(monkeypatch: pytest.MonkeyPatch) -> None:
    class Hub:
        repo = REPO

        def pages(self, path: str, query: Any = None) -> list[dict[str, Any]]:
            assert (path, query) == (f"/repos/{REPO}/pulls", {"state": "open"})
            return [_row(21, "run/7"), _row(22, "run/8", draft=True, labels=("ndf: drafted",))]

    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: Hub())
    monkeypatch.setattr(world, "limits", lambda main: {"open_pulls": 3})
    assert world.open_pulls(MAIN) == {"limit": 3, "pulls": [{"pr": 21, "issue": 7}]}


def test_上限の既定は_6_件で_リポジトリの設定で変えられる(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert ndf_settings.load(tmp_path).queue["open_pulls"] == 6
    write_json(ndf_settings.path_of(tmp_path), {"version": 1, "queue": {"open_pulls": 4}})
    assert ndf_settings.load(tmp_path).queue["open_pulls"] == 4


def test_開いている_PR_が上限に達したら_空きスロットがあっても新しい_Issue_を始めない() -> None:
    assert _starts(queue=[1, 2], open_pulls=_pulls(4)) == [(MAIN, 1, "start"), (MAIN, 2, "start")]
    assert _starts(queue=[1, 2], open_pulls=_pulls(5)) == [(MAIN, 1, "start")]  # 上限までの残りの件数だけ
    assert _starts(queue=[1, 2], open_pulls=_pulls(6)) == []
    assert _starts(queue=[1, 2], open_pulls=_pulls(2, limit=2)) == []
    assert _starts(queue=[1, 2], open_pulls=None) == [(MAIN, 1, "start"), (MAIN, 2, "start")]  # 読めるまでは止めない


def test_このマシンで流していてまだ_PR_の無い_ndf_run_も上限に数える() -> None:
    assert _starts(queue=[7, 8], running=[50, 51], open_pulls=_pulls(4)) == []
    assert _starts(queue=[7, 8], running=[50, 0], open_pulls=_pulls(4)) == [(MAIN, 7, "start")]  # #0 は PR を出した（_pulls の issue 0）


def test_上限はリポジトリごとで_ほかのリポジトリは始める() -> None:
    repos = {MAIN: _entry(authors="all", queue=[1], open_pulls=_pulls(6)), OTHER: _entry(authors="all", queue=[11])}
    state = {**shape.initial(), "repos": repos}
    assert starts.plan_starts(state, Fake([], concurrency=4), False) == [(OTHER, 11, "start")]


def test_上限の間も_空いたスロットは衝突の解消と_CI_の失敗の直しに先に渡す() -> None:
    waiting = {"running": [1, 2], "ci_waiting": [1, 2], "slot_wanted": [1], "queue": [5]}
    assert _starts(2, open_pulls=_pulls(6), **waiting) == [(MAIN, 1, "give_slot")]


def test_急ぎの_Issue_とデフォルトブランチを直す_Issue_は上限の間も始める() -> None:
    red = {"branch": "main", "commit": "c9", "failed": ["pytest"], "issue": 900}
    assert _starts(queue=[1, 2, 3], urgent=[2], open_pulls=_pulls(6)) == [(MAIN, 2, "start")]
    assert _starts(queue=[900, 1], base_red=red, open_pulls=_pulls(6)) == [(MAIN, 900, "start")]


def test_周は開いている_PR_を読み_上限に達していれば新しい_Issue_を始めない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2])], concurrency=2)
    world.open_prs = _pulls(6)
    state = plan.turn(tmp_path, world, [MAIN])
    assert [c for c in world.calls if c[0] == "launch"] == []
    assert state["repos"][MAIN]["open_pulls"] == _pulls(6)
    world.open_prs = _pulls(5)
    plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 1)]


def test_status_は上限で始めていないことと数えた_PR_を出す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    got = _items(tmp_path, monkeypatch, queue=[1, 2], urgent=[2], open_pulls=_pulls(6))
    waits = {i["name"]: [w["kind"] for w in i["waits"]] for i in got["items"] if i["kind"] == "issue"}
    assert waits == {"#1": ["open_pulls"], "#2": ["slot"]}
    assert got["metrics"]["repos"][0]["open_pulls"] == _pulls(6)
    assert "上限 6 件に達した" in got["summary"] and "#105" in got["summary"]
