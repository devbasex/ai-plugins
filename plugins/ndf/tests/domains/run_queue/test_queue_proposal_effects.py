"""Vision への提案から作ったものの効き目（#7962）: `ndf run` の記録から AI を呼ばずに測り、Issue と提案の台帳に残し、次の提案の回へ渡す。

提案の台帳は一時の git の本物、Issue の管理先と `ndf run` の記録だけを偽物にする。"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import proposal_effects, proposal_ledger, proposal_run, proposals, verify_results
from ndf.domains.queue.proposal_ledger import State
from ndf.domains.run import remeasure
from ndf.domains.run import start_conditions as sc

from .test_queue_proposals import Desk, desk, repo  # noqa: F401 fixture も持ち込む
from .test_queue_verify import CONTEXT, Issues, _body

METRIC = "lead_seconds_median"
ROW = remeasure.dated(
    str(proposal_run.measure_row({"measure": {"metric": METRIC}, "expected_change": {"now": "7200", "to": "3600"}})), date(2026, 12, 4)
)


@pytest.fixture
def filed(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> tuple[Desk, Issues]:  # noqa: F811
    """「作る」と選んだ提案が Issue 101 になり、リリースから 14 日たった所。AI を呼べば落ちる。"""
    desk.turn()
    desk.answer("1 作る、2 作らない、3 作らない")
    desk.observe()
    issues = Issues({101: _body(ROW)})
    monkeypatch.setattr(type(desk.world), "_issues", lambda _self, _main: issues)
    monkeypatch.setattr(type(desk.world), "_verify_context", _context, raising=False)
    monkeypatch.setattr(proposal_run, "call_ai", lambda *_a: pytest.fail("AI を呼んだ"))
    monkeypatch.setattr(proposal_run.report, "issue_records", lambda _folder: [])
    monkeypatch.setattr(proposal_run.reverts, "marked", lambda items, _main: (items, None))
    return desk, issues


def _context(_self: Any, main: str) -> dict[str, Any]:
    return {**CONTEXT, "note_effect": lambda *given: proposal_ledger.note_effect(Path(main), *given)}


def _records(monkeypatch: pytest.MonkeyPatch, seconds: float, merged: int = 3) -> None:
    """直近にマージした Issue が `merged` 件で、着手からマージまでがどれも `seconds` 秒の記録。"""
    row = {"week": "9999-W01", "lead_seconds": seconds, "pr_to_merge_seconds": 60, "usd": 3.0, "causes": [], "reverted_by": None}
    monkeypatch.setattr(proposal_run.outcome, "recorded_rows", lambda _folder: [row] * merged)


def _measure(made: Desk) -> dict[str, Any]:
    found: dict[str, Any] = made.world.measure_effect(str(made.main), {"issue": 101, "text": ROW})
    return found


def _made(made: Desk) -> proposal_ledger.Proposal:
    (found,) = [p for p in made.rows() if p.issue == 101]
    return found


@pytest.mark.parametrize(
    ("seconds", "merged", "state", "word"),
    [
        (3600, 3, State.EFFECTIVE, "通った"),
        (3601, 3, State.INEFFECTIVE, "通らなかった"),
        (3600, 2, State.UNMEASURED, "測れなかった"),  # マージした Issue が少ない
        (3600, 0, State.UNMEASURED, "測れなかった"),  # 値が無い
    ],
)
def test_提案の時と同じ集め方で測り_前後の値を_Issue_と提案の台帳に残して行を済ませる(
    filed: tuple[Desk, Issues], monkeypatch: pytest.MonkeyPatch, seconds: float, merged: int, state: State, word: str
) -> None:
    made, issues = filed
    _records(monkeypatch, seconds, merged)
    got = _measure(made)
    event = _made(made).events[-1]
    assert (event["state"], event["value"]) == (state, seconds if merged else None)
    said = str(sc.section_text(issues.bodies[101], verify_results.RESULTS))
    assert said.startswith(f"- {word}: ") and event["reason"] in said and event["reason"] in got["effect"]
    assert merged == 0 or all(text in said for text in ("7200", str(seconds), f"{merged} 件"))
    assert (101 in issues.closed, issues.filed) == (True, [])


def test_同じ行をもう一度測っても_提案の台帳の効き目は_1_つだけ残る(filed: tuple[Desk, Issues], monkeypatch: pytest.MonkeyPatch) -> None:
    made, _issues = filed
    _records(monkeypatch, 3600)
    _measure(made)
    _measure(made)
    assert [e["state"] for e in _made(made).events].count(State.EFFECTIVE) == 1


def test_提案の台帳に無い_Issue_の行は_測れなかったと書いて外す() -> None:
    got = proposal_effects.measured_answer(None, {METRIC: 1.0}, 9)
    assert got["result"] == verify_results.UNMEASURED


def test_効き目の無かったものは_元の_Issue_が閉じていても_次の回の質問の先頭に_1_度だけ消す提案として載る(
    filed: tuple[Desk, Issues], monkeypatch: pytest.MonkeyPatch
) -> None:
    made, issues = filed
    _records(monkeypatch, 9000)
    _measure(made)
    assert 101 in issues.closed
    title = _made(made).title
    (made.main / ".ndf" / "settings.json").write_text(
        '{"version": 1, "queue": {"proposal_interval_seconds": 0.000001}, "features": {"vision_proposals": true}}', encoding="utf-8"
    )
    made.turn()
    (question,) = made.asks()
    first = question[proposals.ABOUT][0]
    assert title in first["title"] and "を消す" in first["title"]
    assert proposal_run.materials_of.AT_MOST in first["body"] and f"check: {remeasure.RECORDS}: " in first["body"]
    assert _made(made).state == State.FOLLOWED
    assert [p.title for p in made.rows() if p.state == State.ASKED and p.origin == 101] == [first["title"]]
