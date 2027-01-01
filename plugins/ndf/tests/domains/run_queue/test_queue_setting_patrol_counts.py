"""設定の調べごとの数の並びと、減らないときの知らせ（#7951）: 調べと前の並びを渡し、残す並び・知らせ・通知を確かめる。"""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from ndf.core import setting_decisions as core
from ndf.core import settings
from ndf.domains.queue import setting_patrol_counts as counts
from ndf.domains.queue.setting_patrol_counts import Notice, Part, Reason

IN_REPO = [key for key, found in settings.definitions().items() if core.record_home(found) == settings.REPO]
PERSONAL = [key for key, found in settings.definitions().items() if core.record_home(found) != settings.REPO]
KEYS = 6
VALUE = core.Now(core.Value(False, None), "", False)


def judged(keys: Sequence[str], undecided: int, not_needed: int = 0) -> list[core.Judged]:
    """先頭の `undecided` 個が決めていない、末尾の `not_needed` 個が決めなくてよい、ほかは決めたキー。"""
    decided = len(keys) - undecided - not_needed
    states = [core.UNDECIDED] * undecided + [core.DECIDED] * decided + [core.NOT_NEEDED] * not_needed
    return [core.Judged(key, state, core.AI, VALUE) for key, state in zip(keys, states, strict=True)]


def survey(repo: int, personal: int = 0, *, periodic: bool = True, at: str = "2027-01-10") -> counts.Survey:
    return counts.Survey(at, periodic, [*judged(IN_REPO[:KEYS], repo), *judged(PERSONAL[:KEYS], personal)])


def series(*surveys: counts.Survey | None) -> tuple[counts.Row, ...]:
    rows: tuple[counts.Row, ...] = ()
    for one in surveys:
        rows = counts.added(rows, one)
    return rows


def undecided(rows: Sequence[counts.Row], part: Part = Part.REPO) -> list[int]:
    return [row.counts[part][core.UNDECIDED] for row in rows]


def test_series_keeps_the_counts_of_each_part_in_order() -> None:
    rows = series(survey(5, 2), survey(3, 2), survey(3, 4))
    assert undecided(rows) == [5, 3, 3]
    assert undecided(rows, Part.PERSONAL) == [2, 2, 4]
    assert rows[0].counts[Part.REPO] == {"total": KEYS, core.DECIDED: 1, core.UNDECIDED: 5, core.NOT_NEEDED: 0}


@pytest.mark.parametrize(("rounds", "first", "length"), [(89, 0, 89), (90, 0, 90), (91, 1, 90)])
def test_series_keeps_only_the_latest_90(rounds: int, first: int, length: int) -> None:
    rows = series(*(survey(1, at=str(number)) for number in range(rounds)))
    assert [row.at for row in rows] == [str(number) for number in range(first, first + length)]


def test_failed_survey_is_not_added_even_to_a_full_series() -> None:
    rows = series(*(survey(1, at=str(number)) for number in range(90)))
    assert counts.added(rows, None) == rows


@pytest.mark.parametrize(
    ("before", "now", "left"),
    [(4, 3, None), (4, 4, 4), (4, 5, 5), (4, 0, None), (0, 0, None), (0, 1, 1)],
)
def test_notice_only_when_some_are_left_and_not_fewer(before: int, now: int, left: int | None) -> None:
    found = counts.undecreased(series(survey(before)), survey(now), {})
    assert found == ({} if left is None else {Part.REPO: Notice(left, ())})


def test_parts_are_compared_separately() -> None:
    # リポジトリの側は減り、PC と個人の側は同じ。合計では減っている
    assert counts.undecreased(series(survey(5, 2)), survey(3, 2), {}) == {Part.PERSONAL: Notice(2, ())}


def test_first_periodic_survey_gives_no_notice() -> None:
    assert counts.undecreased((), survey(4), {}) == {}
    assert counts.undecreased(series(survey(4, periodic=False)), survey(4), {}) == {}


def test_version_survey_is_not_used_for_the_comparison() -> None:
    # 間の、バージョンが上がったときの調べと比べると、減った・増えたの判定が逆になる
    assert counts.undecreased(series(survey(4), survey(2, periodic=False)), survey(3), {}) == {}
    assert counts.undecreased(series(survey(3), survey(5, periodic=False)), survey(4), {}) == {Part.REPO: Notice(4, ())}
    assert counts.undecreased(series(survey(4)), survey(4, periodic=False), {}) == {}


def test_failed_survey_is_not_used_for_the_comparison() -> None:
    assert counts.undecreased(series(survey(4), None), survey(4), {}) == {Part.REPO: Notice(4, ())}
    assert counts.undecreased(series(survey(4)), None, {}) == {}


@pytest.mark.parametrize("reason", [reason for reason in Reason if reason != Reason.NEW_KEYS])
def test_reason_applies_only_to_the_part_whose_key_is_left(reason: Reason) -> None:
    held = {reason: [IN_REPO[0]]}
    assert counts.undecreased(series(survey(2, 2)), survey(2, 2), held) == {
        Part.REPO: Notice(2, (reason,)),
        Part.PERSONAL: Notice(2, ()),
    }


def test_reason_of_a_decided_key_is_left_out() -> None:
    held = {Reason.ISSUE: [IN_REPO[KEYS - 1]], Reason.ANSWER: [IN_REPO[1]]}
    assert counts.undecreased(series(survey(2)), survey(2), held) == {Part.REPO: Notice(2, (Reason.ANSWER,))}


def test_reasons_are_in_the_same_order_whatever_the_given_order() -> None:
    held = {Reason.UNSETTLED: [IN_REPO[0]], Reason.ANSWER: [IN_REPO[1]]}
    assert counts.undecreased(series(survey(2)), survey(2), held)[Part.REPO].reasons == (Reason.ANSWER, Reason.UNSETTLED)


@pytest.mark.parametrize(("not_needed", "reasons"), [(0, (Reason.NEW_KEYS,)), (1, ())])
def test_new_key_is_a_reason_unless_it_needs_no_decision(not_needed: int, reasons: tuple[Reason, ...]) -> None:
    grown = counts.Survey("2027-01-11", True, judged(IN_REPO[: KEYS + 1], 3, not_needed))
    assert counts.undecreased(series(survey(3)), grown, {}) == {Part.REPO: Notice(3, reasons)}


def test_sent_again_only_when_the_count_or_the_reasons_differ() -> None:
    notice = Notice(4, (Reason.ANSWER,))
    sent = {Part.REPO: notice}
    assert counts.to_send({Part.REPO: notice}, {}) == {Part.REPO: notice}
    assert counts.to_send({Part.REPO: notice}, sent) == {}
    for changed in (Notice(5, (Reason.ANSWER,)), Notice(4, (Reason.ISSUE,))):
        assert counts.to_send({Part.REPO: changed}, sent) == {Part.REPO: changed}
    # 変わったまとまりだけを送る
    assert counts.to_send({Part.REPO: notice, Part.PERSONAL: notice}, sent) == {Part.PERSONAL: notice}
