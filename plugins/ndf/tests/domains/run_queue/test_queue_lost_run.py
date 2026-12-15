"""`ndf queue` は、running の記録を進めるプロセスが無い（落ちた・コンテナを作り直した）`ndf run` を、見張りの時間を待たずに
止まり（`lost`）として読み、次の周で止まった工程から続きを実行する（#6151）。"""

from __future__ import annotations

import os
import socket
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ndf import process_start
from ndf.domains.queue import plan
from ndf.domains.queue import world as world_mod
from ndf.domains.run import record, report

from .test_queue_plan import MAIN, Fake, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture(autouse=True)
def _quick_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    real = plan.limits.value
    monkeypatch.setattr(plan.limits, "value", lambda name, key: 0.05 if name == plan.LIMIT else real(name, key))


def _running(issue: int, pid: int, host: str) -> dict[str, Any]:
    """工程 merge を進めている記録。最後の更新は今で、見張りの上限（`queue.stall`）には当たらない。"""
    return {
        "issue": issue, "status": "running", "step": "merge", "reason": None, "usd": 0, "times": [], "updated_at": record.now(),
        "pid": pid, "pid_start": process_start.recorded_start(pid), "host": host,
    }  # fmt: skip


def _dead_pid() -> int:
    done = subprocess.Popen(["true"])
    done.wait()
    return done.pid


def _states(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]]) -> world_mod.World:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world_mod.report, "issue_records", lambda folder, numbers: [r for r in rows if r["issue"] in numbers])
    return world


def test_プロセスの無い_running_の記録は次の周で止まりとして扱い_止まった工程から続きを実行する(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [_running(4, _dead_pid(), socket.gethostname()), _running(5, os.getpid(), socket.gethostname())]
    real = _states(tmp_path, monkeypatch, rows)
    assert real.run_states(MAIN, [4, 5]) == {4: (report.LOST, "merge", None), 5: ("running", "merge", None)}
    world = Fake([answer(queue=[4, 5])], concurrency=5)
    plan.turn(tmp_path, world, [MAIN])
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 4), ("launch", 5)]
    world.calls.clear()
    monkeypatch.setattr(world, "run_states", real.run_states)  # 計画のプロセスが入れ替わり、記録だけが残った
    state = plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 4)]  # 動いている 5 は実行し直さない
    assert sorted(state["repos"][MAIN]["running"]) == [4, 5]


@pytest.fixture
def live_pid() -> Any:
    """このホストで動いている、このプロセスでないプロセスの pid。"""
    child = subprocess.Popen(["sleep", "30"])
    yield child.pid
    child.kill()
    child.wait()


def test_別のホストの記録は_同じ番号のプロセスがこのホストで動いていても落ちたとみなす(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, live_pid: int
) -> None:
    # コンテナを作り直した前のホストの記録。pid と開始時刻は、このホストで動いているプロセスのものと同じにする
    rows = [_running(4, live_pid, "daa2909ab3a8"), _running(5, _dead_pid(), "daa2909ab3a8")]
    world = _states(tmp_path, monkeypatch, rows)
    assert world.run_states(MAIN, [4, 5]) == {4: (report.LOST, "merge", None), 5: (report.LOST, "merge", None)}
    assert not any(report.busy_elsewhere(r) for r in rows)  # 同じ Issue を流し直してよい
    assert report.busy_elsewhere(_running(4, live_pid, socket.gethostname()))  # このホストの同じ記録なら動いている
