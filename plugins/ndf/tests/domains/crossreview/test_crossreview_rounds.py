"""ラウンドの計画 `rounds_decide`（#4850 の決定 2・4。純粋な関数）。設計文書「ラウンドの数え方」の表を行ごとに縛る。"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd

CR = rd.CHANGES_REQUIRED
FIX = {"fixed": ["r1-1"]}


def _r(n: int, verdict: str, kind: str = rd.NORMAL, extended: Optional[str] = None, last: Optional[bool] = False, **extra: Any) -> dict:
    row: dict[str, Any] = {"round": n, "verdict": verdict, rd.KIND: kind, **extra}
    if last is not None:
        row[rd.LAST] = last
    if extended is not None:
        row[rd.EXTENDED] = extended
    return row


def _normal(n: int, verdict: str = CR, max_rounds: int = 4) -> list[dict]:
    """通常ラウンドを n 個（最後だけ `verdict`、途中は修正の入った `changes_required`）。"""
    return [_r(i, CR if i < n else verdict, last=i == max_rounds, fix=FIX) for i in range(1, n + 1)]


def _plan(
    rounds: list[dict], pending: Optional[dict] = None, rejections: int = 0, recorded: int = 0, reusable: bool = False
) -> rd.RoundPlan:
    return rd.plan(rounds, pending, rd.Counts(4, 2, rejections, recorded), reusable)


def _first(rounds: list[dict], **kw: Any) -> Optional[rd.Slot]:
    """起動の最初のラウンド。"""
    p = _plan(rounds, **kw)
    return rd.next_slot(p, rounds, len(rounds) + 1, rd.first_extend(p, rounds[-1] if rounds else {}))


# --- plan: 起動の扱いの表 -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rounds", "pending", "kw", "start"),
    [
        (_normal(2, fin.CONVERGED), _r(3, CR), {}, rd.Start.PENDING),
        ([], None, {}, rd.Start.FIRST),
        (_normal(2, fin.CONVERGED), None, {"reusable": True}, rd.Start.REUSE),
        (_normal(2, fin.CONVERGED), None, {"reusable": True, "rejections": 1}, rd.Start.REJECTED),
        (_normal(2, fin.CONVERGED), None, {}, rd.Start.RERUN),
        (_normal(4, fin.MAX_ROUNDS), None, {}, rd.Start.RERUN),
        (_normal(2, fin.OSCILLATING), None, {}, rd.Start.RERUN),
        (_normal(2, fin.TEST_FAILED), None, {}, rd.Start.RERUN),
        (_normal(3), None, {}, rd.Start.RESUME),
        (_normal(2, fin.ERROR), None, {}, rd.Start.RESUME),
        (_normal(2, fin.INCOMPLETE_REVIEWERS), None, {}, rd.Start.RESUME),
        ([*_normal(1), _r(2, fin.ERROR, tests={"status": fin.TEST_NOT_RUN})], None, {}, rd.Start.RESUME),
        # 修正の記録を持たない changes_required（修正担当の途中で止まった）は errored と同じ
        ([*_normal(1), _r(2, CR)], None, {}, rd.Start.RESUME),
    ],
)
def test_plan_takes_the_first_matching_row_of_the_start_table(rounds: list, pending: Optional[dict], kw: dict, start: rd.Start) -> None:
    assert _plan(rounds, pending, **kw).start is start


def test_rounds_moved_from_11_0_54_without_last_are_a_rerun() -> None:
    """`last` を持たない移したラウンドは、修正の記録を持つ `changes_required` を終わったものとして読み、途中で止まったものは
    再開する（#4850 の決定 13 の表）。"""
    assert _plan([{"round": 1, "verdict": CR, "fix": FIX}]).start is rd.Start.RERUN
    for row in ({"verdict": CR}, {"verdict": fin.ERROR}, {"verdict": fin.INCOMPLETE_REVIEWERS}):
        assert _plan([{"round": 1, **row}]).start is rd.Start.RESUME


def test_plan_counts_the_kinds_over_the_whole_pr_and_adds_rejections_to_the_reserve() -> None:
    rounds = [*_normal(4, fin.CONVERGED), _r(5, fin.CONVERGED, rd.EXTENSION, rd.RERUN, True)]
    got = _plan(rounds, rejections=1, recorded=0)
    assert (got.normal, got.normal_used, got.extension_used, got.reserve, got.rejections) == (4, 4, 1, 3, 1)


def test_rejections_take_the_larger_of_the_argument_and_the_record() -> None:
    """人が引数を付けずに打ち直しても、変更要求で足した分は消えない。記録より小さい値は前回の結果を返す条件を変えない。"""
    rounds = _normal(2, fin.CONVERGED)
    got = _plan(rounds, rejections=0, recorded=1, reusable=True)
    assert (got.start, got.rejections, got.reserve) == (rd.Start.REUSE, 1, 3)
    assert _plan(rounds, rejections=1, recorded=1, reusable=True).start is rd.Start.REUSE


def test_pending_without_a_kind_is_an_error() -> None:
    with pytest.raises(ValueError):
        _plan(_normal(1), {"round": 2, "verdict": CR})


def test_resume_keeps_the_kind_and_reason_of_the_stopped_round() -> None:
    rounds = [*_normal(2, fin.CONVERGED), _r(3, fin.ERROR, rd.EXTENSION, rd.RERUN, True)]
    got = _plan(rounds)
    assert (got.start, got.stopped_kind, got.stopped_extended) == (rd.Start.RESUME, rd.EXTENSION, rd.RERUN)
    assert _plan(_normal(2, fin.ERROR)).stopped_extended is None


# --- next_slot: 設計文書の例の表 -------------------------------------------------------------


def test_only_the_max_rounds_th_normal_round_is_last() -> None:
    p = _plan([])
    lasts = []
    done: list[dict] = []
    for n in range(1, 5):
        slot = rd.next_slot(p, done, n, None)
        assert slot is not None and slot.kind == rd.NORMAL
        lasts.append(slot.last)
        done.append(_r(n, CR, last=slot.last, fix=FIX))
    assert lasts == [False, False, False, True]


def test_rerun_after_converging_in_two_normal_rounds_is_an_extension_round() -> None:
    """通常ラウンドが残っていても、終わった後の掛け直しは延長ラウンドを 1 つ足す（通算 3 ラウンド目）。"""
    assert _first(_normal(2, fin.CONVERGED)) == rd.Slot(3, rd.EXTENSION, rd.RERUN, True)


def test_rerun_after_four_normal_rounds_then_one_more_then_none() -> None:
    four = _normal(4, fin.CONVERGED)
    assert _first(four) == rd.Slot(5, rd.EXTENSION, rd.RERUN, True)
    five = [*four, _r(5, fin.CONVERGED, rd.EXTENSION, rd.RERUN, True)]
    assert _first(five) == rd.Slot(6, rd.EXTENSION, rd.RERUN, True)
    six = [*five, _r(6, fin.CONVERGED, rd.EXTENSION, rd.RERUN, True)]
    assert _first(six) is None
    # 変更要求が 1 回あれば予備延長枠が 1 つ増え、基本の 2 を使い切っていても回せる
    assert _first(six, rejections=1) == rd.Slot(7, rd.EXTENSION, rd.REJECTED_BY_GATE, True)


def test_error_in_the_second_normal_round_resumes_with_the_remaining_normal_rounds() -> None:
    """通常 2 が errored なら、再開は通常 3（最後でない）・4。"""
    rounds = _normal(2, fin.ERROR)
    slot = _first(rounds)
    assert slot == rd.Slot(3, rd.NORMAL, None, False)


def test_stop_after_the_fix_of_normal_round_three_resumes_with_round_four() -> None:
    assert _first(_normal(3)) == rd.Slot(4, rd.NORMAL, None, True)


def test_error_in_the_fourth_normal_round_resumes_with_an_extension_round() -> None:
    assert _first(_normal(4, fin.ERROR)) == rd.Slot(5, rd.EXTENSION, rd.RESUMED, True)


def test_stop_after_a_critical_fix_in_the_last_round_resumes_with_a_critical_extension_round() -> None:
    rounds = [*_normal(3), _r(4, CR, last=True, fix=FIX, **{rd.CRITICAL_KEY: True})]
    assert _first(rounds) == rd.Slot(5, rd.EXTENSION, rd.CRITICAL_FIXED, True)


def test_stop_after_a_fix_without_critical_in_the_last_round_does_not_count_as_a_critical_fix() -> None:
    """最後の通常ラウンドで critical の無い修正の後（テストの途中）で止まった再開は、critical の延長ラウンドにしない。"""
    rounds = [*_normal(3), _r(4, CR, last=True, fix=FIX)]
    assert _first(rounds) == rd.Slot(5, rd.EXTENSION, rd.RESUMED, True)


def test_stop_after_a_fix_without_critical_in_an_exhausted_extension_round_returns_none() -> None:
    """予備延長枠を使い切った延長ラウンドで critical の無い修正の後に止まった再開は、ValueError でなく人へ戻す（None）。"""
    rounds = [
        *_normal(3),
        _r(4, CR, last=True, fix=FIX, **{rd.CRITICAL_KEY: True}),
        _r(5, fin.CONVERGED, rd.EXTENSION, rd.CRITICAL_FIXED, True),
        _r(6, CR, rd.EXTENSION, rd.RERUN, True, fix=FIX),
    ]
    assert _first(rounds) is None
    inherited = [*rounds[:-1], _r(6, CR, rd.EXTENSION, rd.CRITICAL_FIXED, True, fix=FIX)]
    assert _first(inherited) is None


def test_error_in_an_extension_round_inherits_its_reason_even_with_normal_rounds_left() -> None:
    """通常 2・延長 1（rerun）で延長ラウンドが errored なら、通常ラウンドを使わず rerun を引き継ぐ。"""
    rounds = [*_normal(2, fin.CONVERGED), _r(3, fin.ERROR, rd.EXTENSION, rd.RERUN, True)]
    assert _first(rounds) == rd.Slot(4, rd.EXTENSION, rd.RERUN, True)


def test_inherited_critical_without_reserve_returns_none_and_not_an_error() -> None:
    """通常 4・延長 1（critical）・延長 2（critical、errored）の後の再開は、人へ戻す。"""
    rounds = [
        *_normal(3),
        _r(4, CR, last=True, fix=FIX, **{rd.CRITICAL_KEY: True}),
        _r(5, CR, rd.EXTENSION, rd.CRITICAL_FIXED, True, fix=FIX, **{rd.CRITICAL_KEY: True}),
        _r(6, fin.ERROR, rd.EXTENSION, rd.CRITICAL_FIXED, True),
    ]
    assert _first(rounds) is None
    not_run = [*rounds[:-1], _r(6, fin.ERROR, rd.EXTENSION, rd.CRITICAL_FIXED, True, fix=FIX, tests={"status": fin.TEST_NOT_RUN})]
    assert _first(not_run) is None


def test_critical_fix_without_reserve_is_an_error() -> None:
    """`pre_fix` を通さずに修正担当を起動した（予備延長枠の残らない最後のラウンドで critical を直した）。"""
    critical = {rd.CRITICAL_KEY: True}
    rounds = [
        *_normal(4),
        _r(5, CR, rd.EXTENSION, rd.CRITICAL_FIXED, True, fix=FIX, **critical),
        _r(6, CR, rd.EXTENSION, rd.CRITICAL_FIXED, True, fix=FIX, **critical),
    ]
    with pytest.raises(ValueError):
        rd.next_slot(_plan(rounds), rounds, 7, rd.CRITICAL_FIXED)


# --- pre_fix・critical_like・ending ------------------------------------------------------------


@pytest.mark.parametrize(
    ("slot", "left", "critical", "needs", "want"),
    [
        (rd.Slot(4, rd.NORMAL, None, True), 0, True, True, rd.PreFix.STOP),
        (rd.Slot(3, rd.NORMAL, None, False), 0, True, True, rd.PreFix.FIX),
        (rd.Slot(4, rd.NORMAL, None, True), 0, False, True, rd.PreFix.FIX),
        (rd.Slot(4, rd.NORMAL, None, True), 0, False, False, rd.PreFix.TEST),
    ],
)
def test_pre_fix_rows(slot: rd.Slot, left: int, critical: bool, needs: bool, want: rd.PreFix) -> None:
    assert rd.pre_fix(slot, left, critical, needs) is want


def test_reserve_left_does_not_count_the_current_extension_round_twice() -> None:
    """予備延長枠 2 で critical のある最後のラウンド: 通常の最後（延長 0）は FIX、延長（延長 0）は FIX、延長（延長 1）は STOP。"""
    p = _plan([])
    normal_last, ext = rd.Slot(4, rd.NORMAL, None, True), rd.Slot(5, rd.EXTENSION, rd.CRITICAL_FIXED, True)
    one = [_r(5, CR, rd.EXTENSION, rd.CRITICAL_FIXED, True, fix=FIX)]
    assert rd.reserve_left(p, [], normal_last) == 2
    assert rd.pre_fix(ext, rd.reserve_left(p, [], ext), True, True) is rd.PreFix.FIX
    assert rd.pre_fix(ext, rd.reserve_left(p, one, ext), True, True) is rd.PreFix.STOP


@pytest.mark.parametrize(
    ("open_", "handed", "want"),
    [
        ([{"severity": "critical"}], [], True),
        ([{"severity": None}], [], True),
        ([{"severity": "unknown"}], [], True),
        ([], ["足すべき内容"], True),
        ([{"severity": "major"}], [], False),
        ([], [], False),
    ],
)
def test_critical_like(open_: list, handed: list, want: bool) -> None:
    assert rd.critical_like(open_, handed) is want


@pytest.mark.parametrize(
    ("last", "pre", "critical", "fixed", "tests", "want"),
    [
        (False, rd.PreFix.FIX, False, True, fin.TEST_FAILURE, fin.TEST_FAILED),
        (False, rd.PreFix.FIX, False, True, fin.TEST_PASSED, None),
        (False, rd.PreFix.TEST, False, False, fin.TEST_NONE, fin.CONVERGED),
        # テストの修正だけが入ったラウンドは収束にしない
        (False, rd.PreFix.TEST, False, True, fin.TEST_PASSED, None),
        # 「最後のラウンドと責了」の表の 4 行（#4850 の決定 3）
        (True, rd.PreFix.TEST, False, False, fin.TEST_UNRUNNABLE, fin.CONVERGED),
        (True, rd.PreFix.FIX, False, True, fin.TEST_PASSED, fin.SIGNED_OFF),
        (True, rd.PreFix.FIX, True, True, fin.TEST_PASSED, None),
        (True, rd.PreFix.STOP, True, False, fin.TEST_NOT_RUN, fin.MAX_ROUNDS),
        # 指摘 0 件でテストの修正だけが入った最後のラウンドも責了
        (True, rd.PreFix.TEST, False, True, fin.TEST_PASSED, fin.SIGNED_OFF),
        (True, rd.PreFix.FIX, True, True, fin.TEST_FAILURE, fin.TEST_FAILED),
        (True, rd.PreFix.FIX, False, True, fin.TEST_FAILURE, fin.TEST_FAILED),
    ],
)
def test_ending_rows(last: bool, pre: rd.PreFix, critical: bool, fixed: bool, tests: str, want: Optional[str]) -> None:
    assert rd.ending(rd.Slot(1, rd.NORMAL, None, last), pre, critical, fixed, tests, True) == want


def test_ending_without_a_self_review_is_errored() -> None:
    """不変条件 I4: 責了の条件に当たっても、修正担当が自己レビューを書かなければ `errored`（次の起動は再開）。"""
    slot = rd.Slot(4, rd.NORMAL, None, True)
    assert rd.ending(slot, rd.PreFix.FIX, False, True, fin.TEST_PASSED, False) == fin.ERROR
    # 責了に当たらない終わり方は自己レビューを問わない
    assert rd.ending(slot, rd.PreFix.TEST, False, False, fin.TEST_PASSED, False) == fin.CONVERGED
    assert rd.ending(slot, rd.PreFix.FIX, True, True, fin.TEST_PASSED, False) is None


def test_a_signed_off_round_is_reused_or_rerun_like_a_converged_one() -> None:
    """責了で終えたラウンドは、収束と同じく前回の結果を返すか、終わった後の掛け直しになる。"""
    counts = rd.Counts(4, 2, 0, 0)
    signed = [_r(1, fin.SIGNED_OFF, kind=rd.NORMAL, last=True)]
    assert rd.plan(signed, None, counts, True).start is rd.Start.REUSE
    assert rd.plan(signed, None, counts, False).start is rd.Start.RERUN


def test_tests_resume_needs_the_same_head_and_conditions() -> None:
    last = _r(2, fin.ERROR, tests={"status": fin.TEST_NOT_RUN, "head": "h"})
    assert rd.tests_resume(last, "h", True)
    assert not rd.tests_resume(last, "h", False)
    assert not rd.tests_resume(last, "other", True)
    assert not rd.tests_resume(_r(2, fin.ERROR, tests={"status": fin.TEST_PASSED, "head": "h"}), "h", True)
