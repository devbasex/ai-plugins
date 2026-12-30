"""`ndf supervisor` のテストが共有する後始末。"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from ndf.domains.queue import plan
from ndf.domains.run import issue_gate

from ._admission_case import Case, make_case


@pytest.fixture(autouse=True)
def _forget_dbos_handlers() -> Iterator[None]:
    """DBOS のログのハンドラは最初の起動のときの標準エラーを持ち続ける。`capsys` が閉じた出力先を次のテストへ渡さない。"""
    yield
    logging.getLogger("dbos").handlers.clear()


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
