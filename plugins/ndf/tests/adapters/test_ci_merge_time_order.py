"""記録の時刻をマージの時刻と比べて「前・前後が決まらない・後」に分ける規則を、使う 4 つの関数で横並びに固定する。

`pick_send`・`send_unsettled`・`anchor_candidates`・`_split_at_merge` は、それぞれ同じ規則（時刻が読めない・マージの時刻が無い・
同じ秒は「決まらない」、より前は「前」、より後は「後」）で記録を分ける。規則を 1 つにまとめる前に、今の振る舞いを組み合わせごとに固定する。
"""

from __future__ import annotations

from typing import Optional

import pytest

from ndf import ci_queue_merged
from ndf.adapters.github import Authored

_MERGED_AT = "2026-11-30T00:00:10Z"
_BINDING = ci_queue_merged.PlainBinding(100, 90, "c1", "squash", "main", "a" * 40)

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


def _send(comment_id: int, created_at: Optional[str]) -> ci_queue_merged.PlainSend:
    return ci_queue_merged.PlainSend(comment_id, created_at, _BINDING)


def _records(sends: tuple = (), unconfirmed: tuple = ()) -> ci_queue_merged.PlainRecords:
    return ci_queue_merged.PlainRecords(tuple(sends), (), 0, (), tuple(unconfirmed))


def _comment(comment_id: int, created_at: str) -> Authored:
    return Authored("ndf", "OWNER", "本文", author_id=11, comment_id=comment_id, created_at=created_at)


@pytest.mark.parametrize(("created_at", "merged_at", "kind"), _CASES)
def test_pick_send_classifies_one_send(created_at: str, merged_at: Optional[str], kind: str) -> None:
    """前なら記録とその ID を `anchor` に、決まらなければ記録と `anchor` 0、後なら使わない。"""
    sent = _send(5, created_at)
    expected = {BEFORE: (sent, 5), UNORDERED: (sent, 0), AFTER: (None, 0)}[kind]
    assert ci_queue_merged.pick_send(_records(sends=(sent,)), _BINDING, merged_at) == expected


@pytest.mark.parametrize(("created_at", "merged_at", "kind"), _CASES)
def test_send_unsettled_classifies_one_unconfirmed(created_at: str, merged_at: Optional[str], kind: str) -> None:
    """後と確かめられない（前・決まらない）未確認の送信の記録だけが保留にする。"""
    records = _records(unconfirmed=(ci_queue_merged.Unconfirmed(5, created_at),))
    assert ci_queue_merged.send_unsettled(records, merged_at) is (kind != AFTER)


@pytest.mark.parametrize(("created_at", "merged_at", "kind"), _CASES)
def test_anchor_candidates_classifies_one_unconfirmed(created_at: str, merged_at: Optional[str], kind: str) -> None:
    """前と確かめられた未確認の送信の記録だけが `anchor` の候補になる（決まらない・後は候補にしない）。"""
    records = _records(unconfirmed=(ci_queue_merged.Unconfirmed(5, created_at),))
    assert ci_queue_merged.anchor_candidates(records, merged_at, 0) == ((5,) if kind == BEFORE else ())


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


def test_pick_send_prefers_newest_before_over_newer_unordered() -> None:
    """前の記録があれば、ID の大きい決まらない・後の記録より、前の記録のうち最も新しいものを選ぶ。"""
    old, new = _send(3, "2026-11-30T00:00:01Z"), _send(4, "2026-11-30T00:00:09Z")
    sends = (old, new, _send(6, _MERGED_AT), _send(7, "not-a-time"), _send(8, "2026-11-30T00:00:11Z"))
    assert ci_queue_merged.pick_send(_records(sends=sends), _BINDING, _MERGED_AT) == (new, 4)


def test_pick_send_uses_newest_unordered_when_none_before() -> None:
    """前の記録が無ければ、決まらない記録のうち最も新しいものを `anchor` 0 で返す（後の記録は使わない）。"""
    unordered = _send(6, "not-a-time")
    sends = (_send(5, _MERGED_AT), unordered, _send(9, "2026-11-30T00:00:11Z"))
    assert ci_queue_merged.pick_send(_records(sends=sends), _BINDING, _MERGED_AT) == (unordered, 0)


def test_send_unsettled_false_when_all_after_or_none() -> None:
    """未確認の送信の記録が無い・すべて後なら保留にしない。1 件でも後でないものがあれば保留にする。"""
    after = ci_queue_merged.Unconfirmed(5, "2026-11-30T00:00:11Z")
    assert ci_queue_merged.send_unsettled(_records(), _MERGED_AT) is False
    assert ci_queue_merged.send_unsettled(_records(unconfirmed=(after,)), _MERGED_AT) is False
    mixed = (after, ci_queue_merged.Unconfirmed(6, _MERGED_AT))
    assert ci_queue_merged.send_unsettled(_records(unconfirmed=mixed), _MERGED_AT) is True


def test_anchor_candidates_only_ids_newer_than_anchor_in_order() -> None:
    """候補は前の記録のうち `anchor` より ID が大きいもので、記録の並びのまま返す。"""
    unconfirmed = tuple(ci_queue_merged.Unconfirmed(i, "2026-11-30T00:00:09Z") for i in (7, 3, 5, 4))
    assert ci_queue_merged.anchor_candidates(_records(unconfirmed=unconfirmed), _MERGED_AT, 4) == (7, 5)


def test_split_at_merge_keeps_input_order() -> None:
    """分けた一覧は入力の順を保つ。"""
    a, b, c, d = _comment(9, "2026-11-30T00:00:01Z"), _comment(2, _MERGED_AT), _comment(7, "2026-11-30T00:00:11Z"), _comment(1, "x")
    assert ci_queue_merged._split_at_merge([a, b, c, d], _MERGED_AT, 1) == ([a, d], [a, b, d])
