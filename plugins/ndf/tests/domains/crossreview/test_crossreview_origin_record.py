"""差分の起点にするラウンド（`scope_decide.origin_record`）の席・比較元のブランチ・同じ PR かの確かめ（#3780・#3702・#3955）。"""

from __future__ import annotations

from typing import Optional

import pytest

from ndf.domains.crossreview import scope_decide
from ndf.domains.crossreview import finish_decide as fin

BRANCH = scope_decide.MVV_BRANCH
APPROVED = "approved:10:a:c"


def _record(**changed: object) -> dict:
    return {"round": 1, "head": "h1", "base": "b1", "reviewers": ["codex", "kiro"], "verdict": "changes_required", **changed}


def _origin(row: dict, basis: scope_decide.Basis) -> Optional[dict]:
    return scope_decide.origin_record({"rounds": [row]}, basis)


@pytest.mark.parametrize(
    ("recorded", "now", "used"),
    [
        # 比較元のブランチを確かめない起動は、記録の比較元を見ない
        ({"mvv": {BRANCH: "main"}}, None, True),
        ({}, None, True),
        ({"mvv": {BRANCH: "main"}}, "main", True),
        # 比較元が変わった・記録が無い・MVV の記録の形が違うときは全差分にする（#3702）
        ({"mvv": {BRANCH: "develop"}}, "main", False),
        ({}, "main", False),
        ({"mvv": "main"}, "main", False),
        ({"mvv": {"id": APPROVED}}, "main", False),
    ],
)
def test_origin_needs_the_same_base_branch(recorded: dict, now: Optional[str], used: bool) -> None:
    row = _record(**recorded)
    assert (_origin(row, scope_decide.Basis(base_branch=now)) == row) is used


def test_origin_ignores_the_mvv_and_its_check_even_with_the_same_base_branch() -> None:
    """比較元が同じなら、MVV の値・根拠の確かめ・比較基点・重点・ユニットの指示が違っても起点にする。"""
    row = _record(mvv={BRANCH: "main", "id": "approved:1:x:y"}, focus=["前"], unit="u1", **{fin.MVV_CHECKED: False})
    now = scope_decide.Basis("b9", ("codex",), ("今",), APPROVED, unit="u2", base_branch="main")
    assert _origin(row, now) == row


@pytest.mark.parametrize(
    ("seats", "stand_in", "used"),
    [
        (None, False, True),
        ((), False, True),
        (("codex",), False, True),
        (("codex", "kiro"), False, True),
        (("codex", "agy"), False, False),
        # 埋めた席は、代わりの割り当てを許すときだけ欠けた相手役として数える（#3955）
        (("codex", "agy"), True, True),
        (("codex", "kiro", "agy"), True, False),
    ],
)
def test_origin_needs_every_current_seat_to_have_read(seats: Optional[tuple], stand_in: bool, used: bool) -> None:
    row = _record(reviewers=["codex", "kiro"], filled=[{"seat": "kiro", "for": "agy", "reason": "欠け"}])
    assert (_origin(row, scope_decide.Basis(reviewers=seats, stand_in=stand_in)) == row) is used


@pytest.mark.parametrize(
    ("recorded", "basis", "used"),
    [
        # 読んだ PR は大文字小文字を区別せずに照らす
        ({"pr": "Owner/Repo#1"}, scope_decide.Basis(pr="owner/repo#1"), True),
        ({"pr": "o/r#2"}, scope_decide.Basis(pr="o/r#1"), False),
        # PR の記録の無いラウンドは、PR の確認を求めない起動だけ合う
        ({}, scope_decide.Basis(pr="o/r#1"), False),
        ({}, scope_decide.Basis(pr="o/r#1", pr_optional=True), True),
        ({"pr": "o/r#2"}, scope_decide.Basis(pr="o/r#1", pr_optional=True), False),
        # PR 番号は番号の記録を先に見て、無ければ読んだ PR から取る
        ({"pr_number": 3, "pr": "o/r#1"}, scope_decide.Basis(number=3), True),
        ({"pr_number": 3, "pr": "o/r#3"}, scope_decide.Basis(number=1), False),
        ({"pr": "o/r#3"}, scope_decide.Basis(number=3), True),
        ({"pr": "o/r#3"}, scope_decide.Basis(number=4), False),
        # 番号を特定できないラウンドは、巻き直し後でなければ同じ PR とみなす
        ({}, scope_decide.Basis(number=3), True),
        ({"pr": "o/r#x"}, scope_decide.Basis(number=3), True),
        ({}, scope_decide.Basis(number=3, rewound=True), False),
        ({"pr_number": 3}, scope_decide.Basis(number=3, rewound=True), True),
        # 番号が合っても、読んだ PR が違えば合わない
        ({"pr_number": 3, "pr": "o/r#9"}, scope_decide.Basis(pr="o/r#3", number=3), False),
    ],
)
def test_origin_needs_the_same_pr(recorded: dict, basis: scope_decide.Basis, used: bool) -> None:
    row = _record(**recorded)
    assert (_origin(row, basis) == row) is used


def test_origin_checks_the_last_round_read_by_all_only() -> None:
    """照らすのは相手役の全員が読めた最後のラウンドだけで、合わなければ前のラウンドへ戻らない。"""
    old = _record(mvv={BRANCH: "main"})
    last = _record(head="h2", round=2, mvv={BRANCH: "develop"})
    skipped = _record(head="h3", round=3, verdict=fin.INCOMPLETE_REVIEWERS, mvv={BRANCH: "main"})
    assert scope_decide.origin_record({"rounds": [old, last, skipped]}, scope_decide.Basis(base_branch="main")) is None
    assert scope_decide.origin_record({"rounds": [old, last, skipped]}, scope_decide.Basis(base_branch="develop")) == last


def test_origin_is_not_dropped_by_a_different_end_of_what_was_left_out() -> None:
    """差し引いた変更の終わりが今回と違っても、戻らない（祖先の確かめに回す）なら起点にする。収束の再利用とは違う。"""
    row = _record(pr="o/r#1", left_out="b0", mvv={BRANCH: "main", "id": APPROVED})
    now = scope_decide.Basis("b1", pr="o/r#1", base_branch="main", left_out="b9")
    assert _origin(row, now) == row
    assert scope_decide.same_review(row, now) is False
