"""ラウンドの計画 `rounds_decide`（#4850 の決定 2・4。純粋な関数）。設計文書「ラウンドの数え方」の表を行ごとに縛る。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Optional

import pytest

from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd

CR = rd.CHANGES_REQUIRED
FIX = {"fixed": ["r1-1"]}
# 相手役がまだ読んでいない修正のコミットを持つラウンドのキー（修正のコミットがラウンドの読んだ head と違う。#5120）
UNREAD = {"fix": {"commit": "c1", "fixed": ["r1-1"]}, "head": "h0"}
CRITICAL_UNREAD = {**UNREAD, rd.CRITICAL_KEY: True}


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
    rounds = [*_normal(3), _r(4, CR, last=True, **CRITICAL_UNREAD)]
    assert _first(rounds) == rd.Slot(5, rd.EXTENSION, rd.CRITICAL_FIXED, True)


def test_stop_after_a_fix_without_critical_in_the_last_round_does_not_count_as_a_critical_fix() -> None:
    """最後の通常ラウンドで critical の無い修正の後（テストの途中）で止まった再開は、critical の延長ラウンドにしない。"""
    rounds = [*_normal(3), _r(4, CR, last=True, fix=FIX)]
    assert _first(rounds) == rd.Slot(5, rd.EXTENSION, rd.RESUMED, True)


def test_stop_after_a_fix_without_critical_in_an_exhausted_extension_round_returns_none() -> None:
    """予備延長枠を使い切った延長ラウンドで critical の無い修正の後に止まった再開は、ValueError でなく人へ戻す（None）。"""
    rounds = [
        *_normal(3),
        _r(4, CR, last=True, **CRITICAL_UNREAD),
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
        _r(4, CR, last=True, **CRITICAL_UNREAD),
        _r(5, CR, rd.EXTENSION, rd.CRITICAL_FIXED, True, **CRITICAL_UNREAD),
        _r(6, fin.ERROR, rd.EXTENSION, rd.CRITICAL_FIXED, True),
    ]
    assert _first(rounds) is None
    not_run = [*rounds[:-1], _r(6, fin.ERROR, rd.EXTENSION, rd.CRITICAL_FIXED, True, fix=FIX, tests={"status": fin.TEST_NOT_RUN})]
    assert _first(not_run) is None


def test_critical_fix_without_reserve_is_an_error() -> None:
    """`pre_fix` を通さずに修正担当を起動した（予備延長枠の残らない最後のラウンドで critical を直した）。延長ラウンドが 1 つ残る
    境界では、その修正を読む延長ラウンドを返し、誤りにしない。"""
    one = [*_normal(4), _r(5, CR, rd.EXTENSION, rd.CRITICAL_FIXED, True, **CRITICAL_UNREAD)]
    assert rd.next_slot(_plan(one), one, 6, rd.CRITICAL_FIXED) == rd.Slot(6, rd.EXTENSION, rd.CRITICAL_FIXED, True)
    rounds = [*one, _r(6, CR, rd.EXTENSION, rd.CRITICAL_FIXED, True, **CRITICAL_UNREAD)]
    with pytest.raises(ValueError):
        rd.next_slot(_plan(rounds), rounds, 7, rd.CRITICAL_FIXED)


# --- unreviewed_fix・reserve_short（#5120 の Task 4） ----------------------------------------------


@pytest.mark.parametrize(
    ("row", "want"),
    [
        ({"fix": {"commit": "c1"}, "head": "h0"}, True),
        ({"fix": {"commit": "h0"}, "head": "h0"}, False),  # 全件を見送ってコミットが進まなかったラウンド
        ({"fix": {"commit": None}, "head": "h0"}, False),
        ({"fix": {"commit": ""}, "head": "h0"}, False),
        ({"fix": {"fixed": ["r1-1"]}, "head": "h0"}, False),
        ({"head": "h0"}, False),
        ({}, False),
        # 報告が空か head のままでも、実際に送ったコミットがあれば読まれていない（send_fix は報告によらず HEAD を送る）
        ({"fix": {"commit": "", "pushed": "p1"}, "head": "h0"}, True),
        ({"fix": {"commit": "h0", "pushed": "p1"}, "head": "h0"}, True),
        ({"fix": {"commit": "h0", "pushed": "h0"}, "head": "h0"}, False),
        # テストの修正のコミットも数える
        ({"fix": {"commit": "h0"}, rd.TEST_FIXES: [{"commit": "t1"}], "head": "h0"}, True),
        ({"fix": {"commit": "h0"}, rd.TEST_FIXES: [{"commit": None, "pushed": "t1"}], "head": "h0"}, True),
        ({"fix": {"commit": "h0"}, rd.TEST_FIXES: [{"commit": "h0"}], "head": "h0"}, False),
        # HEAD が進まなかったと確かめた修正は、過去の SHA を報告していても読まれていない修正にしない（送ったコミットだけを見る）
        ({"fix": {"commit": "old0", rd.ADVANCED: False}, "head": "h0"}, False),
        ({"fix": {"commit": "old0", "pushed": "p1", rd.ADVANCED: False}, "head": "h0"}, True),
        ({"fix": {"commit": "c1", rd.ADVANCED: True}, "head": "h0"}, True),
    ],
)
def test_unreviewed_fix_is_a_fix_commit_that_differs_from_the_head_the_round_read(row: dict, want: bool) -> None:
    assert rd.unreviewed_fix(row) is want


def _two_extensions(last: dict) -> list[dict]:
    """通常 4・延長 1（critical）・延長 2（最後は `last`）。設定の値 2 では予備延長枠が残らない。"""
    return [*_normal(3), _r(4, CR, last=True, **CRITICAL_UNREAD), _r(5, CR, rd.EXTENSION, rd.CRITICAL_FIXED, True, **CRITICAL_UNREAD), last]


def test_reserve_short_when_the_last_round_has_an_unread_critical_fix_and_no_extension_round_is_left() -> None:
    """進行中に延長の上限を 3 から 2 へ下げて再開した。最後の延長ラウンドが critical を直し、その修正を読む延長ラウンドが残らない。"""
    rounds = [
        *_two_extensions(_r(6, fin.ERROR, rd.EXTENSION, rd.CRITICAL_FIXED, True, tests={"status": fin.TEST_NOT_RUN}, **CRITICAL_UNREAD))
    ]
    plan = _plan(rounds)
    assert (plan.start, plan.extension_used, plan.reserve) == (rd.Start.RESUME, 2, 2)
    assert rd.reserve_short(plan, rounds) is True
    assert rd.required_extension(plan) == 3


def test_reserve_short_is_false_while_an_extension_round_is_left_or_the_fix_is_not_critical() -> None:
    one = [*_normal(3), _r(4, CR, last=True, **CRITICAL_UNREAD)]
    assert rd.reserve_short(_plan(one), one) is False
    plain = [*_two_extensions(_r(6, fin.ERROR, rd.EXTENSION, rd.CRITICAL_FIXED, True, **UNREAD))]
    assert rd.reserve_short(_plan(plain), plain) is False
    assert rd.reserve_short(_plan([]), []) is False


def test_reserve_short_is_false_when_the_last_round_only_skipped_the_findings() -> None:
    """修正担当が全件を見送ってコミットが進まなかった（`fix` の記録はあるが読まれていない修正は無い）。テストの再開へ進める。"""
    skipped = {"fix": {"commit": "h0", "fixed": []}, "head": "h0", rd.CRITICAL_KEY: True}
    rounds = _two_extensions(_r(6, fin.ERROR, rd.EXTENSION, rd.CRITICAL_FIXED, True, tests={"status": fin.TEST_NOT_RUN}, **skipped))
    assert rd.reserve_short(_plan(rounds), rounds) is False
    assert _first(rounds) is None  # 延長ラウンドが残らないので、次のラウンドは回さない（誤りの検知にはしない）


def test_reserve_short_is_false_for_an_extension_round_that_read_the_fix_and_only_stopped_in_the_tests() -> None:
    """前の修正を読む延長ラウンドで、修正が無くテストだけが止まった記録は偽（テストの再開で収束できる）。"""
    rounds = _two_extensions(_r(6, fin.ERROR, rd.EXTENSION, rd.CRITICAL_FIXED, True, tests={"status": fin.TEST_NOT_RUN}, head="h1"))
    assert rd.reserve_short(_plan(rounds), rounds) is False


def test_reserve_short_does_not_apply_to_a_pending_round() -> None:
    """同じ記録でも、判定待ちのラウンドが無ければ真で、判定待ちの再開では偽（境界は判定待ちの有無だけ）。"""
    rounds = _two_extensions(_r(6, fin.ERROR, rd.EXTENSION, rd.CRITICAL_FIXED, True, **CRITICAL_UNREAD))
    assert rd.reserve_short(_plan(rounds), rounds) is True
    assert rd.reserve_short(_plan(rounds, _r(7, CR, rd.EXTENSION, rd.CRITICAL_FIXED, True)), rounds) is False


def test_a_gate_rejection_addition_lowers_the_required_extension_rounds() -> None:
    """予備延長枠は設定の値に変更要求の回数を足した大きさなので、要る値はその分だけ下がる（設計書の「続けるのに要る値」の例）。"""
    rounds = _two_extensions(_r(6, fin.CONVERGED, rd.EXTENSION, rd.CRITICAL_FIXED, True))
    assert rd.required_extension(_plan(rounds)) == 3
    assert rd.required_extension(_plan(rounds, rejections=2)) == 1
    named = _pooled(
        rounds,
        "p",
    )
    assert rd.required_extension(named) == 1  # 区分に記録が無ければ使用済みの延長は 0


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
    change = rd.Change.FIX if fixed else rd.Change.NONE
    assert rd.ending(rd.Slot(1, rd.NORMAL, None, last), pre, critical, change, tests, True) == want


@pytest.mark.parametrize("last", [False, True])
@pytest.mark.parametrize("critical", [False, True])
def test_ending_goes_on_without_signing_off_while_something_is_left_to_recheck(last: bool, critical: bool) -> None:
    """#5120: 修正のコミットは無いが確かめ直すもの（未解決の指摘・コミットの無い「直した」・CI の失敗）が残れば、最後のラウンドでも
    収束にも責了（自己レビューが無ければ errored）にもせず次へ進む。残らなければ収束する。"""
    slot = rd.Slot(4, rd.EXTENSION, rd.CRITICAL_FIXED, last)
    assert rd.ending(slot, rd.PreFix.FIX, critical, rd.Change.RECHECK, fin.TEST_PASSED, False) is None
    assert rd.ending(slot, rd.PreFix.FIX, critical, rd.Change.NONE, fin.TEST_PASSED, False) == fin.CONVERGED
    assert rd.ending(slot, rd.PreFix.FIX, critical, rd.Change.RECHECK, fin.TEST_FAILURE, False) == fin.TEST_FAILED


def test_ending_without_a_self_review_is_errored() -> None:
    """不変条件 I4: 責了の条件に当たっても、修正担当が自己レビューを書かなければ `errored`（次の起動は再開）。"""
    slot = rd.Slot(4, rd.NORMAL, None, True)
    assert rd.ending(slot, rd.PreFix.FIX, False, rd.Change.FIX, fin.TEST_PASSED, False) == fin.ERROR
    # 責了に当たらない終わり方は自己レビューを問わない
    assert rd.ending(slot, rd.PreFix.TEST, False, rd.Change.NONE, fin.TEST_PASSED, False) == fin.CONVERGED
    assert rd.ending(slot, rd.PreFix.FIX, True, rd.Change.FIX, fin.TEST_PASSED, False) is None


def test_a_signed_off_round_is_reused_or_rerun_like_a_converged_one() -> None:
    """責了で終えたラウンドは、収束と同じく前回の結果を返すか、終わった後の掛け直しになる。"""
    counts = rd.Counts(4, 2, 0, 0)
    signed = [_r(1, fin.SIGNED_OFF, kind=rd.NORMAL, last=True)]
    assert rd.plan(signed, None, counts, True).start is rd.Start.REUSE
    assert rd.plan(signed, None, counts, False).start is rd.Start.RERUN


def test_rereading_an_old_record_uses_a_normal_round_while_one_is_left() -> None:
    """前のバージョンの記録だけが理由の掛け直しは、延長枠が尽きていても、残りの通常枠で読み直す（PR 5577 の r8-4）。通常枠が
    尽きていれば、ほかの掛け直しと同じく延長枠を使う。"""
    counts = rd.Counts(4, 1, 0, 0)
    spent = [*_normal(2), _r(3, CR, kind=rd.EXTENSION, extended=rd.RERUN, last=True, fix=FIX), _r(4, fin.CONVERGED, last=False)]
    p = rd.plan(spent, None, counts, False, reread=True)
    assert p.start is rd.Start.RERUN and p.reread
    assert rd.next_slot(p, spent, 5, rd.first_extend(p, spent[-1])) == rd.Slot(5, rd.NORMAL, None, True)
    assert rd.next_slot(p._replace(reread=False), spent, 5, rd.first_extend(p, spent[-1])) is None
    full = _normal(4, fin.CONVERGED)
    p = rd.plan(full, None, counts, False, reread=True)
    assert rd.next_slot(p, full, 5, rd.first_extend(p, full[-1])) == rd.Slot(5, rd.EXTENSION, rd.RERUN, True)


def test_rereading_an_old_record_follows_the_last_round_of_the_whole_pr_across_pools() -> None:
    """PR 5577 の r9-1・r9-2: 区分 A の延長枠を使い切った後に区分 B で収束した PR を、前のバージョンの記録の読み直しで区分 A から
    起動すると、収束の再利用と同じく PR 全体の最後のラウンドで決め、区分 A の残りの通常枠で読み直す。区分 A の最後の修正が
    読まれていなくても、全差分を読むので延長枠不足で止めない。"""
    counts = rd.Counts(4, 1, 0, 0)
    pool_a = [
        _r(1, CR, pool="A", fix=FIX),
        _r(2, fin.MAX_ROUNDS, kind=rd.EXTENSION, extended=rd.RERUN, last=True, pool="A", **CRITICAL_UNREAD),
    ]
    rows = [*pool_a, _r(3, fin.CONVERGED, pool="B")]
    p = rd.plan(rows, None, counts, False, pool="A", reread=True)
    assert p.start is rd.Start.RERUN and p.reread and (p.normal_used, p.extension_used) == (1, 1)
    assert not rd.reserve_short(p, pool_a)
    assert rd.next_slot(p, pool_a, 4, rd.first_extend(p, pool_a[-1])) == rd.Slot(4, rd.NORMAL, None, False)
    # 読み直しでなければ、区分 A の最後の記録どおり延長枠で掛け直し、予備延長枠が残らないので止まる
    plain = rd.plan(rows, None, counts, False, pool="A")
    assert rd.reserve_short(plain, pool_a)
    assert rd.next_slot(plain, pool_a, 4, rd.first_extend(plain, pool_a[-1])) is None


def test_tests_resume_needs_the_same_head_and_conditions() -> None:
    last = _r(2, fin.ERROR, tests={"status": fin.TEST_NOT_RUN, "head": "h"})
    assert rd.tests_resume(last, "h", True)
    assert not rd.tests_resume(last, "h", False)
    assert not rd.tests_resume(last, "other", True)
    assert not rd.tests_resume(_r(2, fin.ERROR, tests={"status": fin.TEST_PASSED, "head": "h"}), "h", True)


# --- ラウンドの区分（#5042） ---------------------------------------------------------------------


def _exhausted() -> list[dict]:
    """区分を持たない記録で、通常ラウンド 4 と延長ラウンド 2 を使い切った PR。"""
    return [
        *_normal(4, fin.MAX_ROUNDS),
        _r(5, fin.CONVERGED, rd.EXTENSION, rd.RERUN, True),
        _r(6, fin.MAX_ROUNDS, rd.EXTENSION, rd.RERUN, True),
    ]


def _pooled(rounds: list[dict], pool: str, **kw: Any) -> rd.RoundPlan:
    return rd.plan(rounds, kw.pop("pending", None), rd.Counts(4, 2, 0, 0), kw.pop("reusable", False), pool=pool)


def test_pool_of_puts_a_record_without_pool_into_the_default_pool() -> None:
    assert rd.pool_of({"round": 1}) == ""
    assert rd.pool_of({"round": 1, "pool": "review.g0.r0"}) == "review.g0.r0"


def test_in_pool_keeps_only_the_rounds_of_the_pool_in_order() -> None:
    rows = [_r(1, CR), _r(2, CR, pool="a"), _r(3, CR, pool="b"), _r(4, CR, pool="a")]
    assert [r["round"] for r in rd.in_pool(rows, "a")] == [2, 4]
    assert [r["round"] for r in rd.in_pool(rows, "")] == [1]


def test_another_pool_starts_from_the_first_normal_round_after_the_default_pool_is_exhausted() -> None:
    rounds = _exhausted()
    assert _plan(rounds).start is rd.Start.RERUN  # 区分を渡さなければ今までどおり
    got = _pooled(rounds, "review.g0.r0")
    assert (got.start, got.normal_used, got.extension_used) == (rd.Start.FIRST, 0, 0)
    slot = rd.next_slot(got, rd.in_pool(rounds, "review.g0.r0"), len(rounds) + 1, rd.first_extend(got, rounds[-1]))
    assert slot == rd.Slot(7, rd.NORMAL, None, False)


def test_an_exhausted_pool_returns_none_while_another_pool_still_runs() -> None:
    rounds = [*_exhausted(), *[_r(6 + i, CR, pool="p", fix=FIX) for i in range(1, 5)]]
    got = _pooled(rounds, "p")
    assert (got.normal_used, got.extension_used) == (4, 0)
    done = rd.in_pool(rounds, "p")
    assert rd.next_slot(got, done, 11, rd.RERUN) == rd.Slot(11, rd.EXTENSION, rd.RERUN, True)
    full = [
        *rounds,
        _r(11, fin.MAX_ROUNDS, rd.EXTENSION, rd.RERUN, True, pool="p"),
        _r(12, fin.MAX_ROUNDS, rd.EXTENSION, rd.RERUN, True, pool="p"),
    ]
    assert rd.next_slot(_pooled(full, "p"), rd.in_pool(full, "p"), 13, rd.RERUN) is None


def test_a_new_pool_reuses_the_last_result_only_when_the_pr_is_unchanged_and_ended_reviewed() -> None:
    rounds = _normal(2, fin.CONVERGED)
    assert _pooled(rounds, "p", reusable=True).start is rd.Start.REUSE
    assert _pooled(rounds, "p", reusable=False).start is rd.Start.FIRST
    assert _pooled(_normal(2, fin.MAX_ROUNDS), "p", reusable=True).start is rd.Start.FIRST


def test_a_new_pool_with_no_rounds_at_all_is_a_first_start() -> None:
    assert _pooled([], "p").start is rd.Start.FIRST


def test_pending_wins_over_the_pool() -> None:
    assert _pooled(_exhausted(), "p", pending=_r(7, CR)).start is rd.Start.PENDING


def test_a_pool_with_rounds_decides_the_start_by_its_own_last_round() -> None:
    rounds = [*_exhausted(), _r(7, fin.ERROR, pool="p")]
    assert _pooled(rounds, "p").start is rd.Start.RESUME


def test_reuse_is_decided_by_the_last_round_of_the_whole_pr_not_by_the_pool_history() -> None:
    # 区分 a の最後は max_rounds（ラウンドの上限に達した）、PR 全体の最後は区分 b の converged
    rounds = [_r(i, CR, pool="a", fix=FIX) for i in range(1, 4)]
    rounds += [_r(4, fin.MAX_ROUNDS, last=True, pool="a", fix=FIX), _r(5, fin.CONVERGED, pool="b")]
    assert _pooled(rounds, "a", reusable=True).start is rd.Start.REUSE


def test_a_new_gate_rejection_in_the_default_pool_stops_reuse() -> None:
    rounds = [_r(1, fin.CONVERGED)]
    got = rd.plan(rounds, None, rd.Counts(4, 2, 1, 0), True, pool="")
    assert got.start is rd.Start.REJECTED


def test_a_named_pool_never_takes_the_gate_rejection_addition() -> None:
    rounds = [_r(1, fin.CONVERGED, pool="p")]
    got = rd.plan(rounds, None, rd.Counts(4, 2, 3, 3), False, pool="p")
    assert got.reserve == 2 and got.rejections == 0
    assert got.start is not rd.Start.REJECTED


def test_no_reserve_detail_names_the_pool_actually_used() -> None:
    got = _pooled(_exhausted(), "p")
    assert "区分 p" in rd.no_reserve_detail(got, "p")
    assert "--gate-rejections" in rd.no_reserve_detail(got, "")


def test_a_new_gate_rejection_with_no_default_history_starts_normal_without_reusing() -> None:
    rounds = [_r(1, fin.CONVERGED, pool="p")]
    got = rd.plan(rounds, None, rd.Counts(4, 2, 1, 0), True, pool="")
    assert got.start is rd.Start.FIRST


def test_no_reserve_detail_names_the_value_to_set_and_how_to_continue() -> None:
    """#5120: 延長枠切れの停止の文は、使用済みの延長の数・元の clone の設定で `limits.extension_rounds` を要る値以上にする操作・
    続け方を載せる。要る値は、使用済みの延長の数に 1 を足し、足された変更要求の回数を引いた値。"""
    rounds = _exhausted()
    text = rd.no_reserve_detail(_plan(rounds), "")
    assert "延長ラウンド 2" in text and "元の clone" in text and "`.ndf` の `review.json`" in text
    assert "`limits.extension_rounds` を 3 以上" in text
    assert "`routes.retry`" in text and "`ndf progress next <machine_id>`" in text and "ndf cross-review run" in text
    assert "`limits.extension_rounds` を 1 以上" in rd.no_reserve_detail(_plan(rounds, rejections=2), "")
    assert "シンボリックリンク" not in text


def test_no_reserve_detail_tells_to_replace_a_linked_settings_with_a_real_file() -> None:
    plan = _plan(_exhausted())
    assert "シンボリックリンク" in rd.no_reserve_detail(plan, "", True)
    assert "同じ区分を指定して" in rd.no_reserve_detail(_pooled(_exhausted(), "p"), "p")


def test_no_reserve_detail_for_a_named_pool_does_not_suggest_switching_pools() -> None:
    text = rd.no_reserve_detail(_pooled(_exhausted(), "p"), "p")
    assert "区分 p" in text and "省いて" not in text


# --- 予備延長枠の基本の大きさは起動の設定から取る（#5120 の受け入れ条件 5） -----------------------------------


@pytest.mark.parametrize(("extension", "rejections"), [(5, 0), (5, 1), (1, 0)])
def test_issue_5120_5_drive_plan_takes_the_reserve_from_the_run_config(monkeypatch, extension: int, rejections: int) -> None:
    """`drive._plan` はコントラクトの既定を読まず `RunConfig.extension_rounds` を予備延長枠の基本の大きさにし、既定の区分では変更要求の回数を足す。"""
    from ndf.domains.crossreview import drive

    monkeypatch.setattr(drive, "_save", lambda run: None)
    cfg = SimpleNamespace(max_rounds=3, extension_rounds=extension, gate_rejections=rejections, round_pool="")
    got = drive._plan(SimpleNamespace(cfg=cfg, data={}, pool=None))
    assert (got.normal, got.reserve) == (3, extension + rejections)


@pytest.mark.parametrize(("pending_pool", "reserve", "recorded"), [("", 1 + 2, 2), ("design-g0", 1, 1)])
def test_drive_plan_adds_rejections_only_when_the_resumed_pool_is_the_default(
    monkeypatch, pending_pool: str, reserve: int, recorded: int
) -> None:
    """`--round-pool` と `--gate-rejections` を付けた起動が判定待ちのラウンドを再開するとき、回数を足すかは実際に再開する区分で決める
    （CLI のコントラクト。PR 5568 の指摘 r2-1）。単独の CLI 起動と工程から組んだ起動は同じ引数で同じエントリポイントを通るので、どちらもこの扱いになる。"""
    from ndf.domains.crossreview import drive

    monkeypatch.setattr(drive, "_save", lambda run: None)
    cfg = SimpleNamespace(max_rounds=3, extension_rounds=1, gate_rejections=2, round_pool="design-g1")
    pending = {rd.KIND: rd.NORMAL, **({rd.POOL: pending_pool} if pending_pool else {})}
    data = {drive.store.PENDING_REVIEW: {"record": pending}, rd.GATE_REJECTIONS: 1}
    run = SimpleNamespace(cfg=cfg, data=data, pool=None)
    got = drive._plan(run)
    assert run.pool == pending_pool and got.start is rd.Start.PENDING
    assert (got.reserve, data[rd.GATE_REJECTIONS]) == (reserve, recorded)
