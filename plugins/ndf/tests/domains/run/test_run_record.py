"""`ndf run` の記録（耐久ワークフロー。`record`）: 落ちても同じコマンドで続きから進み、混んでいても読み出しは止まらない（#5858）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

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


def test_落ちた実行の続きを流している間は_status_が_running_で_別のプロセスは同じ_Issue_を流さない(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import multiprocessing
    import signal

    from ndf.domains.run import report, steps

    def run_issue(outside: Fake) -> dict:  # `ndf run 7` と同じエントリポイント（進めるプロセスを記録に書く）
        (repo / ".ndf/run").mkdir(exist_ok=True)
        job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
        job.data.setdefault("mode", "prototype")  # モードを決める工程を飛ばす
        job.data.setdefault("mode_reason", "フェーズが初期開発")
        flow.run(job, steps.choose_mode, steps.ACTIONS)
        return job.data

    class Killed(Fake):
        def merge(self, pr: int, head: str, checks: object, seconds: float, interval: float, method: object = None) -> None:
            os.kill(os.getpid(), signal.SIGKILL)  # マージの工程の途中でプロセスが落ちる（TaskStop で止めた）

    child = multiprocessing.get_context("fork").Process(target=run_issue, args=(Killed(repo),))
    child.start()
    child.join(60)
    assert child.exitcode == -signal.SIGKILL
    seen: list[dict[str, object]] = []

    class Watched(Fake):
        def merge(self, pr: int, head: str, checks: object, seconds: float, interval: float, method: object = None) -> None:
            seen.append(record.read(repo / ".ndf/run", 7))  # 続きを流している途中に、別のプロセスが読む記録
            super().merge(pr, head, checks, seconds, interval, method)

    assert run_issue(Watched(repo))["status"] == "done"
    assert report.status_row(seen[0])["result"] == "running"  # 落ちたプロセスの pid のままだと lost になっていた（#6353）
    monkeypatch.setattr(report.os, "getpid", lambda: child.pid)  # 別のプロセスから見る
    assert report.busy_elsewhere(seen[0])  # もう一度 ndf run を打っても、進めているプロセスがあるので流さない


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


def test_AI_を呼んだ後に記録の_DB_が混んでも_AI_を呼び直さず費用も_1_回分だけ数える(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.core import durable_locks
    from ndf.domains.run.outside import Answer

    real = record.durable_calls.set_event
    left = {"busy": 0}

    def crowded(key: str, value: object) -> None:
        if left["busy"] > 0:  # busy_timeout を超えて書けなかった
            left["busy"] -= 1
            raise durable_locks.StoreBusy("記録の DB が混んでいて書けなかった: OperationalError")
        real(key, value)

    class Crowded(Fake):
        def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
            answer = super().ask(prompt, worktree, step, env)
            left["busy"] = 3  # 費用を足す書き込みと、その後の工程の書き込みが混雑で落ちる
            return answer

    monkeypatch.setattr(record.durable_calls, "set_event", crowded)
    outside = Crowded(repo)
    data = drive(repo, outside)
    assert (data["status"], outside.calls) == ("done", ["ask", "check", "pr", "merge", "close"])  # AI は 1 回だけ
    assert data["usd"] == 0.5  # 1 回分の費用
    assert record.read(repo / ".ndf/run", 7)["usd"] == 0.5
