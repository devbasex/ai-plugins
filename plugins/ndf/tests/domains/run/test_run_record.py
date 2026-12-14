"""`ndf run` の記録（耐久ワークフロー。`record`）: 落ちても同じコマンドで続きから進み、混んでいても読み出しは止まらない（#5858）。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from ndf.domains.run import children, flow, outcome, record

from .test_run import Fake, drive


def test_工程の途中で落ちても_同じコマンドで済んだ工程を繰り返さずに続きから進む(repo: Path) -> None:
    import multiprocessing
    import signal

    class Killed(Fake):
        def merge(self, pr: int, head: str, checks: object, seconds: float, interval: float, method: object = None) -> None:
            os.kill(os.getpid(), signal.SIGKILL)  # マージの工程の途中でプロセスが落ちる

    child = multiprocessing.get_context("fork").Process(target=drive, args=(repo, Killed(repo)))
    child.start()
    child.join(60)
    assert child.exitcode == -signal.SIGKILL
    left = record.read(repo / ".ndf/run", 7)
    assert (left["status"], left["step"]) == ("running", "merge")  # 落ちた所が記録に残っている
    assert children.sweep_scratch(repo / ".ndf/run") == []  # 落ちたプロセスの一時領域を残さない
    again = Fake(repo)
    data = drive(repo, again)
    assert (data["status"], again.calls) == ("done", ["merge", "close"])  # 実装・検査・PR は繰り返さない
    assert [t["step"] for t in data["times"]] == ["prepare", "build", "docs", "check", "pr", "approve_merge", "merge", "deploy", "close"]
    assert record._latest_runs(repo / ".ndf/run", [7])[7].workflow_id == f"{record.PREFIX}7-1"  # 落ちた実行を同じ ID で流し直した


def test_記録の_DB_が混んでいても_report_と_status_と状態の読み出しは止まらない(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import sqlite3
    import time

    from ndf.domains.run import cli as run_cli

    assert drive(repo, Fake(repo))["status"] == "done"
    record.stop_dbos()
    busy = sqlite3.connect(repo / ".ndf/run" / record.FILE, isolation_level=None)
    busy.execute("BEGIN EXCLUSIVE")  # ほかのプロセスが書き込みの排他を持ったまま
    busy.execute("UPDATE workflow_status SET updated_at = updated_at")
    try:
        monkeypatch.chdir(repo)
        began = time.monotonic()
        assert run_cli.main(["--report"]) == 0
        reported = capsys.readouterr().out.strip().splitlines()[-1]
        assert run_cli.main(["--status"]) == 0
        state = outcome.job_item(flow.Job.open(7, repo / ".ndf/run", repo, Fake(repo)))
        assert time.monotonic() - began < 5  # 書き手を待たない（SQLite の待ちの上限は 5 秒・DBOS は 30 秒）
    finally:
        busy.rollback()
        busy.close()
    out = json.loads(reported)
    assert (out["status"], out["items"][0]["name"], out["items"][0]["pr"]) == ("ok", "#7", 70)
    progress = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert [(i["name"], i["result"], i["pr"]) for i in progress["items"]] == [("#7", "done", 70)]
    assert (state["result"], state["pr"]) == ("done", 70)
    assert record._opened is None  # 読むだけでは DBOS を起動しない
