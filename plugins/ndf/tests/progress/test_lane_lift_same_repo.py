"""マージで解けるファイルの一覧を、計画のリポジトリのレーンどうしにだけ当てる判定の今の振る舞い（I-007 の前に固定する）。

外す判断（`lift._lift_basis`）・I13（`rules.plan_errors`）・知らせの材料の判定し直し（`rules.pair_solvable`）が、
どの組で一覧を当て、どの組で当てないかを固定する。
"""

from __future__ import annotations

import pytest

from ndf.progress import lane
from ndf.progress.lane import lift, rules
from ndf.progress.lane.merge_files import build_merge_files
from ndf.progress.lane.types import DefaultAfter

MD = "docs/a/x.md"
PLAN_REPO = "o/r"
OTHER = "o/other"


def _view(repos, *, merge=(MD,), after_b=("a/r1",)):
    """レーン a・b はどちらも MD を触り、b は a/r1 の後に足されている。`repos` はレーン名 → `repo`（None は定義しない）。"""
    specs = {
        "a": lane.LaneSpec("a", "p-a", "sprint", (MD,), repo=repos["a"]),
        "b": lane.LaneSpec(
            "b",
            "p-b",
            "sprint",
            (MD,),
            after=after_b,
            repo=repos["b"],
            default_after=tuple(DefaultAfter("r1", r) for r in after_b),
        ),
    }
    return lane.PlanView("p", "p", "running", (), {}, None, specs, repo=PLAN_REPO, merge_files=build_merge_files(merge))


def _rows(view):
    return {n: [lane.LaneRow("r1", {"kind": "sprint", "issues": []}, "pending")] for n in view.lanes}


CANDIDATE = lift.LiftCandidate("b", "r1", "a/r1")


@pytest.mark.parametrize(
    ("repos", "why"),
    [
        ({"a": None, "b": None}, lift.LISTED),
        ({"a": PLAN_REPO, "b": None}, lift.LISTED),
        ({"a": PLAN_REPO, "b": PLAN_REPO}, lift.LISTED),
        ({"a": OTHER, "b": OTHER}, None),
        ({"a": OTHER, "b": None}, None),
        ({"a": None, "b": OTHER}, None),
    ],
    ids=["both-undeclared", "one-declares-plan-repo", "both-declare-plan-repo", "both-other", "a-other", "b-other"],
)
def test_lift_basis_applies_the_list_only_when_both_lanes_are_in_the_plan_repo(repos, why):
    view = _view(repos)
    assert lift._lift_basis(view, _rows(view), CANDIDATE) == why
    assert lift.lift_candidates(view, _rows(view)) == ([CANDIDATE] if why is not None else [])


def test_lift_basis_without_a_list_keeps_the_pair_even_in_the_plan_repo():
    view = _view({"a": None, "b": None}, merge=())
    assert lift._lift_basis(view, _rows(view), CANDIDATE) is None


@pytest.mark.parametrize(
    ("repos", "i13"),
    [
        ({"a": None, "b": None}, False),
        ({"a": PLAN_REPO, "b": None}, False),
        ({"a": OTHER, "b": OTHER}, True),
    ],
    ids=["plan-repo", "declared-plan-repo", "other-repo"],
)
def test_plan_errors_drop_listed_overlaps_only_in_the_plan_repo(repos, i13):
    view = _view(repos, after_b=())
    errors = rules.plan_errors(view, _rows(view))
    assert any("I13" in e for e in errors) is i13


def test_plan_errors_keep_listed_overlaps_when_the_list_is_empty():
    view = _view({"a": None, "b": None}, merge=(), after_b=())
    assert any("I13" in e for e in rules.plan_errors(view, _rows(view)))


@pytest.mark.parametrize(("same_repo", "solvable"), [(True, True), (False, False)])
def test_merge_and_pair_solvable_count_the_list_only_for_the_same_repo(same_repo, solvable):
    view = _view({"a": None, "b": None})
    touch = rules.Touch(MD, True)
    assert rules.merge_solvable(view.merge_files, touch, touch, same_repo) is solvable
    side = {"value": MD, "literal": True}
    assert rules.pair_solvable(view, {"label": "x", "a": side, "b": side, "same_repo": same_repo}) is solvable
