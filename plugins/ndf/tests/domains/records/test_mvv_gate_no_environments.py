"""定義のファイル（`.ndf/environments.json`）を持たないプロジェクトの、MVV 判定が承認ゲートを省く条件の固定（#5037）。

当たらない判定の突き合わせを足しても、定義の無いプロジェクトの振る舞いは今と同じでなければならない。
正常系は `exempted` が空で `boundary` も空の「従う」の回答。突き合わせの値（`exempt_basis`）は渡さない（定義が無い）。
レッドライン・従わない判定（`not_follow`）・形の違う回答で省かないことは `tests/progress/gate/test_gate_checks.py` が確かめるので、ここでは重ねない。
"""

from __future__ import annotations

from ndf.domains.records import mvv, mvv_gate
from ndf.progress.gate.checks import MvvFacts, may_skip

SHA = "a" * 64
FACTS = MvvFacts(status="approved", current=SHA, approved=SHA, referenced=SHA, mode="standard")
FOLLOW = {"verdict": "follow", "reasons": ["Value 1 に沿う"], "boundary": [], "basis": ["Value 1"], "exempted": []}


def test_a_follow_verdict_with_an_empty_exempted_skips_the_gate_without_a_definition() -> None:
    assert may_skip(FACTS, FOLLOW, "design") == (True, [])


def test_the_skip_decision_for_a_design_gate_stays_the_same_without_a_definition() -> None:
    assert mvv_gate._skip_decision(FACTS, FOLLOW, "design", {"pace": "fast"}, recorded=True, why=[]) == (True, [])


def test_the_judge_is_told_that_everything_applies_while_no_definition_is_matched() -> None:
    """定義と突き合わせない判定の材料には、当たる範囲の条件を載せず「すべて当たる」だけを載せる（#5037）。"""
    from ndf.domains.records import environments_decide as ed

    scope = ed.block(mvv.principles_text(), ed.definition_of(None))
    material = mvv_gate._judge_inputs("design", 1, "# MVV", "未公開環境の認可だけを変える", [], scope)["material"]
    assert ed.ALL_APPLY in material and "未公開環境の中だけに残る" not in material
