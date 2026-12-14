"""`ndf queue` の中断の求め（計画の保存先の `pause.json`）。

中断（`pause.json` がある）の間は、新しい判断と新しい `ndf run` を始めず、流している `ndf run` に工程の境目で止まる求め（`ndf run --stop` と
同じ `halt`）を書く。時間の上限を過ぎたら今の工程の子を止める。中断で止まった（理由が `halt.PAUSE_REASON`）`ndf run` は計画に残し、
再開で続きを起動する。人が `ndf run --stop` で個別に止めたものは、中断の間でも止まりとして判断へ渡す。
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

PAUSE = "pause.json"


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
