"""静的解析の失敗の分類と、原因の組・戻す組の決め方。純粋な関数だけを置く（#4879）。

- 静的解析の suite（`kind` が `lint`）は `testing/scoped.lint_suites` で選び、ファイルごとに打つための値を足して読む
- HEAD で落ちた suite は、この実行の変更によるもの・ファイルごとに分けるもの・前からのものに分ける
- 組は状態の `segments` の 1 件（`{kind, item, start, end, reverted}`）で、並びは古い順である
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from ndf.testing import scoped

# 落ちた suite の分類: 比べる側で通るので自分の違反・ファイルごとに分ける・前からの失敗
OWN = "own"
BY_FILE = "by_file"
PRIOR = "prior"

Segment = Mapping[str, Any]


@dataclass(frozen=True)
class LintSuite:
    """静的解析の suite 1 件: 名前・全体を打つ `command`・ファイルを入れて打つ `scope_command`（`{paths}` が無ければ
    None）・対象の `paths`（省けば `.`）。"""

    name: str
    command: str
    scope_command: Optional[str]
    paths: tuple[str, ...]


def read_lint_suites(raws: Any) -> tuple[LintSuite, ...]:
    """設定の `test.suites` のうち、`kind` が `lint` で `command` を持つ suite を設定の順に返す。無ければ空。"""
    found = []
    for raw in raws if isinstance(raws, list) else []:
        for base in scoped.lint_suites({"suites": [raw]}):
            by_file = scoped.suite_of(raw)
            template = by_file.template if by_file else None
            found.append(LintSuite(base.name, base.command, template, scoped.scope_of_suite(raw)))
    return tuple(found)


def classify(side_failed: bool, has_scope: bool) -> str:
    """HEAD で落ちた suite の分類。`side_failed` は比べる側（開始時の先頭とマージした側のコミット）のどれかでも落ちたか、
    `has_scope` は `scope_command` があるか。"""
    if not side_failed:
        return OWN
    return BY_FILE if has_scope else PRIOR


def culprit(points: Sequence[str], fails: Callable[[str], bool], clears: Callable[[str], bool]) -> Optional[str]:
    """古い順の点を二分探索して原因の候補を選び、今の違反の原因と確かめられた点だけを返す。

    `fails` は、その点で検査が落ちるか。`clears` は、その点で終わる組の項目だけを今の HEAD から戻すと検査が通るか。
    途中の点の合否だけでは、すでに直った別の違反と今の違反を見分けられないので、候補を `clears` で確かめる。
    二分探索が選んだ点の直前は、検査が通る点か開始時の先頭なので、今の違反の原因は選んだ点か、それより後にある。
    そこで、選んだ点から古い順に `clears` を実行し、最初に真になった点を返す。実行を増やしすぎないよう、確かめる点は
    二分探索の回数の上限（点の数を 2 進数で書いた桁数）までにする。どれも偽か、候補が無ければ None（原因は決まらない）。
    """
    low, high = 0, len(points)
    while low < high:
        middle = (low + high) // 2
        if fails(points[middle]):
            high = middle
        else:
            low = middle + 1
    candidates = points[low : low + len(points).bit_length()]
    return next((point for point in candidates if clears(point)), None)


def undo_candidates(segments: Sequence[Segment], end: str) -> tuple[list[Segment], list[Segment]]:
    """`end` で終わる組を原因の組とし、戻す組の 2 つの並びを新しい順で返す。当たる組が無ければどちらも空。

    - 1 つ目: 原因の項目の組だけ（原因の組が項目を持たなければ、その組だけ）
    - 2 つ目: 一番新しい組から原因の組まで（1 つ目の打ち消しが衝突したときに使う）

    `segments` は残る自分の組（打ち消した組と `kind` が `revert` の組を除いたもの）を渡す。
    """
    at = next((i for i, s in enumerate(segments) if s["end"] == end), None)
    if at is None:
        return [], []
    cause = segments[at]
    item = cause["item"]
    only = [cause] if item is None else [s for s in reversed(segments) if s["item"] == item]
    return only, list(reversed(segments[at:]))
