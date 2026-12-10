"""記録の時刻をマージの時刻と比べて「前・前後が決まらない・後」に分ける規則を、`_split_at_merge` で組み合わせごとに固定する。

同じ規則（時刻が読めない・マージの時刻が無い・同じ秒は「決まらない」、より前は「前」、より後は「後」）を使う `pick_send`・
`send_unsettled`・`anchor_candidates` の境界は test_ci_plain_records で確かめる。
"""

from __future__ import annotations

from typing import Optional

import pytest

from ndf import ci_queue_merged
from ndf.adapters.github import Authored

_MERGED_AT = "2026-11-30T00:00:10Z"

BEFORE, UNORDERED, AFTER = "before", "unordered", "after"

# (記録の作成時刻, マージの時刻, 分類)
_CASES = [
    pytest.param("2026-11-30T00:00:09Z", _MERGED_AT, BEFORE, id="1秒前"),
    pytest.param("2026-11-30T00:00:09.5Z", _MERGED_AT, BEFORE, id="1秒未満の前"),
    pytest.param("2026-11-30T09:00:09+09:00", _MERGED_AT, BEFORE, id="別のタイムゾーンで前"),
    pytest.param(_MERGED_AT, _MERGED_AT, UNORDERED, id="同じ秒"),
    pytest.param("2026-11-30T09:00:10+09:00", _MERGED_AT, UNORDERED, id="別のタイムゾーンで同じ時刻"),
    pytest.param("", _MERGED_AT, UNORDERED, id="作成時刻が空"),
    pytest.param("not-a-time", _MERGED_AT, UNORDERED, id="作成時刻が読めない"),
    pytest.param("2026-11-30T00:00:09Z", None, UNORDERED, id="マージの時刻が無い"),
    pytest.param("2026-11-30T00:00:09Z", "not-a-time", UNORDERED, id="マージの時刻が読めない"),
    pytest.param("2026-11-30T00:00:11Z", None, UNORDERED, id="後でもマージの時刻が無い"),
    pytest.param("2026-11-30T00:00:11Z", _MERGED_AT, AFTER, id="1秒後"),
    pytest.param("2026-11-30T00:00:10.5Z", _MERGED_AT, AFTER, id="1秒未満の後"),
]


def _comment(comment_id: int, created_at: str) -> Authored:
    return Authored("ndf", "OWNER", "本文", author_id=11, comment_id=comment_id, created_at=created_at)


@pytest.mark.parametrize(("created_at", "merged_at", "kind"), _CASES)
def test_split_at_merge_classifies_one_comment(created_at: str, merged_at: Optional[str], kind: str) -> None:
    """前は確かな一覧と可能な一覧の両方に、決まらなければ可能な一覧だけに、後はどちらにも入れない（`floor` より大きい ID のとき）。"""
    c = _comment(5, created_at)
    expected = {BEFORE: ([c], [c]), UNORDERED: ([], [c]), AFTER: ([], [])}[kind]
    assert ci_queue_merged._split_at_merge([c], merged_at, 0) == expected


@pytest.mark.parametrize(("created_at", "merged_at", "kind"), _CASES)
def test_split_at_merge_counts_ids_up_to_floor_as_present(created_at: str, merged_at: Optional[str], kind: str) -> None:
    """ID が `floor` 以下のコメントは、時刻によらずマージの時点にあったとみなす。"""
    c = _comment(5, created_at)
    assert ci_queue_merged._split_at_merge([c], merged_at, 5) == ([c], [c])


def test_split_at_merge_keeps_input_order() -> None:
    """分けた一覧は入力の順を保つ。"""
    a, b, c, d = _comment(9, "2026-11-30T00:00:01Z"), _comment(2, _MERGED_AT), _comment(7, "2026-11-30T00:00:11Z"), _comment(1, "x")
    assert ci_queue_merged._split_at_merge([a, b, c, d], _MERGED_AT, 1) == ([a, d], [a, b, d])
