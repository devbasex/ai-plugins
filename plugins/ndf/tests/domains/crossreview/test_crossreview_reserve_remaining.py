"""予備延長枠の残り（`reserve_short`・`next_slot`・`reserve_left` が共有する計算）の振る舞いを縛る。

残りは `plan_.reserve` から `done` の延長ラウンドの数を引いた値で、`plan_.extension_used` は使わない。
`done` の中の Mapping でない要素と `kind` を持たない記録は延長ラウンドに数えない。
"""

from __future__ import annotations

from typing import Any

import pytest

from ndf.domains.crossreview import rounds_decide as rd

CRITICAL_UNREAD = {"fix": {"commit": "c1", "fixed": ["r1-1"]}, "head": "h0", rd.CRITICAL_KEY: True}


def _plan(reserve: int, extension_used: int = 0, start: rd.Start = rd.Start.RESUME) -> rd.RoundPlan:
    # extension_used は done と食い違う値を入れても残りに効かないことを確かめるために変えられるようにする
    return rd.RoundPlan(start, 0, reserve, 0, 0, extension_used)


def _done(ext: int, last_extra: dict[str, Any] | None = None) -> list[Any]:
    """通常ラウンド 1 つと延長ラウンド `ext` 個。最後の記録に `last_extra` を足す。"""
    rows: list[dict[str, Any]] = [{"round": 1, "verdict": rd.CHANGES_REQUIRED, rd.KIND: rd.NORMAL}]
    rows += [{"round": i + 2, "verdict": rd.CHANGES_REQUIRED, rd.KIND: rd.EXTENSION, rd.EXTENDED: rd.RERUN} for i in range(ext)]
    if last_extra:
        rows[-1] = {**rows[-1], **last_extra}
    return rows


@pytest.mark.parametrize("reserve", [0, 1, 2, 3])
@pytest.mark.parametrize("ext", [0, 1, 2, 3])
def test_the_three_functions_agree_on_the_remaining_reserve(reserve: int, ext: int) -> None:
    remaining = reserve - ext
    plain = _done(ext)
    critical = _done(ext, CRITICAL_UNREAD)
    plan = _plan(reserve)
    number = len(plain) + 1

    slot = rd.next_slot(plan, plain, number, rd.RERUN)
    if remaining > 0:
        assert slot == rd.Slot(number, rd.EXTENSION, rd.RERUN, True)
    else:
        assert slot is None

    normal = rd.Slot(number, rd.NORMAL, None, True)
    extension = rd.Slot(number, rd.EXTENSION, rd.RERUN, True)
    assert rd.reserve_left(plan, plain, normal) == remaining
    assert rd.reserve_left(plan, plain, extension) == remaining - 1

    assert rd.reserve_short(plan, critical) is (remaining <= 0)


@pytest.mark.parametrize("extension_used", [0, 5])
def test_the_remaining_reserve_is_counted_from_done_not_from_the_plan(extension_used: int) -> None:
    plan = _plan(2, extension_used=extension_used)
    one = _done(1)
    assert rd.next_slot(plan, one, 3, rd.RERUN) == rd.Slot(3, rd.EXTENSION, rd.RERUN, True)
    assert rd.reserve_left(plan, one, rd.Slot(3, rd.NORMAL, None, True)) == 1
    assert rd.reserve_short(plan, _done(1, CRITICAL_UNREAD)) is False
    assert rd.reserve_short(plan, _done(2, CRITICAL_UNREAD)) is True


def test_rows_that_are_not_mappings_or_lack_a_kind_are_not_counted_as_extension_rounds() -> None:
    plan = _plan(1)
    noise: list[Any] = ["x", None, 3, {"round": 2, "verdict": rd.CHANGES_REQUIRED}, {"round": 3, rd.KIND: "other"}]
    done = [*_done(0), *noise]
    assert rd.next_slot(plan, done, 7, rd.RERUN) == rd.Slot(7, rd.EXTENSION, rd.RERUN, True)
    assert rd.reserve_left(plan, done, rd.Slot(7, rd.NORMAL, None, True)) == 1
    assert rd.reserve_left(plan, done, rd.Slot(7, rd.EXTENSION, rd.RERUN, True)) == 0
    assert rd.reserve_short(plan, [*noise[:3], *_done(0, CRITICAL_UNREAD)]) is False


def test_reserve_left_goes_negative_when_the_extension_rounds_exceed_the_reserve() -> None:
    plan = _plan(1)
    three = _done(3)
    assert rd.reserve_left(plan, three, rd.Slot(5, rd.NORMAL, None, True)) == -2
    assert rd.reserve_left(plan, three, rd.Slot(5, rd.EXTENSION, rd.RERUN, True)) == -3


def test_next_slot_without_extend_uses_the_reserve_only_after_the_normal_rounds() -> None:
    plan = rd.RoundPlan(rd.Start.RESUME, 1, 1, 0, 0, 0)
    assert rd.next_slot(plan, [], 1, None) == rd.Slot(1, rd.NORMAL, None, True)
    done = _done(0)
    assert rd.next_slot(plan, done, 2, None) == rd.Slot(2, rd.EXTENSION, rd.RESUMED, True)
    assert rd.next_slot(plan, _done(1), 3, None) is None


def test_next_slot_raises_only_when_no_reserve_is_left_for_an_unread_critical_fix() -> None:
    plan = _plan(1)
    assert rd.next_slot(plan, _done(0, CRITICAL_UNREAD), 2, rd.CRITICAL_FIXED) == rd.Slot(2, rd.EXTENSION, rd.CRITICAL_FIXED, True)
    with pytest.raises(ValueError):
        rd.next_slot(plan, _done(1, CRITICAL_UNREAD), 3, rd.CRITICAL_FIXED)


def test_reserve_short_is_false_for_a_pending_start_even_with_no_reserve_left() -> None:
    assert rd.reserve_short(_plan(0, start=rd.Start.PENDING), _done(0, CRITICAL_UNREAD)) is False
    assert rd.reserve_short(_plan(0), _done(0, CRITICAL_UNREAD)) is True
