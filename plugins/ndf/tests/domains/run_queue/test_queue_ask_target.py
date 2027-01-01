"""質問と承認待ちの対象が替わったときだけ、同じ Issue でも新しい知らせを出す（#8059）。"""

from __future__ import annotations

from typing import Any, Optional

import pytest
from ndf.domains.queue import notices, settle, shape, wait

from .test_queue_plan import MAIN, Fake, answer

PULL_9, PULL_10 = "https://github.com/o/r/pull/9", "https://github.com/o/r/pull/10"
ROW_A, ROW_B = "decide: 保存の形（A か B）", "decide: 保存の期間（1 年か 3 年）"


def _ask(question: str = "承認するか", condition: Optional[str] = None, pull: Optional[str] = None, **over: Any) -> dict[str, Any]:
    subject = {"condition": condition, "pull": pull} if condition or pull else None
    return {"issue": 5, "question": question, "why": "approval", "asks_about": subject, **over}


class Plan:
    """質問を返す判断を順に写し、そのたびに人へ知らせる計画。"""

    def __init__(self) -> None:
        self.world = Fake([])
        self.world.heads = {9: "aaa", 10: "bbb"}
        self.entry: dict[str, Any] = {**shape.new_entry(), "authors": "all"}
        self.state = {**shape.initial(), "repos": {MAIN: self.entry}}

    def judged(self, *asks: dict[str, Any]) -> int:
        """判断が `asks` を返した後までに出た知らせの数。"""
        settle.settle_answer(self.world, MAIN, self.entry, {"answer": answer(ask=list(asks))}, [])
        return self.told()

    def told(self) -> int:
        notices.notify_people(self.world, self.state, None)
        return len(self.world.notices)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (_ask(condition=ROW_A), _ask(condition=ROW_B)),
        (_ask(pull=PULL_9), _ask(pull=PULL_10)),
        (_ask(pull=PULL_9), _ask(why="information")),
    ],
    ids=["条件の行", "承認する PR", "承認から PR の無い質問"],
)
def test_質問の対象が替わると_新しい知らせが_1_回だけ出る(first: dict[str, Any], second: dict[str, Any]) -> None:
    plan = Plan()
    assert [plan.judged(first), plan.judged(second), plan.judged(second), plan.judged()] == [1, 2, 2, 2]


def test_同じ_PR_でも設計のバージョンが替わってもう一度質問すると_新しい知らせが_1_回だけ出る() -> None:
    plan = Plan()
    first = plan.judged(_ask(pull=PULL_9))
    before = wait.told_of(plan.state)["asks"]
    plan.world.heads[9] = "ccc"  # 設計を直した
    again = _ask("直した設計を承認するか", pull=PULL_9)
    assert [first, plan.judged(again), plan.judged(again)] == [1, 2, 2]
    assert wait.told_of(plan.state)["asks"] != before  # オーガナイザーの待ちも、前と違う質問として伝える


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (_ask("A か", condition=ROW_A, pull=PULL_9), _ask("A でよいか", condition=f" {ROW_A} ", pull=PULL_9)),
        (_ask("A か", condition=ROW_A, pull=PULL_9), _ask("A でよいか", pull=PULL_9)),
        (_ask("A か", condition=ROW_A, pull=PULL_9), _ask("A でよいか")),
        (_ask("どちらか"), _ask("どちらにするか")),
    ],
    ids=["同じ対象", "対象の一部を書き落とした", "対象を書き落とした", "対象の無い質問"],
)
def test_AI_が文の言い回しだけを変えても_新しい知らせは出ない(first: dict[str, Any], second: dict[str, Any]) -> None:
    plan = Plan()
    assert [plan.judged(first), plan.judged(second)] == [1, 1]
    assert plan.entry["asks"][0]["question"] == second["question"]


def test_PR_の先頭を読めない周は_設計が替わったと知らせない() -> None:
    plan = Plan()
    plan.judged(_ask(pull=PULL_9))
    plan.world.heads = {}
    assert plan.judged(_ask("もう一度", pull=PULL_9)) == 1


def test_承認待ちは_PR_か先頭のコミットが替わったときだけ_新しい知らせが_1_回出る() -> None:
    plan = Plan()
    counts = []
    for question, pull, head in (
        ("承認するか", PULL_9, "aaa"),
        ("承認してよいか", PULL_9, "aaa"),  # 文だけ
        ("承認するか", PULL_9, "ccc"),
        ("承認するか", PULL_10, "ccc"),
        ("承認するか", PULL_10, "ccc"),
    ):
        plan.entry[shape.APPROVALS] = [{"issue": 5, "question": question, "approval": {"pulls": [pull], "head": head}}]
        counts.append(plan.told())
    assert counts == [1, 1, 2, 3, 3]
