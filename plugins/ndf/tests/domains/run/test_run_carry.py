"""`ndf supervisor --export`・`--import`（`queue.carry`）: 記録を 1 ファイルへ書き出し、別の PC で読み戻して続ける（#7123）。

計画と確かめの記録は `run_queue/test_queue_carry.py` が確かめる。"""

from __future__ import annotations

import multiprocessing
import os
import shutil
import signal
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from carried_records import move, rows, run_supervisor
from ndf.domains.run import flow, record

from .test_run import Fake, _with_phase, approved_at, drive, run_with_mode


@pytest.fixture
def carried(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """打った所を `repo` にし、書き出し先のファイルを返す。"""
    monkeypatch.chdir(repo)
    return tmp_path / "carried.sqlite"


def _killed(repo: Path, number: int) -> None:
    """マージの工程の途中でプロセスが落ちた実行を残す。"""

    class Killed(Fake):
        def merge(self, *_args: Any, **_named: Any) -> None:
            os.kill(os.getpid(), signal.SIGKILL)

    child = multiprocessing.get_context("fork").Process(target=drive, args=(repo, Killed(repo), number))
    child.start()
    child.join(60)
    assert child.exitcode == -signal.SIGKILL


def test_途中と止まりの実行は読み戻した先で済んだ工程を繰り返さずに続き_済んだ_Issue_は流し直さない(
    repo: Path, carried: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _killed(repo, 7)
    stopped = Fake(repo)
    stopped.failing = 99
    assert drive(repo, stopped, 8)["status"] == "stopped"
    assert drive(repo, stopped, 8)["status"] == "stopped"  # 2 回目の実行（前の回は運ばない）
    assert drive(repo, Fake(repo), 9)["status"] == "done"
    finished = record.read(repo / ".ndf/run", 9)

    got = move(repo, carried, capsys)

    assert [(r["record"], r.get("continuing")) for r in got["metrics"]["records"]] == [("run", [7, 8])]
    folder = repo / ".ndf/run"
    assert sorted(r.workflow_id for r in record._latest_runs(folder).values()) == ["run-issue-7-1", "run-issue-8-2"]
    assert len(rows(folder / record.FILE)) == 2
    assert record.read(folder, 9) == finished
    again = Fake(repo)
    assert (drive(repo, again, 7)["status"], again.calls) == ("done", ["merge", "close"])
    again = Fake(repo)
    assert drive(repo, again, 8)["status"] == "done"
    assert again.calls[0] == "check"  # 止まった検査の工程から。実装の AI は呼ばない
    again = Fake(repo)
    assert (run_with_mode(repo, again, 9)["status"], again.calls) == ("done", [])


def test_承認待ちの実行は読み戻した先で承認すると続く(repo: Path, carried: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    assert run_with_mode(repo, outside)["status"] == "waiting"
    move(repo, carried, capsys)
    again = Fake(repo)
    data = approved_at(repo, again, "approve_merge")
    assert (data["status"], again.calls) == ("done", ["merge", "close"])


def test_書いたファイルと中の記録は_integrity_check_に通る(
    repo: Path, carried: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    drive(repo, Fake(repo))
    record.stop_dbos()
    assert run_supervisor(capsys, "--export", str(carried))["status"] == "ok"
    with closing(sqlite3.connect(carried)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        ((data,),) = conn.execute("SELECT data FROM ndf_records").fetchall()
    inner = tmp_path / "inner.sqlite"
    inner.write_bytes(data)
    with closing(sqlite3.connect(inner)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert [p.name for p in carried.parent.glob(".ndf-export-*")] == []


def test_読むだけの場所の記録も書き出せる(repo: Path, carried: Path, capsys: pytest.CaptureFixture[str]) -> None:
    drive(repo, Fake(repo))
    record.stop_dbos()
    folder = repo / ".ndf/run"
    for made in folder.glob(f"{record.FILE}-*"):
        made.unlink()
    folder.chmod(0o555)
    try:
        got = run_supervisor(capsys, "--export", str(carried))
    finally:
        folder.chmod(0o755)
    assert [r["record"] for r in got["metrics"]["records"]] == ["run"]


def test_既にある記録は上書きせずに断り_同じ中身ならもう一度打てる(repo: Path, carried: Path, capsys: pytest.CaptureFixture[str]) -> None:
    drive(repo, Fake(repo))
    move(repo, carried, capsys)
    assert run_supervisor(capsys, "--import", str(carried))["status"] == "ok"
    drive(repo, Fake(repo), 8)  # 読み戻した先で進んだ
    record.stop_dbos()
    got = run_supervisor(capsys, "--import", str(carried))
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert sorted(record.read_all(repo / ".ndf/run")) == [7, 8]


def test_同じパスにリポジトリが無ければ_1_つも置かずに断る(
    repo: Path, carried: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    other = tmp_path / "other"
    shutil.copytree(repo, other)
    for main in (repo, other):
        drive(main, Fake(main))
    record.stop_dbos()
    assert run_supervisor(capsys, "--export", str(carried), "--repo", str(other))["status"] == "ok"
    shutil.rmtree(repo / ".ndf/run")
    shutil.rmtree(other)
    got = run_supervisor(capsys, "--import", str(carried))
    assert got["status"] == "stopped" and str(other) in got["summary"]
    assert not (repo / ".ndf/run" / record.FILE).exists()


def test_計画に無いリポジトリは_repo_で足せる(repo: Path, carried: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    other = tmp_path / "other"
    shutil.copytree(repo, other)
    drive(other, Fake(other))
    record.stop_dbos()
    assert run_supervisor(capsys, "--export", str(carried))["metrics"]["records"] == []
    got = run_supervisor(capsys, "--export", str(carried), "--repo", str(other))
    assert [(r["record"], r["repo"]) for r in got["metrics"]["records"]] == [("run", str(other))]
    assert flow.DONE == record.read(other / ".ndf/run", 7)["status"]  # type: ignore[index]
