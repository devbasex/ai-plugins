"""流し直した `ndf run` の止まっていた長さは、前の実行の記録の時刻と、計画がその `ndf run` を起動した時刻の新しい方から数える（#6756）。

前の記録が `queue.stall` より古い Issue を流し直しても、起動の直後に固まっていると読んで終わらせない。起動から `queue.stall` を過ぎても
工程を 1 つも記録しなければ、今までどおり固まっているとみなす（#6424）。"""

from __future__ import annotations

import json
import socket
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import release_run, run_progress
from ndf.domains.queue import world as world_mod
from ndf.domains.queue.shape import STALLED
from ndf.domains.run import flow, report

from .test_queue_lost_run import _dead_pid, _running, _states

MAIN = "/repo"
NOW = datetime(2026, 12, 21, 4, 41, tzinfo=timezone.utc)
# 機械が止まる前に前の実行が最後に書いた時刻（86 分前）
OLD = NOW - timedelta(minutes=86)


def _lost_row() -> dict[str, Any]:
    """記録を進めるプロセスが落ちた（`lost`）、工程 merge の行。"""
    return {"name": "#1568", "result": report.LOST, "step": "merge", "updated_at": OLD.isoformat()}


def _stall() -> timedelta:
    return timedelta(seconds=run_progress.limits.seconds(run_progress.STALL))


def test_流し直した直後は_前の記録が上限より古くても固まっていると読まない() -> None:
    assert run_progress.stalled_reason(_lost_row(), NOW, alive=True, started=NOW - timedelta(minutes=1)) is None
    assert run_progress.stalled_reason(_lost_row(), NOW, alive=True, started=NOW - _stall() + timedelta(seconds=1)) is None


def test_起動から上限を過ぎても工程を記録しなければ_起動した時刻から数えて固まっているとする() -> None:
    started = NOW - _stall() - timedelta(minutes=1)
    got = run_progress.stalled_reason(_lost_row(), NOW, alive=True, started=started)
    assert got is not None and got.startswith("固まっている") and started.isoformat() in got
    assert run_progress.stalled_reason(_lost_row(), NOW, alive=True) is not None  # 起動した時刻が分からなければ記録の時刻から数える


def test_記録が起動した時刻より新しければ_記録の時刻から数える() -> None:
    row = {**_lost_row(), "result": flow.RUNNING, "updated_at": (NOW - _stall() - timedelta(minutes=1)).isoformat()}
    got = run_progress.stalled_reason(row, NOW, alive=True, started=OLD)
    assert got is not None and row["updated_at"] in got


@pytest.fixture
def live_pid() -> Any:
    """計画が起動した `ndf run` に見立てる、動いているプロセスの pid。"""
    child = subprocess.Popen(["sleep", "30"])
    yield child.pid
    child.kill()
    child.wait()


def _old_lost(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> world_mod.World:
    """前の実行が 86 分前に記録を残して落ちた #1568 を読む、起動し直した計画（起動したプロセスを手元に持たない）。"""
    row = {
        **_running(1568, _dead_pid(), socket.gethostname()),
        "updated_at": (datetime.now(timezone.utc) - timedelta(minutes=86)).isoformat(),
    }
    return _states(tmp_path, monkeypatch, [row])


def test_計画が起動し直しても_起動の記録から数えて流し直した直後の_ndf_run_を止まりとしない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, live_pid: int
) -> None:
    release_run.note_started(tmp_path, live_pid, release_run.run_mark(1568))
    assert _old_lost(tmp_path, monkeypatch).run_states(MAIN, [1568]) == {1568: (flow.RUNNING, None, None)}


def test_起動した時刻の無い前の記録は_プロセスの開始の時刻から数える(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, live_pid: int
) -> None:
    release_run.note_started(tmp_path, live_pid, release_run.run_mark(1568))
    path = tmp_path / release_run.run_mark(1568)
    path.write_text(json.dumps({k: v for k, v in json.loads(path.read_text()).items() if k != "at"}))
    assert _old_lost(tmp_path, monkeypatch).run_states(MAIN, [1568]) == {1568: (flow.RUNNING, None, None)}


def test_計画が起動し直しても_起動から上限を過ぎて進まない_ndf_run_は止まりとする(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, live_pid: int
) -> None:
    release_run.note_started(tmp_path, live_pid, release_run.run_mark(1568))
    path = tmp_path / release_run.run_mark(1568)
    late = (datetime.now(timezone.utc) - _stall() - timedelta(minutes=1)).isoformat()
    path.write_text(json.dumps({**json.loads(path.read_text()), "at": late}))
    (state, step, reason) = _old_lost(tmp_path, monkeypatch).run_states(MAIN, [1568])[1568]
    assert (state, step) == (STALLED, "merge") and late in reason
