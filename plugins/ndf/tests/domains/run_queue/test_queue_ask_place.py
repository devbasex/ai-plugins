"""質問の保存先と、計画の記録の時刻の現状固定: 読むだけではフォルダを作らず、反映の結果は質問の隣に 1 回だけ残り、時刻は秒までの UTC で書く。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from ndf.core import places
from ndf.domains.ask import files
from ndf.domains.queue import (
    decisions,
    proposal_asks,
    proposals,
    setting_patrol_world,
    shape,
    status,
    stocktake,
    stocktake_asks,
    verifications,
)

from .test_queue_intake import main  # noqa: F401

READERS: dict[str, Callable[[Path], Any]] = {
    "決めること": lambda repo: decisions.unapplied_decisions(str(repo)),
    "検証リクエスト": lambda repo: list(verifications.waiting_requests(str(repo))),
    "提案": proposal_asks.asked_proposals,
    "棚卸し": lambda repo: stocktake_asks.take_approved(str(repo)),
    "設定の見回り": lambda repo: setting_patrol_world.SettingPatrolOps().settings_settled(str(repo), "x"),
    "状態の表示": lambda _repo: status._unsettled_questions(),
}


@pytest.mark.parametrize("reader", READERS)
def test_質問を出していないリポジトリを読んでも_空が返り_保存先のフォルダは作られない(main: Path, reader: str) -> None:  # noqa: F811
    assert not READERS[reader](main)
    assert not places.resolve("ndf-ask", main).exists()


def test_回答の反映は_1_回だけ行われ_結果が質問と同じ保存先に残る(main: Path) -> None:  # noqa: F811
    question, changed = {"id": "q1"}, {"issue": 7}
    places.prepare("ndf-ask", main)
    assert verifications.apply_once(str(main), question, lambda *_given: changed) == changed
    assert files.question_file(places.resolve("ndf-ask", main), files.APPLIED, "q1").read_text(encoding="utf-8") == '{"issue": 7}'
    assert verifications.apply_once(str(main), question, lambda *_given: pytest.fail("2 回目の反映")) is None


def _proposals_started(state: dict[str, Any]) -> str:
    proposals.settle_proposals_launch(state, "m", None)
    return str(state["repos"]["m"][shape.DISCOVER_RUN]["at"])


def _stocktake_failed(state: dict[str, Any]) -> str:
    state["repos"]["m"][shape.STOCKTAKE_RUN] = {"state": "due", "since": None}
    stocktake.settle_launch(state, "m", "起動の失敗")
    return str(state["repos"]["m"][shape.STOCKTAKE_LAST]["at"])


@pytest.mark.parametrize("written", [_proposals_started, _stocktake_failed])
def test_提案と棚卸しの記録の時刻は_秒までの_UTC_で書く(written: Callable[[dict[str, Any]], str]) -> None:
    state = shape.initial()
    state["repos"]["m"] = {**shape.new_entry(), "name": "o/r"}
    at = datetime.fromisoformat(written(state))
    assert at.utcoffset() == timedelta(0) and at.microsecond == 0
