"""定義のファイル（`.ndf/environments.json`）を持たないプロジェクトの、MVV 判定が承認ゲートを省く条件の固定（#5037）。

当たらない判定の突き合わせを足しても、定義の無いプロジェクトの振る舞いは今と同じでなければならない。
`exempted` が空で `boundary` も空の「従う」だけが省け、レッドラインがあれば省かない。突き合わせの値（`exempt_basis`）は
渡さない（定義が無い）。
"""

from __future__ import annotations

from typing import Any

import pytest

from ndf.domains.records import mvv_gate
from ndf.progress.gate.checks import MvvFacts, may_skip

SHA = "a" * 64
FACTS = MvvFacts(status="approved", current=SHA, approved=SHA, referenced=SHA, mode="standard")
FOLLOW = {"verdict": "follow", "reasons": ["Value 1 に沿う"], "boundary": [], "basis": ["Value 1"]}


def test_a_follow_verdict_without_redlines_skips_the_gate_without_a_definition() -> None:
    assert may_skip(FACTS, FOLLOW, "design") == (True, [])


@pytest.mark.parametrize("verdict", [{**FOLLOW, "boundary": ["C4 の削除"]}, {**FOLLOW, "verdict": "not_follow"}, {"verdict": "follow"}])
def test_the_gate_is_kept_for_redlines_or_a_verdict_that_does_not_follow(verdict: dict[str, Any]) -> None:
    skip, why = may_skip(FACTS, verdict, "design")
    assert skip is False
    assert why


def test_the_skip_decision_for_a_design_gate_stays_the_same_without_a_definition() -> None:
    assert mvv_gate._skip_decision(FACTS, FOLLOW, "design", {"pace": "fast"}, recorded=True, why=[]) == (True, [])
