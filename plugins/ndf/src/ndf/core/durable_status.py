"""DBOS の記録の SQLite のファイルから、状態の表示に要る列だけを DBOS を import せずに読む（#8206。呼ぶのは `durable.status_reader`）。

DBOS の表の形に依存するので、読むのは表のバージョンが `SCHEMA` のファイルだけにする。DBOS を上げて表のバージョンが変わると、
実行中は DBOS で読む道へ戻り（遅くなるだけで壊れない）、`tests/core/test_durable_status.py` が落ちる。そのときは、DBOS の
`list_workflows`・`get_event` と `durable.unread_messages` が読む表と列が同じかを見て `SCHEMA` を上げる。
"""

from __future__ import annotations

import base64
import pickle
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, NamedTuple

# 下の問い合わせが DBOS と同じ結果を返すと確かめた、表のバージョン（`dbos_migrations.version`。DBOS 3.4.0）
SCHEMA = 125


def knows(version: int | None) -> bool:
    """表のバージョンが `version` のファイルを、この読み手で読めるか。"""
    return version == SCHEMA


def open_readonly(path: Path) -> sqlite3.Connection:
    """記録のファイルを読み取り専用で開く。"""
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)


class Row(NamedTuple):
    workflow_id: str
    status: str


class Reader:
    """DBOS のクライアントの `list_workflows` と `get_event` のうち、状態の表示が使う引数だけを持つ読み手。"""

    def __init__(self, conn: sqlite3.Connection, serializer: str, restore: Callable[[Any], Any]) -> None:
        self._conn = conn
        self._serializer = serializer
        self._restore = restore

    def list_workflows(self, *, workflow_id_prefix: Sequence[str], load_input: bool = False, load_output: bool = False) -> list[Row]:
        """ID が `workflow_id_prefix` のどれかで始まる実行（順は決めない）。入力と出力は読めない。"""
        if load_input or load_output:
            raise ValueError("状態の読み手は、実行の入力と出力を読まない（durable.records_reader を使う）")
        prefixes = tuple(workflow_id_prefix)
        rows = self._conn.execute("SELECT workflow_uuid, status FROM workflow_status")
        return [Row(*row) for row in rows if row[0].startswith(prefixes)]

    def get_event(self, workflow_id: str, key: str, timeout_seconds: float = 0) -> Any:
        """実行のイベントの今の値。無ければ待たずに None。"""
        if timeout_seconds:
            raise ValueError("状態の読み手は、イベントを待たない（durable.records_reader を使う）")
        query = "SELECT value, serialization FROM workflow_events WHERE workflow_uuid = ? AND key = ?"
        row = self._conn.execute(query, (workflow_id, key)).fetchone()
        if row is None:
            return None
        return self._value(*row)

    def unread_messages(self, workflow_id: str, topic: str) -> list[Any]:
        """実行へ送られ、読まれずに残った話題 `topic` のメッセージ（送った順）。"""
        query = (
            "SELECT message, serialization FROM notifications"
            " WHERE destination_uuid = ? AND topic = ? AND consumed = 0 ORDER BY created_at_epoch_ms"
        )
        return [self._value(*row) for row in self._conn.execute(query, (workflow_id, topic))]

    def _value(self, value: str, serialization: str | None) -> Any:
        if serialization not in (None, self._serializer):  # 名前の無い値は、DBOS も渡した serializer の値として読む
            raise TypeError(f"状態の読み手が読めない形の値: {serialization}")
        return self._restore(pickle.loads(base64.b64decode(value)))


@contextmanager
def reading(path: Path, serializer: str, restore: Callable[[Any], Any]) -> Iterator[Reader]:
    """`path` を読み取り専用で開いた読み手。`serializer` は読める値の形の名前、`restore` は読んだ値に当てる関数。"""
    with closing(open_readonly(path)) as conn:
        yield Reader(conn, serializer, restore)
