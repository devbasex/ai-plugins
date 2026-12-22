"""`ndf supervisor` の外の口（`world.World`）のうち、`ndf run` のスロットを読み書きする口（`queue_slot`。#6641・#7000）。`World` が継ぐ。"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.domains.run import queue_slot


class SlotOps:
    """スロットの渡しと状態の読み取り。"""

    def give_slot(self: Any, main: str, number: int) -> None:
        """Issue `number` の `ndf run` にスロットを渡す。"""
        queue_slot.hold_slot(self._run_folder(main), number)

    def note_slot_room(self: Any, main: str, number: int, room: bool) -> None:
        """スロットを求めている Issue `number` の `ndf run` に、空きスロットがあるかを知らせる（待ちの文が読む。#7000）。"""
        queue_slot.note_room(self._run_folder(main), number, room)

    def run_slots(self: Any, main: str, numbers: Sequence[int]) -> dict[int, Optional[str]]:
        """流している `numbers` の、スロットの状態（`queue_slot`。#6641）。"""
        folder = self._run_folder(main) if numbers else Path()
        return {n: queue_slot.slot_state(folder, n) for n in numbers}
