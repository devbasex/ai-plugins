"""アカウントの使用率から、計画が同時に流す数を絞る値を決める（#5891）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Optional

# アカウントの使用率の計画の `usage.state`: すべてが上限（新しく始めない）・すべてが `ndf run` の呼び出しの見込みの量を残りに入れられない（同時に流す数を減らす）（#5891）
LIMITED, NEAR = "limited", "near"
# すべてのアカウントが見込みの量を残りに入れられないときに同時に流す数
NEAR_SLOTS = 1
# アカウントの使用率の行と計画の `usage` の、上限が戻る時刻のキー
RESETS = "reset_at"


def throttle(rows: Sequence[Mapping[str, Any]], concurrency: int) -> Optional[dict[str, Any]]:
    """アカウントの使用率の行（`limited`・`near`・上限が戻る時刻 `reset_at` の Unix 秒）から、絞る値。絞らなければ None。

    すべてが上限なら同時に流す数は 0 で、`reset_at` はいちばん早いリセットの時刻（分からなければ None）。
    すべてが見込みの量を残りに入れられなければ `NEAR_SLOTS`（`concurrency` より大きくしない）。アカウントが無ければ絞らない。"""
    if not rows:
        return None
    if all(r["limited"] for r in rows):
        resets = [float(r[RESETS]) for r in rows if r[RESETS] is not None]
        at = datetime.fromtimestamp(min(resets)).astimezone().isoformat(timespec="minutes") if resets else None
        return {"state": LIMITED, "slots": 0, RESETS: at}
    if all(r["limited"] or r["near"] for r in rows):
        return {"state": NEAR, "slots": min(NEAR_SLOTS, concurrency), RESETS: None}
    return None
