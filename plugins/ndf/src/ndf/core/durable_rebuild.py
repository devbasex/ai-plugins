"""壊れた記録の目印: 退避した後、作り直しのコマンドを打つまで、その記録を開かせず同じ文で止める（#8046・#8064）。

目印が無いと、退避した次の起動が空の記録を作り、だれも気づかないまま続きを失う。目印は DB の隣の `rebuild.json` に置き、
中身は壊れた時刻と退避した先である。引き継ぐもののある記録（計画）は、作り直すコマンドで外さずに、許したフラグ（`allowed`）を足し、
作り直した記録の最初の書き込みの後に消す（#8065）。止まる文（`told`。退避した先を受ける関数）は記録のオーナーが渡し、ここは Issue と計画を知らない。
PostgreSQL の URL では何もしない。
"""

from __future__ import annotations

import functools
import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ndf.core import durable
from ndf.core import durable_locks as locks
from ndf.core.durable_sweep import CHECKED_SUFFIX
from ndf.core.json_files import put_once, write_json

MARK = "rebuild.json"
# 目印の項目: 作り直すコマンドを打った後か。真なら、記録を開いてよい
ALLOWED = "allowed"
# 退避した先から、止まる文を作る関数
Told = Callable[[str], str]
# 「DB として読めない」SQLite の一次の結果コード。取り合いや表が無いことでは、記録を疑わない
_UNREADABLE = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})


def read_mark(database_url: str) -> dict[str, Any] | None:
    """壊れた目印の中身（`at`・`moved`。打った後なら `ALLOWED`）。無ければ None。"""
    path = locks.sqlite_path(database_url)
    if path is None or not path.with_name(MARK).exists():
        return None
    return dict(json.loads(path.with_name(MARK).read_text(encoding="utf-8")))


def clear_mark(database_url: str) -> None:
    """壊れた目印を外す。次に開いたとき、空の記録から始まる。退避したファイルには触らない。"""
    path = locks.sqlite_path(database_url)
    if path is not None:
        path.with_name(MARK).unlink(missing_ok=True)


def allow_fresh(database_url: str) -> str | None:
    """壊れた目印に、作り直しを許したフラグを足し、退避した先を返す。目印が無ければ（DB だけが無いとき）作る。何度打っても同じになる。"""
    path, mark = locks.sqlite_path(database_url), read_mark(database_url)
    if path is None:
        return None
    if mark is None:
        mark = {"at": _seconds_text(datetime.now(UTC)), "moved": None}
    write_json(path.with_name(MARK), {**mark, ALLOWED: True})
    return mark["moved"]


def is_allowed(database_url: str) -> bool:
    """作り直すコマンドを打った後で、作り直した記録の最初の書き込みがまだか。"""
    mark = read_mark(database_url)
    return mark is not None and bool(mark.get(ALLOWED))


def check_record(database_url: str, told: Told) -> None:
    """記録を開く前に調べる。目印があるか、1 日 1 回の検査で壊れていれば `RebuildNeeded`。壊れていれば目印を置いて退避する。"""
    path = locks.sqlite_path(database_url)
    if path is None:
        return
    refuse_marked(database_url, told)
    now = datetime.now(UTC)
    try:
        durable.check_key_file(path, now, before_move=functools.partial(_leave_mark, path, database_url, now))
    except locks.StoreBroken:
        refuse_marked(database_url, told)
        raise
    refuse_marked(database_url, told)  # 調べている間に、別のプロセスが退避した


@contextmanager
def guard_record(database_url: str, told: Told) -> Iterator[None]:
    """記録を開く・読む間を見張る。目印があれば始めず、「DB として読めない」例外が出たら、1 日を待たずに検査する。"""
    refuse_marked(database_url, told)
    try:
        yield
    except Exception as exc:
        path = locks.sqlite_path(database_url)
        if path is None or not is_unreadable(exc):
            raise
        path.with_suffix(CHECKED_SUFFIX).unlink(missing_ok=True)
        check_record(database_url, told)
        raise


def refuse_marked(database_url: str, told: Told) -> None:
    """壊れた目印があり、作り直しを許していなければ、`told` の文の `RebuildNeeded`。"""
    mark = read_mark(database_url)
    if mark is not None and not mark.get(ALLOWED):
        raise locks.RebuildNeeded(told(mark["moved"]), (Path(mark["moved"]),))


def _leave_mark(path: Path, database_url: str, now: datetime, moved: Path) -> None:
    """退避する前に目印を置く。移してから置くと、その間に始まったプロセスが空の記録を作る。先に置かれていれば、そちらを残す。
    作り直しの途中の記録がまた壊れたら、許した後の前の目印を外して置き直す。"""
    if is_allowed(database_url):
        clear_mark(database_url)
    put_once(path.with_name(MARK), json.dumps({"at": _seconds_text(now), "moved": str(moved)}, ensure_ascii=False).encode())


def _seconds_text(at: datetime) -> str:
    return at.isoformat(timespec="seconds")


def is_unreadable(exc: BaseException | None) -> bool:
    """例外か、その元の例外（DBOS と SQLAlchemy が包んだもの）が、SQLite の「DB として読めない」か。"""
    while exc is not None:
        if isinstance(exc, sqlite3.DatabaseError) and getattr(exc, "sqlite_errorcode", 0) & 0xFF in _UNREADABLE:
            return True
        exc = exc.__cause__ or exc.__context__
    return False
