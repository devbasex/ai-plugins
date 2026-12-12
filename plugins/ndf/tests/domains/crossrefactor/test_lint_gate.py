"""#4879: 静的解析の確かめ。落ちた suite の分類と、原因の組・戻す組の決め方（`lint_decide`）。"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from ndf.domains.crossrefactor import lint_decide
from ndf.domains.crossrefactor.lint_decide import LintSuite


def _suite(name: str, **extra: Any) -> dict[str, Any]:
    return {"name": name, "kind": "lint", "command": f"check {name}", **extra}


def test_lint_suites_reads_only_lint_in_order():
    raws = [
        _suite("b", scope_command="check b {paths}", paths=["src", "docs/a.md"]),
        {"name": "pytest", "command": "pytest", "scope_command": "pytest {paths}"},
        _suite("a"),
    ]
    assert lint_decide.read_lint_suites(raws) == (
        LintSuite("b", "check b", "check b {paths}", ("src", "docs/a.md")),
        LintSuite("a", "check a", None, (".",)),
    )


@pytest.mark.parametrize("raws", [None, {}, "lint", []])
def test_lint_suites_is_empty_without_suites(raws):
    assert lint_decide.read_lint_suites(raws) == ()


def test_lint_suites_skips_suites_without_command():
    raws = ["x", {"name": "a", "kind": "lint", "scope_command": "check {paths}"}, _suite("b", command=""), _suite("c")]
    assert [s.name for s in lint_decide.read_lint_suites(raws)] == ["c"]


def test_lint_suites_drops_scope_command_that_takes_no_paths():
    """`{paths}` の無い `scope_command` ではファイルごとに分けられないので、無いものとして読む。"""
    assert lint_decide.read_lint_suites([_suite("a", scope_command="check a", paths=["src"])]) == (
        LintSuite("a", "check a", None, ("src",)),
    )


@pytest.mark.parametrize(
    "side_failed, has_scope, expected",
    [
        (False, False, lint_decide.OWN),
        (False, True, lint_decide.OWN),
        (True, True, lint_decide.BY_FILE),
        (True, False, lint_decide.PRIOR),
    ],
)
def test_classify(side_failed, has_scope, expected):
    assert lint_decide.classify(side_failed, has_scope) == expected


def _find(points: list[str], first: Optional[str]) -> tuple[Optional[str], list[str]]:
    """`first` から後の点で落ちる（None ならどの点でも通る）ときの `culprit` の戻り値と、確かめた点。"""
    asked: list[str] = []

    def fails(point: str) -> bool:
        asked.append(point)
        return first is not None and points.index(point) >= points.index(first)

    return lint_decide.culprit(points, fails, lambda point: point == first), asked


@pytest.mark.parametrize("size", [1, 2, 7, 8])
def test_culprit_finds_the_first_failing_point(size):
    points = [f"c{i}" for i in range(size)]
    for first in [*points, None]:
        got, asked = _find(points, first)
        assert got == first
        # 実行は点の数を 2 進数で書いた桁数までで、同じ点を 2 度確かめない
        assert len(asked) == len(set(asked)) <= size.bit_length()


@pytest.mark.parametrize(
    "history, cause, expected",
    [
        # 各点に残る違反。a の違反を b が直して別の違反を足し、c が直し、d がまた足した: 今の違反の原因は d
        (["v1", "v2", "", "v3"], "d", "d"),
        # a の違反を b が直すと同時に別の違反を足した: 最初に落ちる a を棄却して b を確かめる
        (["v1", "v2", "v2"], "b", "b"),
        # b の違反を c が直すと同時に別の違反を足し、d・e は無関係: c だけを原因にする
        (["", "v1", "v2", "v2", "v2"], "c", "c"),
        # b の違反は d で直り、e が別の違反を足した: 確かめる数の上限（3 点）に e が入らないので決まらない
        (["", "v1", "v1", "", "v2"], "e", None),
        # 途中で落ちても今は通る
        (["v1", "v1", "", ""], None, None),
        # 違反が 2 つ残り、どの 1 つを戻しても通らない
        (["v1", "v1 v2"], None, None),
    ],
)
def test_culprit_returns_only_the_confirmed_cause(history, cause, expected):
    points = list("abcde")[: len(history)]
    left = dict(zip(points, history))
    assert lint_decide.culprit(points, lambda p: bool(left[p]), lambda p: p == cause) == expected


@pytest.mark.parametrize("size, tried", [(1, 1), (2, 2), (8, 4)])
def test_culprit_limits_the_confirmations(size, tried):
    """どの候補も棄却されるとき、確かめるのは古い順に、点の数を 2 進数で書いた桁数まで。"""
    points = [f"c{i}" for i in range(size)]
    asked: list[str] = []

    def clears(point: str) -> bool:
        asked.append(point)
        return False

    assert lint_decide.culprit(points, lambda _: True, clears) is None
    assert asked == points[:tried]


def test_culprit_without_points_asks_nothing():
    assert _find([], None) == (None, [])


def _seg(item: Optional[str], end: str, kind: str = "implement") -> dict[str, Any]:
    return {"kind": kind, "item": item, "start": f"{end}^", "end": end, "reverted": False}


def _ends(pair: tuple[list, list]) -> tuple[list[str], list[str]]:
    only, through = pair
    return [s["end"] for s in only], [s["end"] for s in through]


SEGMENTS = [_seg("I-1", "a"), _seg("I-2", "b1"), _seg("I-3", "c"), _seg("I-2", "b2"), _seg(None, "fix", "lint-fix")]


@pytest.mark.parametrize(
    "end, only, through",
    [
        ("b1", ["b2", "b1"], ["fix", "b2", "c", "b1"]),
        ("b2", ["b2", "b1"], ["fix", "b2"]),
        ("a", ["a"], ["fix", "b2", "c", "b1", "a"]),
        # 項目を持たない組（直しの組）が原因なら、その組だけ
        ("fix", ["fix"], ["fix"]),
    ],
)
def test_undo_candidates(end, only, through):
    assert _ends(lint_decide.undo_candidates(SEGMENTS, end)) == (only, through)


def test_undo_candidates_without_item_do_not_take_other_itemless_segments():
    segments = [_seg(None, "x", "lint-fix"), _seg("I-1", "a"), _seg(None, "y", "lint-fix")]
    assert _ends(lint_decide.undo_candidates(segments, "x")) == (["x"], ["y", "a", "x"])


def test_undo_candidates_is_empty_when_no_segment_ends_there():
    """終点がマージのコミットなら、原因の組が無いので何も戻さない。"""
    assert lint_decide.undo_candidates(SEGMENTS, "merge") == ([], [])
