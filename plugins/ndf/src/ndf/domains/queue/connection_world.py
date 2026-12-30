"""接続の見張りの外の操作（`world.World` に混ぜる）: 相手につながるかと、接続が戻るのを待っている `ndf run`（#7642）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ndf.domains.run import outage


class ConnectionOps:
    def is_connected(self: Any, main: str, place: str) -> bool:
        """リポジトリ `main` から相手 `place` に今つながるか（`outage.is_connected`）。"""
        return outage.is_connected(place, Path(main))

    def outage_waits(self: Any, main: str) -> dict[int, dict[str, Any]]:
        """接続が戻るのを待っている `ndf run` の Issue → 待ち（`place`・`since`）。"""
        return {n: dict(mark["waiting"]) for n, mark in outage.waiting_marks(self._run_folder(main)).items()}
