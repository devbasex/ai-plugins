"""起動中の計画へメッセージが届くまでの待ち。計画を回しているプロセスの記録（`runner.json`）の読み書きは `run.plan_runner` が持つ。"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import limits
from ndf.domains.queue import plan
from ndf.domains.run import detach
from ndf.domains.run.plan_runner import RUNNER as RUNNER
from ndf.domains.run.plan_runner import launch_wait as launch_wait
from ndf.domains.run.plan_runner import live_runner as live_runner
from ndf.domains.run.plan_runner import write as write

# 起動中の計画の最初の周を待つ上限
START_LIMIT = "queue.start"


def starting(folder: Path) -> bool:
    """スーパーバイザーか、それを起動する tmux のセッションが動いているか。周へ届かないときに、起動中かを見分ける。"""
    return live_runner(folder) is not None or detach.any_alive(folder, os.environ)


def send_or_wait(folder: Path, message: dict[str, Any]) -> Optional[str]:
    """回っている周へメッセージを送り、送った周の ID を返す。計画が起動中なら、最初の周ができるまで上限の秒だけ待つ（#5961）。"""
    end = time.monotonic() + limits.seconds(START_LIMIT)
    while (sent := plan.send_message(folder, message)) is None and starting(folder) and time.monotonic() < end:
        pass  # 待つ間隔は send_message が持つ
    return sent
