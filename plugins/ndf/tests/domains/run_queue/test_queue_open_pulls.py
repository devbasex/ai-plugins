"""`ndf run` が作った開いている PR の上限（#6979）: 上限に達したリポジトリでは、キューから新しい Issue を始めない。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ndf.core.json_files import write_json
from ndf.domains.queue import filed, open_pulls, plan, shape, starts, verify_cycle, verify_results
from ndf.domains.queue import world as world_mod
from ndf.domains.release import ndf_settings
from ndf.domains.run import halt, record

from .test_queue_order import _verify_entry
from .test_queue_plan import MAIN, OTHER, Fake, _entry, answer
from .test_queue_verify import CONTEXT, RESTART, Issues, _body
from .test_queue_verify_cycle import Verifying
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
    return {"limit": limit, "pulls": [{"pr": 100 + i, "issue": i} for i in range(count)], "skipped": []}


def _starts(concurrency: int = 4, **repo: Any) -> list[tuple[str, int, str]]:
    state = {**shape.initial(), "repos": {MAIN: _entry(authors="all", **repo)}}
    return starts.plan_starts(state, Fake([], concurrency=concurrency), False)


def test_CI_マージ_衝突を待つ_PR_もほかのマシンの_PR_も数え_人の承認だけを待つ下書きと_ndf_run_でない_PR_は数えない(tmp_path: Path) -> None:
    rows = [
        _row(11, "run/1"),  # CI・マージ・衝突の解消を待つ（どのマシンが作ったかは問わない）
        _row(12, "run/2", draft=True, labels=("ndf: drafted",)),  # 人の承認だけを待つ設計の PR
        _row(13, "run/3", draft=True),  # 人が下書きにした PR は数える
        _row(14, "run/release-v1.2.3"),  # 版上げの PR
        _row(15, "feature/x"),  # 人の PR
        _row(16, "run/4", repo="fork/r"),  # フォークの同名ブランチ
        {**_row(17, "run/5"), "head": {"ref": "run/5", "repo": None}},  # 消えたフォーク
    ]
    assert open_pulls.run_pulls(rows, REPO, tmp_path) == [{"pr": 11, "issue": 1}, {"pr": 13, "issue": 3}]


def test_Redmine_の接頭辞の名前は_ndf_run_が出した_PR_だけを数え_検証ブランチへの_PR_は数えない(tmp_path: Path) -> None:
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf/project.json").write_text(json.dumps({"issues": {"primary": "redmine", "redmine": {"branch_prefix": "feature/"}}}))
    ours, human = {"body": "Issue: redmine#7\n\n要約"}, {"body": None}
    rows = [
        {**_row(11, "feature/7-add-x"), **ours},
        {**_row(12, "feature/7-add-x-for-qa"), **ours},
        {**_row(13, "feature/8-by-hand"), **human},
        {**_row(14, "feature/x"), **ours},
        _row(15, "run/9"),  # 前のバージョンの名前
    ]
    assert open_pulls.run_pulls(rows, REPO, tmp_path) == [{"pr": 11, "issue": 7}, {"pr": 15, "issue": 9}]


def test_外の口は_GitHub_の開いている_PR_とリポジトリの設定の上限を読む(monkeypatch: pytest.MonkeyPatch) -> None:
    class Hub:
        repo = REPO

        def pages(self, path: str, query: Any = None) -> list[dict[str, Any]]:
            assert (path, query) == (f"/repos/{REPO}/pulls", {"state": "open"})
            return [_row(21, "run/7"), _row(22, "run/8", draft=True, labels=("ndf: drafted",))]

    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: Hub())
    monkeypatch.setattr(world, "limits", lambda main: {"open_pulls": 3})
    monkeypatch.setattr(world, "issue_facts", lambda main, numbers: [{"issue": n, "title": "t", "closed": False} for n in numbers])
    assert world.open_pulls(MAIN) == {"limit": 3, "pulls": [{"pr": 21, "issue": 7}], "skipped": []}


def test_閉じた_Issue_の_PR_は上限に数えず_理由と一緒に残す(monkeypatch: pytest.MonkeyPatch) -> None:
    class Hub:
        repo = REPO

        def pages(self, path: str, query: Any = None) -> list[dict[str, Any]]:
            return [_row(21, "run/7"), _row(23, "run/9")]

    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: Hub())
    monkeypatch.setattr(world, "limits", lambda main: {"open_pulls": 3})
    monkeypatch.setattr(world, "issue_facts", lambda main, numbers: [{"issue": n, "title": "t", "closed": n == 9} for n in numbers])
    got = world.open_pulls(MAIN)
    assert got["pulls"] == [{"pr": 21, "issue": 7}]
    assert got["skipped"] == [{"pr": 23, "issue": 9, "why": open_pulls.CLOSED}]
    assert open_pulls.room({open_pulls.KEY: got, "running": []}) == 2


def _read(*issues: int, closed: tuple[int, ...] = ()) -> dict[str, Any]:
    """読んだばかりの開いている PR（PR の番号は Issue の番号 + 100）。"""
    found = {"limit": 6, "pulls": [{"pr": 100 + n, "issue": n} for n in issues if n not in closed]}
    return {**found, "skipped": [{"pr": 100 + n, "issue": n, "why": open_pulls.CLOSED} for n in closed]}


def test_人が止めた実行と着手の条件を待つ_Issue_の_PR_は数えず_流し直したらまた数える() -> None:
    got = open_pulls.sort_out(_read(1, 2, 3, 4, closed=(4,)), running=[3], stopped=[1], waiting=[2])
    assert got["pulls"] == [{"pr": 103, "issue": 3}]
    assert [(p["issue"], p["why"]) for p in got["skipped"]] == [(1, "stopped"), (2, "waiting"), (4, "closed")]
    again = open_pulls.sort_out(_read(1, 2, 3, 4, closed=(4,)), running=[3, 1], stopped=[], waiting=[2])  # 次の周: #1 を流し直した
    assert again["pulls"] == [{"pr": 101, "issue": 1}, {"pr": 103, "issue": 3}]
    assert [(p["issue"], p["why"]) for p in again["skipped"]] == [(2, "waiting"), (4, "closed")]


def test_周は人が止めた実行の_PR_を上限に数えず_空いた分だけ新しい_Issue_を始める(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3]), answer()], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states[2] = ("stopped_by_user", "run", halt.REASON)
    world.open_prs = {"limit": 2, "pulls": [{"pr": 21, "issue": 1}, {"pr": 22, "issue": 2}], "skipped": []}
    state = plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 3)]
    assert state["repos"][MAIN]["open_pulls"]["skipped"] == [{"pr": 22, "issue": 2, "why": "stopped"}]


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


def _verify_starts(queue: list[int], verifies: list[int], pulls: int, concurrency: int = 4) -> list[tuple[str, int, str]]:
    """確かめの Issue `verifies`（どれも同じ環境）を含むキューから、開いている PR が `pulls` 件（上限 6）のときに始まるもの。"""
    state = {**shape.initial(), "repos": {MAIN: {**_verify_entry(queue, verifies), "open_pulls": _pulls(pulls)}}}
    return starts.plan_starts(state, Fake([], concurrency=concurrency), False)


def test_上限に達していても_確かめの_Issue_はキューの順で始まり_実装の_Issue_は始まらない() -> None:
    assert _verify_starts([1, 201, 2, 202], [201, 202], 6) == [(MAIN, 201, verify_cycle.KIND)]  # 202 は同じ環境が空くのを待つ
    assert _verify_starts([1, 201], [201], 6, concurrency=0) == []  # 確かめもスロットを使う


def test_確かめの_Issue_は上限までの残りに数えず_先に並んでいても始められる実装の_Issue_は減らない() -> None:
    verify, first, second = (MAIN, 201, verify_cycle.KIND), (MAIN, 1, "start"), (MAIN, 2, "start")
    assert _verify_starts([201, 202, 1, 2, 3], [201, 202], 4) == [verify, first, second]
    assert _verify_starts([1, 201, 2, 3], [201], 4) == [first, verify, second]  # キューの順は崩さない
    assert _verify_starts([201, 1, 2], [201], 4, concurrency=2) == [verify, first]  # 確かめが使うスロットの分は減る


def test_確かめで通らなかった行の直しは新しい_Issue_として起票され_その実装は上限に従う() -> None:
    issues = Issues({101: _body(RESTART)})
    row, failed = (
        {"issue": 101, "text": RESTART},
        {"result": verify_results.FAILED, "how": "", "evidence": "再開しない", "reason": "続きが消えた"},
    )
    written = verify_results.apply_result(issues, row, failed, CONTEXT)
    fix = filed.filed_number(written["filed"])
    assert fix is not None and fix not in (101, 201)
    world = Verifying()
    world.results[201] = {"state": "finished", "results": [{**row, **written}], "retry_at": None}
    entry = _verify_entry([], [201])
    entry[shape.VERIFY]["runs"][0]["state"] = shape.RUNNING
    state = {**shape.initial(), "repos": {MAIN: entry}}
    verify_cycle.observe_verify(world, MAIN, entry)
    filed.put_filed(world, state, MAIN, entry)
    assert fix in entry[shape.INSIDE]  # 判断が待機へ入れられる
    entry["queue"] = [fix]
    for pulls, begun in ((6, []), (5, [(MAIN, fix, "start")])):
        entry["open_pulls"] = _pulls(pulls)
        assert starts.plan_starts(state, world, False) == begun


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


def test_status_は上限に達していても_確かめの_Issue_の待つ理由に上限を出さない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    got = _items(tmp_path, monkeypatch, **{**_verify_entry([1, 201], [201]), "open_pulls": _pulls(6)})
    waits = {i["name"]: [w["kind"] for w in i["waits"]] for i in got["items"] if i["result"] == "queued"}
    assert waits == {"#1": ["open_pulls"], "#201": ["slot"]}


def test_status_は上限に数えなかった_PR_と理由を出す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    found = open_pulls.sort_out(_read(1, 2, 4, closed=(4,)), running=[], stopped=[1], waiting=[2])
    got = _items(tmp_path, monkeypatch, open_pulls=found)
    assert got["metrics"]["repos"][0]["open_pulls"]["skipped"] == found["skipped"]
    for pr, why in (("#101", "人が ndf run --stop で止めた"), ("#102", "着手の条件を待つ"), ("#104", "Issue が閉じている")):
        assert pr in got["summary"] and why in got["summary"]


def test_計画の番号の名前は_チケットを_R_つきで_計画で流す_PR_と管理先の記録が無いときを番号だけで書く() -> None:
    entry = {**shape.new_entry(), open_pulls.PLANNED: [{"pr": 70, "why": "人の PR"}]}
    assert [shape.issue_name(entry, n) for n in (7, 70)] == ["#7", "#70"]
    assert [shape.issue_name({**entry, shape.TRACKER: "redmine"}, n) for n in (7, 70)] == ["#R7", "#70"]
