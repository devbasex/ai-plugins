"""`ndf supervisor` の見回りが、前に見てから決めた間隔がたったかを決める。ほかのモジュールを読まないので、測りの子プロセスの側からも使える。"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any


def looked_lately(kept: Mapping[str, Any], every: float) -> bool:
    """最後に見た時刻（`at`）から `every` 秒がたっていないか。"""
    if kept["at"] is None:
        return False
    return (datetime.now(timezone.utc) - datetime.fromisoformat(kept["at"])).total_seconds() < every
