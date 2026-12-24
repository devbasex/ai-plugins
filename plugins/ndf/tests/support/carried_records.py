"""`ndf supervisor --export`・`--import` のテストが使う、記録の書き出しと読み戻し（#7123）。

別の PC は、作業場所はそのままで、記録の DB が無い状態に見立てる（作業場所と worktree は nd-factory が運ぶ）。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from ndf.core import places
from ndf.domains.queue import cli, verify_run
from ndf.domains.run import record


def run_supervisor(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    capsys.readouterr()
    cli.main(list(argv))
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _databases(repo: Path) -> list[Path]:
    folder = repo / ".ndf/run"
    return [f / record.FILE for f in (folder, folder / verify_run.FOLDER, places.resolve("ndf-queue", repo))]


def move(repo: Path, out: Path, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """記録を書き出し、記録の無い別の PC に見立てて読み戻す。書き出しの結果を返す。元の記録が変わらないことも確かめる。"""
    record.stop_dbos()
    before = {p: (p.read_bytes(), rows(p)) for p in _databases(repo) if p.exists()}
    got = run_supervisor(capsys, "--export", str(out))
    assert got["status"] == "ok", got
    assert {p: (p.read_bytes(), rows(p)) for p in before} == before
    for path in before:
        for made in path.parent.glob(f"{path.name}*"):
            made.unlink()
    assert run_supervisor(capsys, "--import", str(out))["status"] == "ok"
    return got


def rows(path: Path) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as conn:
        return conn.execute("SELECT workflow_uuid, status, updated_at FROM workflow_status ORDER BY 1").fetchall()
