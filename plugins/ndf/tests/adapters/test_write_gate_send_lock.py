"""書き込みの順番の中で読む、送信のロックを取った結果（`write_gate.send_lock`。#4990 の Task 4）。

承認に結び付いた通常のマージは、ほかの書き込みとの競合による時間切れだけ順番を取り直し、ロックのファイルを使えないなど
待っても直らない失敗は理由付きで止める。その区別を順番の中から読めることを確かめる。
時計と眠りは差し替え、記録は `tmp_path` に置く。偽の時計・fixture・要求・ロックの代役は `test_write_gate` のものを使う。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from ndf import slot_pool
from ndf.adapters import write_gate

from . import test_write_gate as base

# 時計・記録の保存先・順番の fixture と要求は `test_write_gate` のものを共用する（この名前に結んだ fixture を pytest が使う）
clock, path, gate, failing_lock = base.clock, base.path, base.gate, base.failing_lock
PATCH = base.PATCH


class _Denied:
    """取ろうとするとすぐ権限の誤りを返すロック。"""

    def __init__(self, path: Path) -> None:
        self.lock_file = str(path)

    def acquire(self, timeout: Optional[float] = None) -> None:
        raise PermissionError(13, "Permission denied", self.lock_file)


def test_a_turn_tells_that_it_holds_the_send_lock_only_inside_the_turn(gate):
    assert write_gate.send_lock() is None
    with gate.acquire(PATCH):
        assert write_gate.send_lock() == write_gate.HELD
    assert write_gate.send_lock() is None


def test_a_send_lock_held_by_another_write_is_contended(gate, failing_lock):
    failing_lock(write_gate.SEND_LOCK_FILE)
    with gate.acquire(PATCH):
        busy = write_gate.send_lock()
    assert busy is not None and not busy.held and busy.contended and write_gate.SEND_LOCK_FILE in busy.reason


def test_a_send_lock_that_cannot_be_opened_is_not_contended_and_keeps_the_reason(gate, monkeypatch):
    real = slot_pool.lock
    monkeypatch.setattr(slot_pool, "lock", lambda p: _Denied(p) if Path(p).name == write_gate.SEND_LOCK_FILE else real(p))
    with gate.acquire(PATCH):
        denied = write_gate.send_lock()
    assert denied is not None and not denied.held and not denied.contended and "Permission denied" in denied.reason
