"""`ndf supervisor` の外の口（`world.World`）のうち、MINOR・MAJOR を出すかの質問をマシン間で共有する口（#6874）。`World` が継ぐ。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from ndf.domains.run import lock


class ReleaseAskOps:
    """版上げの質問のロックの読み書き。"""

    def share_release_ask(self, main: str) -> None:
        """MINOR・MAJOR を出すかを問うていることを、ほかのマシンへ知らせる（`lock.share_release_ask`。#6874）。"""
        lock.share_release_ask(Path(main))

    def release_asked_by(self, main: str) -> Optional[str]:
        """MINOR・MAJOR を出すかを問うている、ほかのマシンの名前（`lock.release_asked_by`。#6874）。"""
        return lock.release_asked_by(Path(main))
