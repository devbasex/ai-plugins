"""pid と開始時刻の記録から、同じプロセスが動いているかを判定する（#6006）。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psutil
import pytest

from ndf import process_start
from ndf.core.json_files import write_json
from ndf.domains.queue import cli as queue_cli
from ndf.domains.relay import account_choice, account_lease, account_login, account_registry
from ndf.domains.run import flow, report, scratch

linux = pytest.mark.skipif(not Path("/proc/self").exists(), reason="/proc が無い")
HOST = socket.gethostname()


@pytest.fixture
def child() -> Iterator[int]:
    """動いている別のプロセスの pid。"""
    proc = subprocess.Popen(["sleep", "60"])
    yield proc.pid
    proc.kill()
    proc.wait()


def _shift_clock(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    """時計の補正で `/proc/stat` の `btime` が `seconds` 秒動いた状態にする。"""
    real = psutil.Process.create_time
    monkeypatch.setattr(psutil.Process, "create_time", lambda self: real(self) + seconds)


def _reused(start: str) -> str:
    """同じ pid を前に使っていた、別の clock tick に始まったプロセスの開始時刻。"""
    boot, ticks = start.rsplit(".", 1)
    return f"{boot}.{int(ticks) - 1}"


def _judged(tmp_path: Path, pid: int, start: Any) -> dict[str, bool]:
    """`pid` と `start` の記録を、生存を比べる所のそれぞれに読ませた判定。"""
    run = {"status": flow.RUNNING, "pid": pid, "pid_start": start, "host": HOST, "issue": 1, "times": []}
    run |= {k: flow.first_record(1)[k] for k in flow.SPENT}
    write_json(tmp_path / queue_cli.runner.RUNNER, {"pid": pid, "pid_start": start, "host": HOST})
    area = {"path": str(tmp_path / f"{scratch.PREFIX}1-x"), "issue": 1, "pid": pid, "start": start, "host": HOST}
    write_json(tmp_path / scratch.FOLDER / f"{scratch.PREFIX}1-x.json", area)
    lease = account_registry.lease_dir(tmp_path, "work1")
    lease.mkdir(parents=True, exist_ok=True)
    (lease / "l1.json").write_text(json.dumps({"owner": {"pid": pid, "start": start}, "child": None}), encoding="utf-8")
    pending = account_registry.pending_dir(tmp_path, "work1")
    pending.mkdir(parents=True, exist_ok=True)
    row = {"pid": pid, "pid_start": start, "expires": 2.0, "expires_at": "期限"}
    (pending / account_login.PENDING_FILE).write_text(json.dumps(row), encoding="utf-8")
    stem = f"{pid}-{start if isinstance(start, str) else f'{start:.2f}'}-{'0' * 16}"
    return {
        "run": report.status_row(run)["result"] == flow.RUNNING,
        "queue": queue_cli.runner.live_runner(tmp_path) is not None,
        "scratch": scratch.abandoned(tmp_path) == [],
        "lease": account_lease.in_use(tmp_path, "work1"),
        "login": account_login.waiting_until(tmp_path, "work1", 1.0) is not None,
        "choice": not account_choice._owner_ended(stem),
    }


@linux
@pytest.mark.parametrize("seconds", [2.0, -2.0, 1e6])
def test_時計が補正されても動いているプロセスを生きていると判定する(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, child: int, seconds: float
) -> None:
    start = process_start.recorded_start(child)
    _shift_clock(monkeypatch, seconds)
    assert process_start.recorded_start(child) == start and process_start.still_running(child, start) is True
    judged = _judged(tmp_path, child, start)
    assert all(judged.values()), judged


@linux
def test_pid_が使い回されたら別のプロセスと判定する(tmp_path: Path, child: int) -> None:
    start = process_start.recorded_start(child)
    assert isinstance(start, str)
    assert process_start.still_running(child, _reused(start)) is False
    other_boot = f"00000000-0000-0000-0000-000000000000.{start.rsplit('.', 1)[1]}"  # OS を起動し直した後の、同じ clock tick
    assert process_start.still_running(child, other_boot) is False
    judged = _judged(tmp_path, child, _reused(start))
    assert not any(judged.values()), judged


def test_前の形の記録は時計の補正で違っても落ちたと言い切らない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, child: int) -> None:
    before = process_start.wall_start(psutil.Process(child))
    assert process_start.still_running(child, before) is True
    _shift_clock(monkeypatch, 2.0)
    assert process_start.still_running(child, before) is None
    judged = _judged(tmp_path, child, before)
    assert all(judged.values()), judged


def test_前の形の記録でも_補正とみなせないほど違えば別のプロセスと判定する(tmp_path: Path, child: int) -> None:
    before = round(process_start.wall_start(psutil.Process(child)) - process_start.CLOCK_SHIFT - 10, 2)
    assert process_start.still_running(child, before) is False
    judged = _judged(tmp_path, child, before)
    assert not any(judged.values()), judged


def test_終わったプロセスと開始時刻の無い記録は動いていない() -> None:
    proc = subprocess.Popen(["sleep", "60"])
    exact, wall = process_start.recorded_start(proc.pid), process_start.wall_start(psutil.Process(proc.pid))
    proc.kill()
    os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOWAIT)  # 回収する前（ゾンビ）
    assert [process_start.still_running(proc.pid, s) for s in (exact, wall)] == [False, False]
    proc.wait()
    assert [process_start.still_running(proc.pid, s) for s in (exact, wall)] == [False, False]
    assert process_start.recorded_start(proc.pid) is None
    assert process_start.still_running(os.getpid(), None) is False


def test_確かめられないログインのプロセスへはシグナルを送らない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, child: int) -> None:
    before = process_start.wall_start(psutil.Process(child))
    _judged(tmp_path, child, before)  # 途中の記録を置く
    _shift_clock(monkeypatch, 2.0)
    sent: list[int] = []
    monkeypatch.setattr(account_login.os, "killpg", lambda pid, _sig: sent.append(pid))
    monkeypatch.setattr(account_login.account_files, "keeps_in_keychain", lambda: False)
    account_login.discard_pending(tmp_path, "work1")
    assert sent == [] and not account_registry.pending_dir(tmp_path, "work1").exists()


def test_proc_の無い_OS_では時刻を記録する(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, child: int) -> None:
    monkeypatch.setattr(process_start, "_PROC", tmp_path / "no-proc")
    start = process_start.recorded_start(child)
    assert isinstance(start, float) and process_start.still_running(child, start) is True
