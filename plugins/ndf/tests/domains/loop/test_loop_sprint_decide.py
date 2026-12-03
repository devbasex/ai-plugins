"""スプリントの閉じの判断（RF5b）。"""

from __future__ import annotations

import pytest

from ndf.domains.loop import sprint_decide as sd

PACES = ("normal", "fast", "auto")


def test_issue_2968_record_pr_zero_means_no_record() -> None:
    """--record-pr 0 を偽として読み捨てず、リリース記録なしとして組む（マーカー {queue_record} を残さない）。"""
    plan = sd.close_plan(sd.CloseFacts("fast", (sd.MERGED_BY_CHECK,), mvv=True, record_pr=0), PACES)
    assert plan.record_pr == sd.RECORD_NONE
    assert sd.VERIFY not in plan.steps
    assert sd.record_pr_of(None, sd.RECORD_FOUND) == sd.RECORD_FOUND
    assert sd.record_pr_of(12, sd.RECORD_FOUND) == "12"


def test_issue_2967_normal_pace_does_not_need_verify() -> None:
    """進め方 normal では導入の確認（pace.json の fast.verify）を要求しない。"""
    assert sd.close_plan(sd.CloseFacts("normal", (sd.MERGED_BY_CHECK,), mvv=True), PACES).verify is False
    assert sd.close_plan(sd.CloseFacts("fast", (sd.MERGED_BY_CHECK,), mvv=True), PACES).verify is True
    assert sd.close_plan(sd.CloseFacts("auto", (sd.PROMOTE,), mvv=False), PACES).verify is False
    assert sd.closing_pace("normal") == "normal"
    assert sd.verify_needed("normal", True, True, True) is False
    assert "normal" not in sd.MVV_PACES


def test_close_steps_follow_the_order() -> None:
    plan = sd.close_plan(sd.CloseFacts("auto", (sd.PROMOTE, sd.MANUAL), record_pr=None, retrospective_due=True), PACES)
    assert plan.record_pr == sd.RECORD_FOUND
    assert plan.steps == (sd.SPEC, sd.PR, sd.VERIFY, sd.DEEP_DUE, sd.RETROSPECTIVE, sd.BACKLOG, sd.MERGE, sd.CLOSE_ISSUES)
    none = sd.close_plan(sd.CloseFacts("normal", (sd.NONE,)), PACES)
    assert none.record_pr == sd.RECORD_NONE and sd.RETROSPECTIVE not in none.steps


@pytest.mark.parametrize("facts", [sd.CloseFacts("slow", (sd.NONE,)), sd.CloseFacts("fast", ()), sd.CloseFacts("fast", ("ship",))])
def test_close_plan_rejects_unknown_values(facts: sd.CloseFacts) -> None:
    with pytest.raises(sd.SprintError):
        sd.close_plan(facts, PACES)


def test_prod_version_strips_the_dev_suffix() -> None:
    assert sd.prod_version("1.3.0-dev.2") == "1.3.0"
    assert sd.prod_version(None) is None


def test_5119_a_bundle_release_closes_without_searching_the_record() -> None:
    """まとめの PR で入ったリリースは記録を持たないので、--record-pr 0 を明示しなくても記録なしとして組む（決定 5）。"""
    plan = sd.close_plan(sd.CloseFacts("auto", (sd.PROMOTE,), mvv=True, bundle=900), PACES)
    # 記録は無いが、リリース後テストはまとめの PR で行うので並びに残す
    assert plan.record_pr == sd.RECORD_NONE and sd.VERIFY in plan.steps and plan.bundle == 900
    # まとめの PR でなければこれまでどおり本番の記録から引き、明示の番号はまとめの PR の判定より先に使う
    assert sd.close_plan(sd.CloseFacts("auto", (sd.PROMOTE,), mvv=True), PACES).record_pr == sd.RECORD_FOUND
    assert sd.close_plan(sd.CloseFacts("auto", (sd.PROMOTE,), record_pr=12, bundle=900), PACES).record_pr == "12"
    # まとめでなく記録なしなら、これまでどおりリリース後テストを並べない
    assert sd.VERIFY not in sd.close_plan(sd.CloseFacts("auto", (sd.PROMOTE,), record_pr=0), PACES).steps
