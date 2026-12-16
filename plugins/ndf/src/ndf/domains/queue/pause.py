"""`ndf supervisor` の中断の求め（計画の保存先の `pause.json`）。

中断（`pause.json` がある）の間は、新しい判断と新しい `ndf run` を始めず、流している `ndf run` に工程の境目で止まる求め（`ndf run --stop` と
同じ `halt`）を書く。時間の上限を過ぎたら今の工程の子を止める。中断で止まった（理由が `halt.PAUSE_REASON`）`ndf run` は計画に残し、
再開で続きを起動する。人が `ndf run --stop` で個別に止めたものは、中断の間でも止まりとして判断へ渡す。
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.core.json_files import write_json
from ndf.domains.run import children, halt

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
    """`ndf run` の記録の保存先 `run_folder` の Issue `numbers` に、中断で止まる求めを書く。`overdue` なら今の工程の子も止める。"""
    for number in numbers:
        halt.request_pause(run_folder, number)
        if overdue:  # 急ぐとき: 今の工程を捨てて止める。記録は最後に済んだ工程まで残る
            try:
                children.stop_recorded(run_folder, number)
            except children.Refused as exc:  # 別のホストの子は止められない。工程の境目で止まる
                print(f"#{number} の子を止められない: {exc}", file=sys.stderr, flush=True)
