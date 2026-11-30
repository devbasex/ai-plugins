"""直した通常の指摘を MVV の記録の保留と照らし終えた状態（状態ファイルの `MVV_FIXES_CHECKED`）の読み書き（`drive.py` から分けた）。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional

from ndf.domains.crossreview import store
from ndf.domains.records import mvv


def read_fix_check(data: Mapping[str, Any], pr: int) -> tuple[Optional[str], mvv.HoldIndex]:
    """PR `pr` で、直した通常の指摘を記録の保留と照らし終えた時刻（無ければ None）と、保留の候補（無ければ未確認）。"""
    held = data.get(store.MVV_FIXES_CHECKED)
    if not (isinstance(held, dict) and held.get("pr") == pr):
        return None, mvv.HoldIndex(pr)
    at = held["at"] if isinstance(held.get("at"), str) else None
    size, keys = held.get("size"), held.get("keys")
    if type(size) is not int or not isinstance(keys, list):
        return at, mvv.HoldIndex(pr)
    return at, mvv.HoldIndex(pr, size, {k for k in keys if isinstance(k, str)})


def fix_check_state(pr: int, at: Optional[str], index: mvv.HoldIndex) -> dict[str, Any]:
    """状態ファイルへ書く値。"""
    return {"pr": pr, "at": at, "size": index.size, "keys": sorted(index.keys)}
