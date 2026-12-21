"""マージを断られて、必須のチェックが終わるのを待っている間の理由を残す（#6822）。

`ndf run` の工程 merge と版上げ（`ndf run --release`）は、必須のチェックが待機か実行中という理由でマージを断られたら、チェックが
終わるまで待って送り直す（`on_github.send_merge`）。その間、記録の保存先の `check-waits/<名前>.json` に理由と待ち始めた時刻を置き、
`ndf supervisor --status` が記録の `waiting` と同じ形で読む（名前は Issue の番号か `RELEASE`）。書いたプロセスが終わっていれば読まない。
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Union

from ndf import process_start
from ndf.core.json_files import read_json, write_json

FOLDER = "check-waits"
# 記録の `waiting` の種類（`order.waiting_text` が読む。記録には書かず、`ndf supervisor --status` がこのファイルから読む）
KIND = "check_wait"
# 版上げの待ちの名前
RELEASE = "release-merge"


def _wait_file(folder: Path, name: Union[int, str]) -> Path:
    return folder / FOLDER / f"{name}.json"


def teller(folder: Path, name: Union[int, str]) -> Callable[[Optional[str]], None]:
    """待ちの理由を書く関数。理由を渡せば書き（待ち始めた時刻は最初の 1 回のまま）、None を渡せば消す。"""
    path = _wait_file(folder, name)

    def tell(reason: Optional[str]) -> None:
        if reason is None:
            path.unlink(missing_ok=True)
            return
        held = read_json(path)
        pid = os.getpid()
        since = held["since"] if held is not None and held.get("pid") == pid else datetime.now(timezone.utc).isoformat(timespec="seconds")
        write_json(path, {"pid": pid, "start": process_start.recorded_start(pid), "since": since, "reason": reason})

    return tell


def checks_waiting(folder: Path, name: Union[int, str]) -> Optional[dict[str, Any]]:
    """`name` が今まさに必須のチェックを待っていれば、待ち（種類・待ち始めた時刻・理由）。待っていない・書いたプロセスが終わっていれば None。"""
    found = read_json(_wait_file(folder, name))
    if found is None or process_start.still_running(found["pid"], found["start"]) is False:
        return None
    return {"kind": KIND, "issues": [], "since": found["since"], "reason": found["reason"]}
