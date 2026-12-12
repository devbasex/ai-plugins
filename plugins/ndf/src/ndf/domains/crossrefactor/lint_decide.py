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
            paths = raw.get("paths")
            scope = tuple(str(p) for p in paths) if isinstance(paths, list) else (".",)
            found.append(LintSuite(base.name, base.command, by_file.template if by_file else None, scope))
    return tuple(found)


def classify(side_failed: bool, has_scope: bool) -> str:
    """HEAD で落ちた suite の分類。`side_failed` は比べる側（開始時の先頭とマージした側のコミット）のどれかでも落ちたか、
    `has_scope` は `scope_command` があるか。"""
    if not side_failed:
        return OWN
    return BY_FILE if has_scope else PRIOR


def culprit(points: Sequence[str], fails: Callable[[str], bool]) -> Optional[str]:
    """古い順の点を二分探索し、違反が最初に現れる点を返す。どの点でも現れなければ None。

    返す点は、`fails` で落ちると確かめた点に限る。点がマージのコミットかは呼び手が見分ける。
    """
    low, high = 0, len(points)
    while low < high:
        middle = (low + high) // 2
        if fails(points[middle]):
            high = middle
        else:
            low = middle + 1
    return points[low] if low < len(points) else None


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
