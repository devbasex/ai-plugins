"""コンテナの一覧から環境の状態を決める（純粋な関数）。語は nd-factory の `nd-app status --json` と同じである。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import NamedTuple, Optional

PREPARING, RUNNING, STOPPED, FAILED = "preparing", "running", "stopped", "failed"
USER, MACHINE = "user", "machine"
# 終了のシグナル（SIGINT・SIGTERM）か強制終了（SIGKILL・Docker の終了）で終わったときの終了コード。ほかはアプリが自分で落ちた
_STOPPED_CODES = frozenset({0, 130, 137, 143, 255})
_EXITED = re.compile(r"Exited \((\d+)\)")
_SIZE = re.compile(r"([0-9.]+)\s*([kKMGT]?)(i?)B")
_UNITS = {"": 0, "k": 1, "K": 1, "M": 2, "G": 3, "T": 4}
# 1 MB のバイト数
MB = 1024 * 1024


class Container(NamedTuple):
    """`docker ps -a` の 1 行。`state` は running・exited など、`status` は `Up 3 seconds (healthy)` の形の文。"""

    service: str
    name: str
    state: str
    status: str


def _crashed(row: Container) -> bool:
    code = _EXITED.search(row.status)
    return code is not None and int(code.group(1)) not in _STOPPED_CODES


def decide(rows: Sequence[Container], stopped_by_user: bool) -> tuple[str, Optional[str]]:
    """`(状態, 停止理由)`。理由は止まっているときだけ返し、一度も立てていなければ `None`。"""
    if not rows:
        return STOPPED, None
    if stopped_by_user:
        return STOPPED, USER
    if any(_crashed(row) or "(unhealthy)" in row.status for row in rows):
        return FAILED, None
    if all(row.state == "exited" for row in rows):
        return STOPPED, MACHINE
    ready = all(row.state == "running" and "health: starting" not in row.status for row in rows)
    return (RUNNING if ready else PREPARING), None


def megabytes(text: str) -> float:
    """Docker の大きさの表示（`540MiB`・`39.2MB`・`1.2kB`）を MB にする。`N/A` などは 0。"""
    found = _SIZE.search(text)
    if found is None:
        return 0.0
    base = 1024 if found.group(3) else 1000
    return float(found.group(1)) * float(base ** _UNITS[found.group(2)]) / MB
