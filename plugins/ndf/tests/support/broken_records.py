"""`ndf run` と計画の記録を壊すか、別のプロセスに開かせるテストの部品（#8064・#8065）。"""

from __future__ import annotations

import multiprocessing
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ndf.core import durable_locks
from ndf.domains.run import record


def break_head(folder: Path) -> None:
    """DB の先頭を壊す。1 日 1 回の検査は済んだばかりなので、読むまで見つからない。"""
    with open(folder / record.FILE, "r+b") as db:
        db.write(b"\0" * 100)


def break_body(folder: Path) -> None:
    """DB の最後のページを壊し、検査を前の日に済ませたことにする。開いただけでは例外にならず、検査で見つかる。"""
    path = folder / record.FILE
    size = path.stat().st_size
    with open(path, "r+b") as db:
        db.seek(size - 4096)
        db.write(b"\xff" * 4096)
    os.utime(path.with_suffix(".checked"), (0, 0))


def files_in(folder: Path) -> dict[str, bytes]:
    """保存先のファイルの中身（使用中のロックは除く）。"""
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file() and p.name != durable_locks.USE_LOCK}


def _hold(folder: Path, ready: Any, done: Any) -> None:
    record.hold_store(folder, "tmux -L ndf-run-main-1 attach")
    ready.set()
    done.wait(60)


@contextmanager
def held_by_other(folder: Path) -> Iterator[int]:
    """別のプロセスが `folder` の記録を開いている間。そのプロセスの番号を渡す。"""
    context = multiprocessing.get_context("fork")
    ready, done = context.Event(), context.Event()
    child = context.Process(target=_hold, args=(folder, ready, done))
    child.start()
    assert ready.wait(60)
    try:
        yield int(child.pid or 0)
    finally:
        done.set()
        child.join(60)
