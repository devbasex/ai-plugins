"""読み取り専用のコマンドの起動で、その呼び出しが使わない外部のライブラリを import しない（#8206）。

外した import が戻ると落ちる。このプロセスはほかのテストが読み込んだモジュールを持つので、コマンドは子プロセスで打つ。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from ndf.core import durable, durable_calls, places
from ndf.domains.queue import plan, shape
from ndf.domains.run import flow, record

SRC = Path(__file__).resolve().parents[3] / "src"
# エントリポイント（`python -m ndf`）をそのまま流し、終わりに読み込んだ重いモジュールを標準エラーの最後の行へ出す
SCRIPT = """
import json, runpy, sys
try:
    runpy.run_module("ndf", run_name="__main__", alter_sys=True)
finally:
    print("\\n" + json.dumps([name for name in ("githubkit", "dbos") if name in sys.modules]), file=sys.stderr)
"""


@durable.workflow
def saved(data: dict[str, Any]) -> None:
    durable_calls.set_event(record.EVENT, data)


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    made = tmp_path / "main"
    made.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(made)], check=True)
    monkeypatch.chdir(made)
    yield made
    record.stop_dbos()


def _save(folder: Path, workflow_id: str, data: dict[str, Any]) -> None:
    """`ndf run` と計画が書くのと同じ DB へ、本物の DBOS で記録を書く。"""
    record.launch_for(folder)
    durable.start(saved, workflow_id, data)
    record.stop_dbos()


def _run(cwd: Path, *argv: str) -> tuple[dict[str, Any], list[str]]:
    """コマンドの結果 JSON と、読み込んだ重いモジュール。"""
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    done = subprocess.run([sys.executable, "-c", SCRIPT, *argv], cwd=cwd, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout), json.loads(done.stderr.splitlines()[-1])


def test_ask_list_は_githubkit_も_dbos_も読み込まない(main: Path) -> None:
    found, loaded = _run(main, "ask", "list")
    assert (found["status"], loaded) == ("ok", [])


def test_run_の状態は_記録があっても_dbos_を読み込まない(main: Path) -> None:
    _save(places.prepare("ndf-run", main), f"{record.PREFIX}7-1", flow.first_record(7))
    found, loaded = _run(main, "run", "--status")
    assert [item["name"] for item in found["items"]] == ["#7"]
    assert "dbos" not in loaded


def test_supervisor_の状態は_計画があっても_githubkit_も_dbos_も読み込まない(main: Path) -> None:
    state = {**shape.initial(), "repos": {str(main): shape.new_entry()}}
    _save(places.prepare("ndf-queue", main), f"{plan.PREFIX}1", state)
    found, loaded = _run(main, "supervisor", "--status")
    assert [entry["repo"] for entry in found["metrics"]["repos"]] == [str(main)]
    assert loaded == []
