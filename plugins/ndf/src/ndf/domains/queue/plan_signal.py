"""計画の状態の合図（`status_signal`）の中身: 計画の見える状態が変わったことだけを、時刻で知らせる（#7710）。

見える状態は、`ndf supervisor --status` の項目（並びを含む）と、計画の停止と再開（`metrics.state`）である。
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ndf.domains.queue import plan, received_answers, runner, status
from ndf.domains.run import record
from ndf.domains.run.run_signal import visible
from ndf.domains.run.status_signal import PLAN_FILE, Signal


def read_plan_signal(folder: Path, state: Mapping[str, Any]) -> Signal:
    """今の計画 `state` の状態の合図。流れている計画を変えないよう、写しから組む。"""
    found = plan.last_cycle(folder)  # 周が書く計画には、読まれていない承認の回答がまだ無い（#7772）
    now = copy.deepcopy(dict(state)) if found is None else received_answers.with_unread(folder, found.workflow_id, state)
    shown = status.shown_plan(folder, now, runner.live_runner(folder))
    return Signal(PLAN_FILE, visible({"state": shown.phase, "items": shown.items}), lambda: {"at": record.now()})
