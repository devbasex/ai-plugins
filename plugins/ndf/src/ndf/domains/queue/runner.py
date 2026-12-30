"""計画を回しているプロセス: 番号の記録（`runner.json`）の読み書きと、起動中の計画へメッセージが届くまでの待ち。"""

from __future__ import annotations

import json
import os
import socket
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import process_start
from ndf.adapters import launch_slot
from ndf.contracts import limits
from ndf.core.json_files import write_json
from ndf.domains.queue import plan
from ndf.domains.run import detach, lock

RUNNER = "runner.json"
# 起動中の計画の最初の周を待つ上限
START_LIMIT = "queue.start"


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


def starting(folder: Path) -> bool:
    """スーパーバイザーか、それを起動する tmux のセッションが動いているか。周へ届かないときに、起動中かを見分ける。"""
    return live_runner(folder) is not None or detach.any_alive(folder, os.environ)


def send_or_wait(folder: Path, message: dict[str, Any]) -> Optional[str]:
    """回っている周へメッセージを送り、送った周の ID を返す。計画が起動中なら、最初の周ができるまで上限の秒だけ待つ（#5961）。"""
    end = time.monotonic() + limits.seconds(START_LIMIT)
    while (sent := plan.send_message(folder, message)) is None and starting(folder) and time.monotonic() < end:
        pass  # 待つ間隔は send_message が持つ
    return sent
