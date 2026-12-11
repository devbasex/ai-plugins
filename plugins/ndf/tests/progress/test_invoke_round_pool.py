"""レビューの起動に付けるラウンドの区分（`--round-pool`）と変更要求の回数（`--gate-rejections`）の単体テスト
（`test_invoke.py` から分けた）。"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from ndf.progress import folding, invoke, model, plan_runs

_AT = datetime(2026, 12, 10, tzinfo=UTC)


def _answered(seq: int, answer: str, *, late: bool = False) -> model.Event:
    payload = {"answer": answer, "kind": invoke.LISTEN, "step": "gate", "notes": "直して"} | ({"late": True} if late else {})
    return model.Event(seq, _AT, model.EventDraft(folding.ANSWERED, "human", "設計", payload=payload, rev=1))


def test_request_changes_counts_up_the_rejections_and_a_reopen_keeps_them():
    # #5108 の受け入れ条件 3・I3: 変更要求で 1 つ上がり、開き直しでも、待っていない工程への回答（late）でも変わらない
    prog = folding.StepProgress()
    prog.see(_answered(1, folding.REQUEST_CHANGES))
    assert (prog.generation, prog.rejections) == (1, 1)
    prog.see(model.Event(2, _AT, model.EventDraft(folding.REOPENED, "conductor", "設計", reason="r", rev=1)))
    assert (prog.generation, prog.rejections) == (2, 1)
    prog.see(_answered(3, folding.REQUEST_CHANGES, late=True))
    prog.see(_answered(4, invoke.APPROVED))
    assert prog.rejections == 1
    prog.see(_answered(5, folding.REQUEST_CHANGES))
    assert (prog.generation, prog.rejections) == (3, 2)


def test_pool_args_carry_the_rejections_after_the_round_pool():
    # #5108 の決定 2: 区分の名前に続けて変更要求の回数を渡す。回数が 0 でも渡し、区分の名前が無ければ何も付けない
    run_ = invoke.StageRun("plan", "impl", {}, (), "", "s", stage_id="d", generation=2, resets=0, rejections=1)
    assert run_.pool_args == ("--round-pool", "d.g2.r0", "--gate-rejections", "1")
    assert replace(run_, rejections=0).pool_args[-2:] == ("--gate-rejections", "0")
    assert invoke.StageRun("plan", "impl", {}, (), "", "s", rejections=3).pool_args == ()


@pytest.mark.parametrize(
    ("review", "by_default", "added"),
    [
        (["my-review"], False, False),
        (["ndf", "cross-review", "run", "--round-pool", "mine"], False, False),  # 設定の起動は、並びが同じ形でも触らない
        (["ndf", "cross-review", "run"], True, True),
    ],
)
def test_round_pool_is_added_only_to_the_default_launch(review, by_default, added):
    # #5042 の決定 4: 起動の並びの形でなく、既定の起動を組んだかで決める
    run_ = invoke.StageRun("plan", "impl", {}, (), "", "s", stage_id="document-review", generation=2, resets=1)
    expected = {"review": [*review, "--round-pool", "document-review.g2.r1", "--gate-rejections", "0"]} if added else {}
    assert plan_runs.pool_values(run_, {"review": review}, by_default=by_default) == expected


def test_the_round_pool_name_changes_with_each_reentry_of_the_stage():
    # 世代（変更要求・開き直し）と戻し回数（読み手役の戻し）の全組み合わせで名前が変わり、同じ入りなら同じ名前になる。リポジトリは作らない
    names = {
        plan_runs.pool_name(invoke.StageRun("plan", "impl", {}, (), "", "s", stage_id="d", generation=g, resets=r))
        for g in (0, 1)
        for r in (0, 1)
    }
    assert names == {"d.g0.r0", "d.g0.r1", "d.g1.r0", "d.g1.r1"}
    assert plan_runs.pool_name(invoke.StageRun("plan", "impl", {}, (), "", "s")) == ""


def test_unit_review_command_gets_the_round_pool_only_when_it_is_the_default():
    # #5042: ユニットの経路も、既定の起動だけに区分の名前を足し、設定（workflow.launch.review）の起動は触らない
    from ndf.progress import units_invoke

    run_ = invoke.StageRun("plan", "impl", {}, (), "", "s", stage_id="implement", generation=1, resets=0)
    default = units_invoke._review_command({}, "origin/develop", run_)
    assert default[-4:] == ("--round-pool", "implement.g1.r0", "--gate-rejections", "0")
    held = {"workflow": {"launch": {"review": ["ndf", "cross-review", "run"]}}}
    assert units_invoke._review_command(held, "origin/develop", run_) == ("ndf", "cross-review", "run")
