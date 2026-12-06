"""`reviewing.review_round` が返す `FilledRead`（全差分を読んだ席と、ほかの席の指摘キー）。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.core.converge import oscillation
from ndf.domains.crossreview import reviewing, seats

FULL = Path("round2-full.diff")
ABSENT = seats.Unread("", "", "")


def _found(by: str, text: str) -> dict:
    return {"by": by, "text": text}


def _keys(*texts: str) -> frozenset:
    return frozenset(oscillation.finding_key(t) for t in texts)


def _review(monkeypatch, held, launched=(), unread=(), filled=None) -> reviewing.Reviewed:
    """起動と指示の組み立てを差し替えて `review_round` を呼ぶ。`launched` は起動した席の指摘、`unread` は結果の無い席、
    `filled` は埋めた席の指摘（None なら席を埋めない）。"""
    monkeypatch.setattr(reviewing, "review_prompt", lambda *args: "prompt")
    monkeypatch.setattr(reviewing, "_prompt_diffs", lambda *args: ())
    monkeypatch.setattr(reviewing, "_full_request", lambda *args: (FULL, "full", (FULL,)))
    monkeypatch.setattr(seats, "launch_reviewers", lambda *args: (list(launched), dict.fromkeys(unread, ABSENT), {}))
    monkeypatch.setattr(reviewing.participants, "fill_targets", lambda *args: () if filled is None else tuple(unread))
    monkeypatch.setattr(reviewing, "_fill_seats", lambda *args: (list(filled), {}, {}, ("claude-2",)))
    run = SimpleNamespace(seats=["claude", "claude-2"])
    return reviewing.review_round(run, 2, None, None, None, held)


def test_no_full_diff_gives_no_filled_read(monkeypatch) -> None:
    got = _review(monkeypatch, None, launched=[_found("claude", "甲")])
    assert got.filled is None


def test_seats_filled_in_this_round_are_split_from_the_others(monkeypatch) -> None:
    got = _review(
        monkeypatch,
        None,
        launched=[_found("claude", "甲"), _found("claude", " 両方 ")],
        unread=["claude-2"],
        filled=[_found("claude-2", "乙"), _found("claude-2", "両方")],
    )
    assert got.filled == reviewing.FilledRead(FULL, _keys("乙", "両方"), _keys("甲", "両方"))


def test_held_findings_without_a_filled_read_count_as_the_others(monkeypatch) -> None:
    held = reviewing.Reviewed([_found("claude", "前")], {"claude-2": ABSENT}, False)
    got = _review(monkeypatch, held, unread=["claude-2"], filled=[_found("claude-2", "乙")])
    assert got.filled == reviewing.FilledRead(FULL, _keys("乙"), _keys("前"))


@pytest.mark.parametrize("full_seats", [("claude-2",), ()], ids=["full-seat", "round-seat"])
def test_held_filled_read_is_extended_by_the_seat_that_is_launched_again(monkeypatch, full_seats) -> None:
    """持ち越した `FilledRead` に今回の指摘のキーを足す。持ち越した指摘（`raised`）からは作り直さない。"""
    old = reviewing.FilledRead(Path("held-full.diff"), _keys("旧全"), _keys("旧他"))
    held = reviewing.Reviewed([_found("claude", "持ち越し")], {"claude-2": ABSENT}, False, old, full_seats)
    got = _review(monkeypatch, held, launched=[_found("claude-2", "新")])
    diff = FULL if full_seats else old.diff
    keys = _keys("旧全", "新") if full_seats else _keys("旧全")
    others = _keys("旧他") if full_seats else _keys("旧他", "新")
    assert got.filled == reviewing.FilledRead(diff, keys, others)
