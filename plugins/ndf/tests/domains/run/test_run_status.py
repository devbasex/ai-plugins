"""`ndf run --status`: 記録から Issue ごとの進み具合を出す。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from ndf.domains.run import flow, steps
from ndf.domains.run.outside import Failed

from .test_run import Fake, drive


def test_status_は記録から進み具合を出し_落ちたプロセスの記録を見分ける(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import os
    import socket

    from ndf.domains.run import cli as run_cli

    (repo / ".ndf/run").mkdir()
    job = flow.Job.open(7, repo / ".ndf/run", repo, Fake(repo))
    job.data.update(mode="prototype", mode_reason="フェーズが初期開発")  # モードを決める工程を飛ばす
    flow.run(job, steps.choose_mode, steps.ACTIONS)
    assert (job.data["status"], job.data["pid"], job.data["host"]) == ("done", os.getpid(), socket.gethostname())
    start = job.data["pid_start"]
    stopped = Fake(repo)
    stopped.merge_errors = [Failed("CI が終わらない")]
    drive(repo, stopped, 8)
    dead = subprocess.Popen(["true"])
    dead.wait()

    def put(number: int, **values: object) -> None:  # 記録の DB へ書く
        other = flow.Job.open(number, repo / ".ndf/run", repo, Fake(repo))
        other.data.update(values)
        flow.keep(other)

    for number, pid in ((9, os.getpid()), (10, dead.pid)):  # 流している途中と、プロセスが落ちて進んでいない記録
        times = [{"step": "prepare", "start": "2026-12-13T00:00:00+00:00", "end": None, "ok": False}]
        put(number, status="running", step="build", pid=pid, pid_start=start, host=socket.gethostname(), times=times)
    put(11, status="waiting", step="approve_merge", approval={"what": "本番へのマージ"})
    monkeypatch.chdir(repo)
    assert run_cli.main(["--status"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    items = {int(i["name"][1:]): i for i in out["items"]}
    assert {n: i["result"] for n, i in items.items()} == {7: "done", 8: "stopped", 9: "running", 10: "lost", 11: "waiting"}
    assert (items[11]["approval"]["what"], items[11]["started_at"]) == ("本番へのマージ", None)
    assert (items[7]["pr"], items[7]["usd"], items[8]["step"], items[8]["reason"]) == (70, 0.5, "merge", "CI が終わらない")
    assert (items[9]["step"], items[9]["started_at"]) == ("build", "2026-12-13T00:00:00+00:00")
    assert all(i["updated_at"] for i in items.values())
    assert (out["metrics"]["status_version"], out["metrics"]["issues"]) == (1, 5)
    assert run_cli.main(["--status", "8"]) == 0
    assert [i["name"] for i in json.loads(capsys.readouterr().out.strip().splitlines()[-1])["items"]] == ["#8"]


def test_status_は記録が無ければ空の一覧で_0_を返す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import cli as run_cli

    monkeypatch.chdir(repo)
    assert run_cli.main(["--status"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (out["status"], out["items"], out["metrics"]["issues"]) == ("ok", [], 0)
    assert not (repo / ".ndf/run").exists()  # 読むだけで、保存先のフォルダを作らない
