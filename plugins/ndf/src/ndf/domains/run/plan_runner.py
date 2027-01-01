"""計画を回しているプロセスの記録（`runner.json`）の読み書き。計画の側（`queue.runner`）と、実行の記録の作り直し（`rebuild`）が使う。"""

from __future__ import annotations

import json
import os
import socket
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import process_start
from ndf.adapters import launch_slot
from ndf.core.json_files import write_json
from ndf.domains.run import lock

RUNNER = "runner.json"


def write(folder: Path, attach: Optional[str]) -> None:
    """このプロセスを、計画を回しているプロセスとして残す。`attach` は動いている tmux の画面へ入るコマンド。"""
    pid = os.getpid()
    row = {
        "pid": pid,
        "pid_start": process_start.recorded_start(pid),
        "host": socket.gethostname(),
        "machine": lock.machine(),
        "attach": attach,
    }
    write_json(folder / RUNNER, row)


def live_runner(folder: Path) -> Optional[dict[str, Any]]:
    """計画を回している、このプロセスでない動いているプロセスの記録。無ければ None。

    別のホストの記録のうち、マシンの名前がこのマシンと同じものは作り直す前のコンテナの記録で、コンテナと一緒に終わっているので
    無いとみなす（`children.stop_recorded` と同じ前提。#6140・#6184・#6232）。マシンの名前も違う記録は生死を確かめられないので返す。"""
    try:
        got = json.loads((folder / RUNNER).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 無い・書きかけの記録は、回しているプロセスが無いとみなす
        return None
    if not isinstance(got, dict) or got.get("pid") == os.getpid():
        return None
    if got.get("host") != socket.gethostname():
        return None if got.get("machine") == lock.machine() else got
    return None if process_start.still_running(got["pid"], got.get("pid_start")) is False else got


def launch_wait(row: Mapping[str, Any]) -> Optional[dict[str, str]]:
    """計画を回しているプロセスの記録 `row` から、判断などの AI の起動で資源を待っていれば、その待ち（始めた時刻・理由・使っている実行）。"""
    return launch_slot.launch_wait_of(row["pid"], row.get("pid_start"))
