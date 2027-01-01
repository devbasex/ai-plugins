"""壊れた記録の目印（`durable_rebuild`）と、退避したファイルの片付け（#8064）。"""

from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from ndf.core import durable, durable_locks, durable_rebuild

TOLD = "退避した: {}".format


def test_PostgreSQL_の_URL_では_目印を作らず_例外もそのまま出す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    url = "postgresql://u@localhost/db"
    broken = sqlite3.DatabaseError("file is not a database")
    broken.sqlite_errorcode = sqlite3.SQLITE_NOTADB
    durable_rebuild.check_record(url, TOLD)
    with pytest.raises(sqlite3.DatabaseError) as got, durable_rebuild.guard_record(url, TOLD):
        raise broken
    assert got.value is broken
    assert durable_rebuild.read_mark(url) is None
    assert list(tmp_path.iterdir()) == []


def test_読む途中で混んでいただけの記録は_退避しない(tmp_path: Path) -> None:
    path = tmp_path / "dbos.sqlite"
    path.write_bytes(b"x" * 4096)  # 検査すれば壊れていると出る中身
    url = durable_locks.sqlite_url(path)
    with pytest.raises(sqlite3.OperationalError), durable_rebuild.guard_record(url, TOLD):
        raise sqlite3.OperationalError("database is locked")
    assert path.exists() and durable_rebuild.read_mark(url) is None


def test_退避から_14_日を過ぎた記録だけが_1_日_1_回の検査で消える(tmp_path: Path) -> None:
    now = datetime(2027, 1, 20, tzinfo=UTC)
    broken = tmp_path / "broken"
    broken.mkdir()
    for name, days in (("old.sqlite", 15), ("old.sqlite-wal", 15), ("young.sqlite", 13)):
        (broken / name).write_bytes(b"x")
        at = (now - timedelta(days=days)).timestamp()
        os.utime(broken / name, (at, at))
    durable.check_key_file(tmp_path / "dbos.sqlite", now)
    assert [p.name for p in broken.iterdir()] == ["young.sqlite"]
