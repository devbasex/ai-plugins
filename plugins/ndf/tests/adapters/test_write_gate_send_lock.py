"""書き込みの順番の中で読む、送信のロックを取った結果（`write_gate.send_lock`。#4990 の Task 4）。

承認に結び付いた通常のマージは、ほかの書き込みとの競合による時間切れだけ順番を取り直し、ロックのファイルを使えないなど
待っても直らない失敗は理由付きで止める。その区別を順番の中から読めることを確かめる。
時計と眠りは差し替え、記録は `tmp_path` に置く。偽の時計とロックの代役は `test_write_gate` のものを使う。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import httpx
import pytest

from ndf import slot_pool
from ndf.adapters import write_gate

from .test_write_gate import Clock, _TimedOut

PATCH = httpx.Request("PATCH", "https://api.github.com/repos/o/r/issues/1")


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def gate(tmp_path, clock) -> write_gate.WriteGate:
    # tmp_path/state は共通の fixture が XDG_STATE_HOME に使う
    return write_gate.WriteGate(tmp_path / "gate" / write_gate.GATE_FILE, clock, clock.sleep)


class _Denied:
    """取ろうとするとすぐ権限の誤りを返すロック。"""

    def __init__(self, path: Path) -> None:
        self.lock_file = str(path)

    def acquire(self, timeout: Optional[float] = None) -> None:
        raise PermissionError(13, "Permission denied", self.lock_file)


def _send_lock_as(monkeypatch: pytest.MonkeyPatch, fake: type) -> None:
    real = slot_pool.lock
    monkeypatch.setattr(slot_pool, "lock", lambda p: fake(p) if Path(p).name == write_gate.SEND_LOCK_FILE else real(p))


def test_a_turn_tells_that_it_holds_the_send_lock_only_inside_the_turn(gate):
    assert write_gate.send_lock() is None
    with gate.acquire(PATCH):
        assert write_gate.send_lock() == write_gate.HELD
    assert write_gate.send_lock() is None


def test_a_send_lock_held_by_another_write_is_contended(gate, monkeypatch):
    _send_lock_as(monkeypatch, _TimedOut)
    with gate.acquire(PATCH):
        busy = write_gate.send_lock()
    assert busy is not None and not busy.held and busy.contended and write_gate.SEND_LOCK_FILE in busy.reason


def test_a_send_lock_that_cannot_be_opened_is_not_contended_and_keeps_the_reason(gate, monkeypatch):
    _send_lock_as(monkeypatch, _Denied)
    with gate.acquire(PATCH):
        denied = write_gate.send_lock()
    assert denied is not None and not denied.held and not denied.contended and "Permission denied" in denied.reason
