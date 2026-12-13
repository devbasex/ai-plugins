"""`fcntl.flock` の直接の呼び出しを filelock の記述子のロックへ置き換えた箇所の排他（#4330）。

古いバージョンの NDF は同じファイルへ `fcntl.flock` の排他を取る。置き換えた後も、その排他と互いに締め出し合うことを固定する。
"""

from __future__ import annotations

import fcntl
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ndf.adapters import run_log
from ndf.core import worker_append
from ndf.domains.crossreview import store
from ndf.domains.hooks import outbox
from ndf.domains.relay import signals


@contextmanager
def _old_lock(path: Path) -> Iterator[int]:
    """古いバージョンと同じ `fcntl.flock` の排他を持つ。"""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        yield fd
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _taken_by_old(path: Path) -> bool:
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)
    return False


def test_signals_lock_waits_up_to_the_limit_while_the_old_lock_is_held(tmp_path: Path) -> None:
    path = tmp_path / "a.lock"
    with _old_lock(path), signals.held(path, 0.05) as got:
        assert got is False
    with signals.held(path, 0.05) as got:
        assert got is True
        assert _taken_by_old(path)
    assert not _taken_by_old(path)


def test_outbox_sender_lock_excludes_the_old_lock(tmp_path: Path) -> None:
    box = tmp_path / "box"
    box.mkdir()
    with _old_lock(outbox.lock_path(box)):
        assert outbox.try_lock(box) is None
    fd = outbox.try_lock(box)
    assert fd is not None
    assert _taken_by_old(outbox.lock_path(box))
    outbox.release(fd)
    assert not _taken_by_old(outbox.lock_path(box))


def test_crossreview_try_lock_excludes_the_old_lock(tmp_path: Path) -> None:
    path = tmp_path / "state.lock"
    with _old_lock(path):
        assert store._try_lock(path) is None
    fd = store._try_lock(path)
    assert fd is not None
    assert _taken_by_old(path)
    store._release(fd)
    assert not _taken_by_old(path)


def test_worker_append_try_lock_excludes_the_old_lock(tmp_path: Path) -> None:
    path = tmp_path / "worker-append.lock"
    with _old_lock(path):
        fd = os.open(path, os.O_RDWR)
        try:
            assert worker_append._try_lock(fd) is False
        finally:
            os.close(fd)


def test_run_log_append_waits_for_the_old_lock_on_the_log_file(tmp_path: Path) -> None:
    path = tmp_path / "run.log"
    path.write_bytes(b"a")
    with _old_lock(path):
        writer = threading.Thread(target=run_log._append_line, args=(path, b"b\n"))
        writer.start()
        time.sleep(0.2)
        assert path.read_bytes() == b"a"
    writer.join(5)
    assert path.read_bytes() == b"a\nb\n"
