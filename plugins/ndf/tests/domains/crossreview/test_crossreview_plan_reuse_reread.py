"""`rounds_decide.plan` の前回の結果の再利用（`REUSE`）と前のバージョンの記録の読み直し（`reread` の `RERUN`）の判定。

両者は「変更要求が増えていない」と「PR 全体の最後のラウンドが収束か責了」を共通の条件に持つ。条件の組み合わせごとの起動の扱いを縛る。
"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd

CR = rd.CHANGES_REQUIRED
FIX = {"fixed": ["r1-1"]}


def _r(n: int, verdict: str, pool: Optional[str] = None, **extra: Any) -> dict:
    row: dict[str, Any] = {"round": n, "verdict": verdict, rd.KIND: rd.NORMAL, rd.LAST: False, **extra}
    if pool is not None:
        row[rd.POOL] = pool
    return row


def _plan(rounds: list[dict], *, reusable: bool, reread: bool, rejections: int = 0, recorded: int = 0, pool: str = "") -> rd.RoundPlan:
    return rd.plan(rounds, None, rd.Counts(4, 2, rejections, recorded), reusable, pool=pool, reread=reread)


@pytest.mark.parametrize("verdict", fin.REVIEWED)
@pytest.mark.parametrize(
    ("reusable", "reread", "start", "flag"),
    [
        (True, False, rd.Start.REUSE, False),
        # 両方満たせば再利用が先に当たり、読み直しのフラグは立たない
        (True, True, rd.Start.REUSE, False),
        (False, True, rd.Start.RERUN, True),
        (False, False, rd.Start.RERUN, False),
    ],
)
def test_reviewed_last_round_without_new_rejections(verdict: str, reusable: bool, reread: bool, start: rd.Start, flag: bool) -> None:
    rows = [_r(1, CR, fix=FIX), _r(2, verdict)]
    got = _plan(rows, reusable=reusable, reread=reread)
    assert (got.start, got.reread) == (start, flag)
    assert (got.normal_used, got.extension_used, got.stopped_kind, got.stopped_extended) == (2, 0, None, None)


@pytest.mark.parametrize(("reusable", "reread"), [(True, False), (False, True), (True, True)])
def test_new_rejection_disables_both_reuse_and_reread(reusable: bool, reread: bool) -> None:
    rows = [_r(1, CR, fix=FIX), _r(2, fin.CONVERGED)]
    got = _plan(rows, reusable=reusable, reread=reread, rejections=2, recorded=1)
    assert (got.start, got.reread, got.rejections, got.reserve) == (rd.Start.REJECTED, False, 2, 4)


@pytest.mark.parametrize(("reusable", "reread"), [(True, False), (False, True), (True, True)])
def test_new_rejection_with_no_rounds_in_the_default_pool_starts_first(reusable: bool, reread: bool) -> None:
    """変更要求が増えていれば、既定の区分に記録が無くても再利用も読み直しもせず、通常ラウンドから始める。"""
    rows = [_r(1, CR, pool="A", fix=FIX), _r(2, fin.CONVERGED, pool="A")]
    got = _plan(rows, reusable=reusable, reread=reread, rejections=1)
    assert (got.start, got.reread, got.normal_used, got.extension_used) == (rd.Start.FIRST, False, 0, 0)


@pytest.mark.parametrize(
    ("reusable", "reread", "start", "flag"), [(True, False, rd.Start.REUSE, False), (False, True, rd.Start.RERUN, True)]
)
def test_rejection_equal_to_the_record_is_not_new(reusable: bool, reread: bool, start: rd.Start, flag: bool) -> None:
    rows = [_r(1, CR, fix=FIX), _r(2, fin.CONVERGED)]
    got = _plan(rows, reusable=reusable, reread=reread, rejections=1, recorded=1)
    assert (got.start, got.reread) == (start, flag)


@pytest.mark.parametrize(
    ("reusable", "reread", "start", "flag"), [(True, False, rd.Start.REUSE, False), (False, True, rd.Start.RERUN, True)]
)
def test_named_pool_ignores_the_rejection_argument(reusable: bool, reread: bool, start: rd.Start, flag: bool) -> None:
    rows = [_r(1, CR, pool="A", fix=FIX), _r(2, fin.CONVERGED, pool="A")]
    got = _plan(rows, reusable=reusable, reread=reread, rejections=3, pool="A")
    assert (got.start, got.reread, got.rejections, got.reserve) == (start, flag, 0, 2)


@pytest.mark.parametrize(
    ("last", "start"),
    [
        (_r(2, fin.MAX_ROUNDS), rd.Start.RERUN),
        (_r(2, fin.OSCILLATING), rd.Start.RERUN),
        (_r(2, fin.ERROR), rd.Start.RESUME),
        (_r(2, fin.INCOMPLETE_REVIEWERS), rd.Start.RESUME),
        (_r(2, CR, fix=FIX), rd.Start.RESUME),
    ],
)
@pytest.mark.parametrize(("reusable", "reread"), [(True, False), (False, True), (True, True)])
def test_unreviewed_last_round_falls_through_to_the_record(last: dict, start: rd.Start, reusable: bool, reread: bool) -> None:
    """PR 全体の最後のラウンドが収束でも責了でもなければ、再利用も読み直しもせず、区分の最後の記録で決める。"""
    got = _plan([_r(1, CR, fix=FIX), last], reusable=reusable, reread=reread)
    assert (got.start, got.reread) == (start, False)


@pytest.mark.parametrize(
    ("reusable", "reread", "start", "flag"), [(True, False, rd.Start.REUSE, False), (False, True, rd.Start.RERUN, True)]
)
def test_decision_follows_the_last_round_of_the_whole_pr_not_of_the_pool(reusable: bool, reread: bool, start: rd.Start, flag: bool) -> None:
    """起動の区分の最後が上限で止まっていても、PR 全体の最後が収束なら再利用か読み直しになる。"""
    rows = [_r(1, fin.ERROR, pool="A"), _r(2, fin.CONVERGED, pool="B")]
    got = _plan(rows, reusable=reusable, reread=reread, pool="A")
    assert (got.start, got.reread, got.normal_used) == (start, flag, 1)


@pytest.mark.parametrize(("reusable", "reread"), [(True, False), (False, True), (True, True)])
def test_converged_pool_does_not_help_when_the_whole_pr_last_round_is_not_reviewed(reusable: bool, reread: bool) -> None:
    rows = [_r(1, fin.CONVERGED, pool="A"), _r(2, fin.ERROR, pool="B")]
    got = _plan(rows, reusable=reusable, reread=reread, pool="A")
    assert (got.start, got.reread) == (rd.Start.RERUN, False)


@pytest.mark.parametrize(("reusable", "reread"), [(True, False), (False, True)])
def test_pending_round_wins_over_reuse_and_reread(reusable: bool, reread: bool) -> None:
    rows = [_r(1, fin.CONVERGED)]
    got = rd.plan(rows, _r(2, CR), rd.Counts(4, 2, 0, 0), reusable, reread=reread)
    assert (got.start, got.reread) == (rd.Start.PENDING, False)
