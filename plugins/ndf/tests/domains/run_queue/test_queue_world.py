"""`ndf queue` の外の口（`world`）: 閉じる Issue には根拠の値を本文に残してから閉じ、起動した `ndf run` が動いている間は
前の回の記録に関わらず流しているとみなす（#5880）。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import world as world_mod


class Hub:
    repo = "o/r"

    def __init__(self) -> None:
        self.sent: list[tuple[Any, ...]] = []

    def issue_body(self, number: int) -> Any:
        return type("Authored", (), {"body": "元の本文"})()

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> None:
        self.sent.append((method, path, payload))

    def close_issue(self, number: int) -> None:
        self.sent.append(("close", number))


def test_閉じる_Issue_は根拠の値を本文に残してから閉じる(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = Hub()
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    world.close("/repo", 5, "fixed_elsewhere", "PR 70 が a.py の同じ関数を直した")
    assert hub.sent == [
        (
            "PATCH",
            "/repos/o/r/issues/5",
            {"body": "元の本文\n\n## ndf queue が閉じた理由（fixed_elsewhere）\n\nPR 70 が a.py の同じ関数を直した"},
        ),
        ("close", 5),
    ]


def test_起動した_ndf_run_が動いている間は前の回の止まりの記録に関わらず流しているとみなす(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(
        world_mod.report,
        "progress_rows",
        lambda folder, numbers: [{"name": "#4", "result": "stopped", "step": "check", "reason": "前の回"}],
    )
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    world._procs[("/repo", 4)] = proc
    try:
        assert world.run_states("/repo", [4]) == {4: ("running", None, None)}
    finally:
        proc.kill()
        proc.wait()
    assert world.run_states("/repo", [4]) == {4: ("stopped", "check", "前の回")}
