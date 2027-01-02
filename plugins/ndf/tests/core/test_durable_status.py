"""状態の表示のための、DBOS を import しない読み手（`durable_status`。#8206）が、DBOS で読んだときと同じ結果を返す。"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from ndf.core import durable, durable_calls, durable_status

KEY = "data"
TOPIC = "talk"


@durable.workflow
def recorded(data: dict) -> None:
    durable_calls.set_event(KEY, data)


@pytest.fixture
def url(tmp_path: Path) -> str:
    """実行 3 つと、読まれていないメッセージ 3 つ（話題は 2 つ）を持つ記録。DBOS は閉じてある。"""
    made = durable.run_url(tmp_path, "status")
    durable.launch(made, "status")
    try:
        durable.start(recorded, "issue-1-1", {"題": "一", "times": [1, None]})
        durable.start(recorded, "issue-12-1", {"題": "二"})
        durable.start(recorded, "other-1", {})
        for text in ("先", "後"):
            durable.send("issue-1-1", {"text": text}, TOPIC)
        durable.send("issue-1-1", {"text": "別の話題"}, "other")
    finally:
        durable.shutdown()
    return made


def _seen(reader) -> tuple[set[tuple[str, str]], list[object]]:
    rows = reader.list_workflows(workflow_id_prefix=["issue-1-", "other-"], load_input=False, load_output=False)
    events = [reader.get_event(name, KEY, timeout_seconds=0) for name in ("issue-1-1", "issue-12-1", "no-such-run")]
    return {(r.workflow_id, r.status) for r in rows}, events


def _set_schema(url: str, version: int) -> None:
    path = durable.locks.sqlite_path(url)
    assert path is not None
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE dbos_migrations SET version = ?", (version,))


def test_直に読む表のバージョンは_入れてある_DBOS_のものと同じ() -> None:
    """落ちたら、DBOS の表が変わった。`durable_status` の説明のとおりに確かめて `SCHEMA` を上げる（上げるまでは DBOS で読み、遅い）。"""
    assert durable_status.SCHEMA == durable.DBOS_SCHEMA


def test_直に読んだ実行とイベントは_DBOS_で読んだものと同じ(url: str) -> None:
    with durable.status_reader(url) as direct:
        assert isinstance(direct, durable_status.Reader)
        found = _seen(direct)
    with durable.records_reader(url) as client:
        assert found == _seen(client)
    assert found == ({("issue-1-1", "SUCCESS"), ("other-1", "SUCCESS")}, [{"題": "一", "times": [1, None]}, {"題": "二"}, None])


def test_表のバージョンが違う記録は_DBOS_で読んで同じ結果を返す(url: str) -> None:
    with durable.status_reader(url) as direct:
        expected = _seen(direct)
    _set_schema(url, durable_status.SCHEMA + 1)
    with durable.status_reader(url) as reader:
        assert not isinstance(reader, durable_status.Reader)
        assert _seen(reader) == expected


@pytest.mark.parametrize("version", [durable_status.SCHEMA, durable_status.SCHEMA + 1], ids=["直に読む", "DBOSで読む"])
def test_読まれていないメッセージは_どちらの読み方でも送った順に返る(url: str, version: int) -> None:
    _set_schema(url, version)
    assert durable.unread_messages(url, "issue-1-1", TOPIC) == [{"text": "先"}, {"text": "後"}]
