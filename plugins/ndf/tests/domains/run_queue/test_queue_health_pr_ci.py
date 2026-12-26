"""健全さの見張りの見るもののうち、PR の CI の全体の時間と、テストの件数の増え方（#7202）。GitHub の応答は偽物にし、AI は呼ばない。"""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Iterator, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import health, health_test_growth, pr_ci, shape, watch_health

from .test_queue_health import MAIN, Watching, _clone, _observe  # noqa: F401 fixture も持ち込む
from .test_queue_health_runs import _no_ai  # noqa: F401 AI を呼んだら落とす fixture も持ち込む

TIME, GROWTH = "pr-ci-time", "test-growth"
START = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _at(minutes: float) -> str:
    return (START + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


class Hub:
    """PR の CI の実行・ジョブ・成果物を覚える GitHub。"""

    repo = "o/r"

    def __init__(self) -> None:
        self.runs: list[dict[str, Any]] = []
        self.jobs: dict[int, list[dict[str, Any]]] = {}
        self.zips: dict[int, bytes] = {}

    def add(
        self, commit: str, minutes: float, start: float = 0, workflow: str = "CI", tests: Optional[dict[str, float]] = None, **more: Any
    ) -> None:
        """`start` 分に始まり `minutes` 分かかった実行を足す。後から足した実行ほど新しい。"""
        number = len(self.runs) + 1
        run = {"id": number, "workflow_id": workflow, "name": workflow, "head_sha": commit, "created_at": _at(start)}
        self.runs.insert(0, {**run, "conclusion": "success", "run_attempt": 1, **more})
        ran = {"conclusion": "success", "started_at": _at(start), "completed_at": _at(start + minutes)}
        skipped = {"name": "省いた", "conclusion": "skipped", "started_at": _at(start), "completed_at": _at(start), "steps": []}
        self.jobs[number] = [{"name": "unit", **ran, "steps": [{"name": "流す", **ran}]}, skipped]
        if tests is not None:
            cases = "".join(f'<testcase classname="t" name="{name}" time="{took}"/>' for name, took in tests.items())
            packed = io.BytesIO()
            with zipfile.ZipFile(packed, "w") as z:
                z.writestr("a.xml", f"<testsuites><testsuite>{cases}</testsuite></testsuites>")
            self.zips[number] = packed.getvalue()

    def rest(self, _method: str, path: str) -> dict[str, Any]:
        assert "/actions/runs?event=pull_request&" in path
        return {"workflow_runs": self.runs}

    def run_jobs(self, run_id: int) -> list[dict[str, Any]]:
        return self.jobs[run_id]

    def run_artifacts(self, run_id: int) -> list[dict[str, Any]]:
        return [{"id": run_id, "name": "junit-1", "size_in_bytes": 1, "expired": False}] if run_id in self.zips else []

    def artifact_zip(self, artifact_id: int) -> bytes:
        return self.zips[artifact_id]


@pytest.fixture(name="hub")
def _hub(clone: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Hub]:
    hub = Hub()
    git_sandbox.sh(clone, "remote", "add", "origin", "https://github.com/o/r.git")
    monkeypatch.setattr(pr_ci.github, "client", lambda: None)
    monkeypatch.setattr(pr_ci.github, "GitHub", lambda _repo, _client: hub)
    pr_ci.read_pr_ci.cache_clear()
    yield hub
    pr_ci.read_pr_ci.cache_clear()


def _measure(
    place: Path, name: str, chosen: Optional[dict[str, Any]] = None, junit: bool = True, log: Sequence[dict[str, Any]] = ()
) -> dict[str, Any]:
    test = {"test": {"ci": {"junit_artifacts": "junit-*"}, "suites": []}} if junit else {}
    others = {i: {"enabled": False} for i in health.health_items() if i != name}
    project = {"version": 1, **test, "workflow": {"health": {"items": {**others, name: chosen or {}}}}}
    (place / ".ndf/project.json").write_text(json.dumps(project))
    git_sandbox.sh(place, "commit", "-qam", "設定", "--allow-empty", identity=True)
    pr_ci.read_pr_ci.cache_clear()
    got = health.measure_all(place, {health.KEY: {**watch_health.EMPTY, "items": {name: {"log": log}}}})["metrics"][health.KEY]
    [row] = got["rows"]
    assert row["error"] is None
    return dict(row)


def _counted(days: float, count: int) -> dict[str, Any]:
    at = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    return {"at": at, "value": None, "over": False, "parts": {health_test_growth.COUNT: count}}


# --- PR の CI の全体の時間 -----------------------------------------------------------


def test_始まってからすべて終わるまでを_成功した直近の数回の中央値で測る(clone: Path, hub: Hub) -> None:
    hub.add("c0", 100)  # 直近の 5 回より前
    for n, minutes in enumerate((9, 5, 7, 30, 6), start=1):
        hub.add(f"c{n}", 2, workflow="lint")
        hub.add(f"c{n}", minutes - 1, start=1)  # 後から始まったワークフローの終わりまで
    row = _measure(clone, TIME)
    assert row["value"] == 7 and row["parts"] == {"ジョブ CI / unit（分）": 6, "ジョブ lint / unit（分）": 2}


@pytest.mark.parametrize(
    "more", [{"conclusion": "failure"}, {"conclusion": None}, {"run_attempt": 2}], ids=["落ちた", "終わっていない", "流し直した"]
)
def test_成功していない回と流し直した回は数えない(clone: Path, hub: Hub, more: dict[str, Any]) -> None:
    hub.add("good", 5)
    hub.add("bad", 50, **more)
    assert _measure(clone, TIME)["value"] == 5


def test_終わった後に別の出来事で起動した実行は時間に入れない(clone: Path, hub: Hub) -> None:
    hub.add("c", 5)
    hub.add("c", 5, start=600)  # 同じワークフローの起動し直し
    hub.add("c", 1, start=700, workflow="ラベル")
    assert _measure(clone, TIME)["value"] == 5


def test_目標を超えたら_ジョブと手順と遅いテストを添えて_1_件だけ起票し_開いている間は数値を足す(clone: Path, hub: Hub) -> None:
    hub.add("c", 8, tests={"slow": 90, "fast": 1})
    world, entry = Watching(_measure(clone, TIME, {"target": 7})), shape.new_entry()
    assert len(_observe(world, entry)) == 1 and _observe(world, entry) == []
    [(title, body, _labels)] = world.filed
    assert title.startswith(watch_health.TITLE_HEAD)
    for part in ("8.0 分", "7.0 分", "ジョブ CI / unit", "手順 CI / unit / 流す: 8.0 分", "遅いテスト `t::slow`: 90.0 秒"):
        assert part in body
    assert [n for n, _ in world.comments] == [901] and "前の値 8.0 分" in world.comments[0][1]


@pytest.mark.parametrize("chosen", [{}, {"threshold": 1}])
def test_目標を設定していなければ_時間を記録するだけで起票しない(clone: Path, hub: Hub, chosen: dict[str, Any]) -> None:
    hub.add("c", 500, tests={"slow": 9000})
    world, entry = Watching(_measure(clone, TIME, chosen)), shape.new_entry()
    _observe(world, entry)
    assert _observe(world, entry) == [] and world.filed == []
    assert [seen["value"] for seen in entry[health.KEY]["items"][TIME]["log"]] == [500, 500]
    assert "500.0 分（前の値 500.0 分・目標 —" in entry[health.KEY]["said"]


def test_起票した後に目標の設定を消しても_良くなったとはみなさない() -> None:
    row = {
        "id": TIME,
        "item": TIME,
        "label": None,
        "bounds": [7, 7],
        "evidence": [],
        "parts": {},
        "broken": None,
        "fixed": None,
        "error": None,
        "value": 8,
        "over": True,
    }
    world, entry = Watching(row), shape.new_entry()
    _observe(world, entry)
    world.row = {**row, "bounds": [None, None], "over": False}
    _observe(world, entry)
    assert watch_health.NO_TARGET in world.comments[0][1]
    world.closed.add(901)
    _observe(world, entry)
    closed = datetime.now(timezone.utc) - timedelta(days=8)
    entry[health.KEY]["items"][TIME]["closed"] = closed.isoformat()
    _observe(world, entry)
    assert "良くなっていない" in world.comments[-1][1] and watch_health.NO_TARGET in world.comments[-1][1]


def test_成功した_PR_の_CI_が無ければ_理由を残す(clone: Path, hub: Hub) -> None:
    hub.add("c", 5, conclusion="failure")
    row = _measure(clone, TIME, {"target": 1})
    assert (row["value"], row["over"]) == (None, False) and "成功した回が無い" in row["evidence"][0]


# --- テストの件数 -----------------------------------------------------------------


@pytest.mark.parametrize(("chosen", "over"), [({}, True), ({"threshold": 25}, False), ({"threshold": 24}, True), ({"target": 40}, False)])
def test_約_30_日前から増えた割合が_設定した値を超えたときだけ超えたとする(
    clone: Path, hub: Hub, chosen: dict[str, Any], over: bool
) -> None:
    hub.add("c", 5, tests={f"n{n}": n for n in range(10)})
    row = _measure(clone, GROWTH, chosen, log=[_counted(35, 1), _counted(31, 8), _counted(1, 10)])
    assert (row["value"], row["over"]) == (25, over)
    assert row["parts"][health_test_growth.COUNT] == 10 and row["parts"]["遅いテスト `t::n9`（秒）"] == 9


@pytest.mark.parametrize("log", [[], [_counted(29, 1)], [_counted(50, 1), _counted(3, 9)]], ids=["初回", "30 日に足りない", "間が空いた"])
def test_約_30_日前の記録が無ければ_件数を残すだけで起票しない(clone: Path, hub: Hub, log: list[dict[str, Any]]) -> None:
    hub.add("c", 5, tests={"a": 1, "b": 1})
    world, entry = Watching(_measure(clone, GROWTH, log=log)), shape.new_entry()
    assert _observe(world, entry) == [] and world.filed == []
    [seen] = entry[health.KEY]["items"][GROWTH]["log"]
    assert (seen["value"], seen["parts"][health_test_growth.COUNT]) == (None, 2) and "テスト 2 件" in entry[health.KEY]["said"]


def test_毎日の測りの記録は_30_日前と比べられる長さだけ残る(clone: Path, hub: Hub) -> None:
    assert health_test_growth.month_ago([_counted(n + 0.5, n) for n in reversed(range(watch_health.KEPT))], datetime.now(timezone.utc))


def test_テストの件数は_直近の数回のうち最も多く流した回から数える(clone: Path, hub: Hub) -> None:
    hub.add("full", 5, tests={"a": 1, "b": 1})
    hub.add("part", 5, tests={"a": 1})
    hub.add("docs", 1)
    assert _measure(clone, GROWTH)["parts"][health_test_growth.COUNT] == 2


@pytest.mark.parametrize(("junit", "why"), [(False, "test.ci.junit_artifacts"), (True, "保存していない")])
def test_JUnit_の成果物が無ければ_CI_の時間だけを測り_テストを測れない理由を残す(clone: Path, hub: Hub, junit: bool, why: str) -> None:
    hub.add("c", 5)
    row = _measure(clone, TIME, {"target": 1}, junit=junit)
    assert (row["value"], row["over"]) == (5, True) and why in row["evidence"][-1] and row["parts"]
    world, entry = Watching(_measure(clone, GROWTH, junit=junit)), shape.new_entry()
    assert _observe(world, entry) == [] and why in entry[health.KEY]["said"]


def test_壊れた成果物は_読めない理由を残す(clone: Path, hub: Hub) -> None:
    hub.add("c", 5, tests={})
    hub.zips[1] = b"broken"
    assert "ZIP を読めない" in _measure(clone, GROWTH)["evidence"][0]


def test_子プロセスの測りは_計画に残した前の記録と比べる(
    clone: Path, hub: Hub, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hub.add("c", 5, tests={"a": 1, "b": 1})
    _measure(clone, GROWTH)
    entry = {health.KEY: {**watch_health.EMPTY, "items": {GROWTH: {"log": [_counted(30.5, 1)]}}}}
    monkeypatch.setattr(queue_cli, "_planned_entry", lambda _folder, _main: entry)
    monkeypatch.chdir(clone)
    assert queue_cli.main([health.OPTION]) == 0
    [row] = json.loads(capsys.readouterr().out.splitlines()[-1])["metrics"][health.KEY]["rows"]
    assert (row["value"], row["over"]) == (100, True)
