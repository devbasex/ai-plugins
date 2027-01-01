"""壊れた記録の目印: 退避した後、作り直しのコマンドを打つまで、その記録を開かせず同じ文で止める（#8046・#8064）。

目印が無いと、退避した次の起動が空の記録を作り、だれも気づかないまま続きを失う。目印は DB の隣の `rebuild.json` に置き、
中身は壊れた時刻と退避した先である。止まる文（`told`。`{moved}` が退避した先）は記録のオーナーが渡し、ここは Issue と計画を知らない。
PostgreSQL の URL では何もしない。
"""

from __future__ import annotations

import functools
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ndf.core import durable
from ndf.core import durable_locks as locks
from ndf.core.durable_sweep import CHECKED_SUFFIX
from ndf.core.json_files import put_once

MARK = "rebuild.json"
# 「DB として読めない」SQLite の一次の結果コード。取り合いや表が無いことでは、記録を疑わない
_UNREADABLE = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})


def read_mark(database_url: str) -> dict[str, Any] | None:
    """壊れた目印の中身（`at`・`moved`）。無ければ None。"""
    path = locks.sqlite_path(database_url)
    if path is None or not path.with_name(MARK).exists():
        return None
    return dict(json.loads(path.with_name(MARK).read_text(encoding="utf-8")))


def clear_mark(database_url: str) -> None:
    """壊れた目印を外す。次に開いたとき、空の記録から始まる。退避したファイルには触らない。"""
    path = locks.sqlite_path(database_url)
    if path is not None:
        path.with_name(MARK).unlink(missing_ok=True)


def check_record(database_url: str, told: str) -> None:
    """記録を開く前に調べる。目印があるか、1 日 1 回の検査で壊れていれば `RebuildNeeded`。壊れていれば目印を置いて退避する。"""
    path = locks.sqlite_path(database_url)
    if path is None:
        return
    refuse_marked(database_url, told)
    now = datetime.now(UTC)
    try:
        durable.check_key_file(path, now, before_move=functools.partial(_leave_mark, path.with_name(MARK), now))
    except locks.StoreBroken:
        refuse_marked(database_url, told)
        raise
    refuse_marked(database_url, told)  # 調べている間に、別のプロセスが退避した


@contextmanager
def guard_record(database_url: str, told: str) -> Iterator[None]:
    """記録を開く・読む間を見張る。目印があれば始めず、「DB として読めない」例外が出たら、1 日を待たずに検査する。"""
    refuse_marked(database_url, told)
    try:
        yield
    except Exception as exc:
        path = locks.sqlite_path(database_url)
        if path is None or not _is_unreadable(exc):
            raise
        path.with_suffix(CHECKED_SUFFIX).unlink(missing_ok=True)
        check_record(database_url, told)
        raise


def refuse_marked(database_url: str, told: str) -> None:
    """壊れた目印があれば、退避した先を入れた `told` の文の `RebuildNeeded`。"""
    mark = read_mark(database_url)
    if mark is not None:
        raise locks.RebuildNeeded(told.format(moved=mark["moved"]), (Path(mark["moved"]),))


def _leave_mark(mark: Path, now: datetime, moved: Path) -> None:
    """退避する前に目印を置く。移してから置くと、その間に始まったプロセスが空の記録を作る。先に置かれていれば、そちらを残す。"""
    put_once(mark, json.dumps({"at": now.isoformat(timespec="seconds"), "moved": str(moved)}, ensure_ascii=False).encode())


def _is_unreadable(exc: BaseException | None) -> bool:
    """例外か、その元の例外（DBOS と SQLAlchemy が包んだもの）が、SQLite の「DB として読めない」か。"""
    while exc is not None:
        if isinstance(exc, sqlite3.DatabaseError) and getattr(exc, "sqlite_errorcode", 0) & 0xFF in _UNREADABLE:
            return True
        exc = exc.__cause__ or exc.__context__
    return False
