"""`ndf supervisor` は、running の記録を進めるプロセスが無い（落ちた・コンテナを作り直した）`ndf run` を、見張りの時間を待たずに
止まり（`lost`）として読み、次の周で止まった工程から続きを実行する（#6151）。"""

from __future__ import annotations

import os
import socket
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ndf import process_start
from ndf.core.json_files import write_json
from ndf.domains.queue import plan, status
from ndf.domains.queue import world as world_mod
from ndf.domains.run import advance, children, flow, record, report
from ndf.domains.run.outside import Outside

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
        **flow.first_record(issue), "issue": issue, "status": "running", "step": "merge", "reason": None, "times": [], "updated_at": record.now(),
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


def test_ほかのマシンの子の記録で始めなかった_Issue_は起動し直さず_止まりと理由が_status_に出る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 作り直す前のコンテナの記録で、マシンの名前を固定していなかった（#6184 の 9 時間の止まり）
    rows = [_running(4, _dead_pid(), "daa2909ab3a8")]
    real = _states(tmp_path, monkeypatch, rows)
    write_json(children.issue_folder(tmp_path, 4) / f"3350648{children.SUFFIX}", {"pid": 3350648, "host": "daa2909ab3a8", "started": 0})
    world = Fake([answer(queue=[4]), answer(queue=[])], concurrency=5)  # 判断は止まりを流し直さない
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    monkeypatch.setattr(world, "run_states", real.run_states)
    plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 4)]  # 落ちた記録なので続きを起動する
    job = flow.Job(4, tmp_path, tmp_path, Outside(tmp_path, "o/r", "Read"), flow.first_record(4))
    assert advance._stop_previous_children([job], tmp_path) == []  # 起動された ndf run は始めずに止まる
    world.calls.clear()
    state = plan.turn(tmp_path, world)  # 前は、この周で落ちた（lost）と読んで続きを起動し直していた
    assert [c for c in world.calls if c[0] == "launch"] == []
    assert [c[1] for c in world.calls if c[0] == "judge"] == [(f"出来事: #4 が止まった（stopped: {job.data['reason']}）",)]
    (stuck,) = state["repos"][MAIN]["stuck"]
    assert (stuck["issue"], stuck["state"]) == (4, flow.STOPPED) and "daa2909ab3a8" in stuck["reason"]
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    (item,) = [i for i in status.state_result("queue", tmp_path, None)["items"] if i.get("name") == "#4"]
    assert item["result"] == "stuck" and "daa2909ab3a8" in item["reason"]
