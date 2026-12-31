"""`ndf supervisor` のテストが共有する後始末。"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from ndf.domains.queue import plan
from ndf.domains.run import issue_gate
from ndf.domains.run.record import stop_dbos  # `record.stop_dbos` を差し替えるテストの後でも本物を呼ぶ

from ._admission_case import Case, make_case


@pytest.fixture(autouse=True)
def _close_dbos() -> Iterator[None]:
    """DBOS を閉じる。開いたままだと、裏のスレッドが同じプロセスの後のテストの中で動き続け、差し替えた `time.sleep` を呼んで落とす（#7817）。

    DBOS のログのハンドラは最初の起動のときの標準エラーを持ち続けるので、`capsys` が閉じた出力先も次のテストへ渡さない。
    `stop_dbos` は呼び手が直接呼んだ周を待たないので、計画を回したままのスレッドを残したテストは、次のテストを壊す前にここで落とす（#7835）。"""
    before = set(threading.enumerate())
    yield
    stop_dbos()
    logging.getLogger("dbos").handlers.clear()
    left = [t for t in threading.enumerate() if t not in before]
    for thread in left:
        thread.join(5)  # 終わりかけのスレッドは待つ
    assert [t.name for t in left if t.is_alive()] == [], "テストがスレッドを残した"


@pytest.fixture(autouse=True)
def _judge_without_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    """判断の最短の間隔（#6185）と、要望をまとめる間（#7197）を 0 にし、周を続けて流すテストが間隔を待たない。間隔を確かめるテストは上書きする。"""
    real = plan.limits.seconds
    monkeypatch.setattr(plan.limits, "seconds", lambda name: 0 if name in (plan.JUDGE_INTERVAL, plan.WISH_GATHER) else real(name))


@pytest.fixture(autouse=True)
def _without_issue_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """計画に入れる前の Issue の検証（#7597）は、題と本文の履歴を持つ管理先を使う `test_queue_admission` などが、守りを On に戻して確かめる。"""
    monkeypatch.setattr(issue_gate, "is_on", lambda _main: False)


@pytest.fixture
def case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Case:
    return make_case(tmp_path, monkeypatch)
