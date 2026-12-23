"""並行する `ndf run` が記録の DB を共有しても、ほかの Issue の実行を拾わない（#6186）。

別の Issue のプロセスが fork・流し直しを拾うと、本体（`record._bodies`）が無く `KeyError` で `ERROR` になっていた。
"""

from __future__ import annotations

import multiprocessing
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from ndf.core import durable
from ndf.domains.run import record


@dataclass
class Job:
    number: int
    folder: Path
    data: dict[str, Any] = field(default_factory=dict)

    def save(self, **values: Any) -> None:
        self.data.update(values)
        record.write_event(self.data)

    def restore(self, data: dict[str, Any]) -> None:
        self.data = data


def _count(job: Any) -> None:
    job.save(turns=job.data.get("turns", 0) + 1)


def _stolen(folder: Path, number: int, turn: int, data: dict[str, Any]) -> None:
    """本体を持たないプロセスが Issue の実行を流した跡（`KeyError` で `ERROR`）を作る。"""
    with pytest.raises(KeyError):
        durable.start(record.issue_workflow, f"{record.PREFIX}{number}-{turn}", number, data)


def _rows(folder: Path) -> dict[str, tuple[str, str]]:
    with closing(sqlite3.connect(folder / record.FILE)) as conn:
        found = conn.execute("SELECT workflow_uuid, status, executor_id FROM workflow_status").fetchall()
    return {wid: (status, executor) for wid, status, executor in found}


def _other_run(folder: Path, ready: Any, done: Any) -> None:
    """別の Issue の `ndf run`: 記録の DB を開いたまま、親が終えるまで動き続ける。"""
    record.launch_for(folder)
    ready.set()
    done.wait(60)
    record.stop_dbos()


def test_並行する別の_Issue_の_run_は_fork_した実行を拾わず_自分のプロセスが流す(tmp_path: Path) -> None:
    folder = tmp_path / "run"
    ctx = multiprocessing.get_context("fork")
    ready, done = ctx.Event(), ctx.Event()
    other = ctx.Process(target=_other_run, args=(folder, ready, done))
    other.start()  # DBOS を起動する前に分ける（起動した後のスレッドを写さない）
    try:
        assert ready.wait(60)
        mine = [2, 3, 4, 5]
        record.launch_for(folder)
        for n in mine:
            _stolen(folder, n, 1, {"turns": 0})
        for n in mine:
            job = Job(n, folder)
            record.run_turn(job, _count)
            assert (job.data.get("status"), job.data["turns"]) == (None, 1)  # fork で流し直して進んだ
    finally:
        done.set()
        other.join(60)
    rows = _rows(folder)
    for n in mine:
        status, executor = rows[f"{record.PREFIX}{n}-2"]
        assert status == "SUCCESS"
        assert f"-{os.getpid()}-" in executor  # 並行するもう 1 つの run（別のプロセス）ではなく、自分が流した


def test_奪われて_ERROR_になった実行が残る_Issue_は_次の起動で続きから進む(tmp_path: Path) -> None:
    folder = tmp_path / "run"
    first = Job(9, folder)
    record.run_turn(first, _count)
    assert first.data["turns"] == 1
    _stolen(folder, 9, 2, first.data)  # 次の回を別の Issue の run が拾って失敗させた
    record.stop_dbos()
    again = Job(9, folder)  # 次の起動
    record.run_turn(again, _count)
    assert (again.data.get("status"), again.data["turns"]) == (None, 2)  # 前の回の記録から続けた
    assert _rows(folder)[f"{record.PREFIX}9-3"][0] == "SUCCESS"
    assert record.read(folder, 9)["turns"] == 2
