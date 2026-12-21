"""`observe.observe_repo`: 流している `ndf run` のスロットの状態を読み、マージを待つ実行と取り直しを待つ実行を計画に残す
（#6809 のリファクタリングの前に取った現状固定テスト）。

NOTE: 現状固定。期待値は仕様からでなく、#6809 の時点のコードの出力から取った。
"""

from __future__ import annotations

from ndf.domains.queue import observe, shape
from ndf.domains.run import queue_slot

from .test_queue_plan import MAIN, Fake, _entry


def test_現状固定_スロットの状態を読み_返した実行と取り直しを待つ実行を分けて残す() -> None:
    world, entry = Fake([]), _entry(running=[1, 2, 3, 4])
    entry["again"] = [4]
    world.slots.update({1: queue_slot.FREED, 2: queue_slot.WANTED, 4: queue_slot.WANTED})
    observe.observe_repo(world, MAIN, entry, None)
    assert (entry[shape.CI_WAITING], entry[shape.SLOT_WANTED]) == ([1, 2, 4], [2, 4])
