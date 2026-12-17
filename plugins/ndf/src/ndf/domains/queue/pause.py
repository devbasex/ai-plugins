"""`ndf supervisor` の中断の求め（計画の保存先の `pause.json`）。

中断（`pause.json` がある）の間は、新しい判断と新しい `ndf run` を始めず、流している `ndf run` に工程の境目で止まる求め（`ndf run --stop` と
同じ `halt`）を書く。時間の上限を過ぎたら、工程の境目を待たずに止める（緊急停止。#6425）。中断で止まった（理由が `halt.PAUSE_REASON`）`ndf run` は計画に残し、
再開で続きを起動する。人が `ndf run --stop` で個別に止めたものは、中断の間でも止まりとして判断へ渡す。
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.core.json_files import write_json
from ndf.domains.run import halt
from ndf.domains.run import stop as run_stop

PAUSE = "pause.json"


def write_request(folder: Path, within: Optional[float]) -> None:
    """中断の求めを書く。`within` は時間の上限の秒（無ければ上限の無い中断）。"""
    write_json(folder / PAUSE, {"at": time.time(), "until": None if within is None else time.time() + within})


def paused(folder: Path) -> Optional[dict[str, Any]]:
    """中断の求め（`at`・時間の上限 `until`）。無ければ None。読めなければ上限の無い中断とみなす。"""
    path = folder / PAUSE
    if not path.is_file():
        return None
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # 書きかけの求めも中断として扱う
        return {"at": None, "until": None}
    return got if isinstance(got, dict) else {"at": None, "until": None}


def overdue(pause: Mapping[str, Any]) -> bool:
    """中断の時間の上限を過ぎたか。"""
    return pause["until"] is not None and time.time() >= float(pause["until"])


def hold_runs(run_folder: Path, numbers: Sequence[int], overdue: bool) -> None:
    """`ndf run` の記録の保存先 `run_folder` の Issue `numbers` に、中断で止まる求めを書く。`overdue` なら工程の境目を待たずに止める。"""
    for number in numbers:
        halt.request_pause(run_folder, number)
    if not overdue:
        return
    # 時間の上限を過ぎた: 工程の境目を待たずに止める（緊急停止。#6425）。再開で、止めた工程の頭からやり直す
    items, notes = run_stop.stop_now(run_folder, list(numbers), os.environ, halt.PAUSE_NOW_REASON)
    for item in items:
        if item["result"] == halt.REQUESTED:
            notes.append(f"{item['name']} を緊急停止できない: {item['reason']}")
    for note in notes:
        print(note, file=sys.stderr, flush=True)
