"""触る場所の観測の PR の一覧の走査（#4295）。ページの取得と時計は差し替え、走査の結果と持ち越す値をそのまま確かめる。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from ndf.progress.plan import touches
from ndf.progress.plan import touches_decide as decide

START = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
SKEW = timedelta(seconds=300)
SINCE = START - SKEW


def _at(minutes):
    return START + timedelta(minutes=minutes)


def _pull(number, updated):
    return decide.Pull("o/r", number, "main", "head", "o/r", "sha", updated)


def _full(first, updated=None):
    return [_pull(first + i, updated or _at(1)) for i in range(decide.PAGE_SIZE)]


@pytest.fixture
def listing(monkeypatch):
    """`_list_page` の偽物。`answers` を打った順に返し（例外は投げる）、読んだページを `read` に集める。"""
    fake = SimpleNamespace(answers=[], read=[], now=0.0, tick=0.0, told=[])

    def list_page(_ctx, cwd, repo, page):
        assert (cwd, repo) == ("/clone", "o/r")
        fake.read.append(page)
        fake.now += fake.tick
        answer = fake.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(touches, "_list_page", list_page)
    monkeypatch.setattr(touches, "_tell", fake.told.append)
    monkeypatch.setattr(touches, "time", SimpleNamespace(monotonic=lambda: fake.now))
    return fake


def _ctx(pages=10, memory=None):
    return touches.Cycle(spec={}, memory=memory or touches.Memory(), deadline=100.0, github_deadline=100.0, pages=pages, skew=300.0)


def _targets(ended=False, started_at=START):
    return [SimpleNamespace(clone="/clone", ended=ended, row=SimpleNamespace(started_at=started_at))]


def _scan(ctx, targets=None):
    return touches._list_pulls(ctx, "o/r", targets or _targets())


def test_no_started_row_and_no_since_reads_nothing(listing):
    ctx = _ctx()
    assert _scan(ctx, _targets(started_at=None)) == touches._Scan()
    assert listing.read == [] and ctx.memory.since == {}


def test_the_first_since_is_the_earliest_start_minus_the_skew(listing):
    listing.answers = [(_at(10), [])]
    ctx = _ctx()
    got = _scan(ctx, _targets(started_at=_at(5)) + _targets() + _targets(started_at=None))
    assert got == touches._Scan(date=_at(10), since=SINCE, complete=True)
    assert ctx.memory.since == {"o/r": _at(10)} and ctx.memory.scans == {}


def test_pages_are_read_until_an_older_pull_and_older_pulls_are_dropped(listing):
    old, same = _pull(998, SINCE - timedelta(seconds=1)), _pull(999, SINCE)
    listing.answers = [(_at(10), _full(0)), (_at(11), [same, old])]
    ctx = _ctx()
    got = _scan(ctx)
    assert listing.read == [1, 2]
    assert got.pulls == _full(0) + [same]
    assert (got.date, got.since, got.complete, got.listed, got.failed) == (_at(10), SINCE, True, False, None)
    assert ctx.memory.since == {"o/r": _at(10)} and ctx.memory.scans == {}


def test_a_full_page_with_an_older_pull_ends_the_scan(listing):
    listing.answers = [(_at(10), _full(0)[:-1] + [_pull(999, SINCE - timedelta(seconds=1))])]
    got = _scan(_ctx())
    assert listing.read == [1] and got.complete and len(got.pulls) == decide.PAGE_SIZE - 1


def test_the_page_limit_stops_the_scan_and_the_next_one_resumes_it(listing):
    listing.answers = [(_at(10), _full(0)), (_at(11), _full(100))]
    ctx = _ctx(pages=2)
    got = _scan(ctx)
    assert (got.date, got.complete, got.failed, len(got.pulls)) == (_at(10), False, None, 200)
    assert ctx.memory.since == {"o/r": SINCE} and ctx.memory.scans == {"o/r": (_at(10), 3)}
    listing.answers = [(_at(20), [])]
    got = _scan(ctx)
    # 続きから読んだ走査は 1 ページ目の時刻を持たず、読み取り済み時刻は走査を始めた時刻になる
    assert listing.read == [1, 2, 3] and got.complete and got.date is None
    assert ctx.memory.since == {"o/r": _at(10)} and ctx.memory.scans == {}


def test_a_failed_first_page_keeps_no_resume_point(listing):
    listing.answers = [touches.FetchError("down")]
    ctx = _ctx()
    assert _scan(ctx) == touches._Scan(since=SINCE, failed="down")
    assert listing.told == ["down"] and ctx.memory.since == {"o/r": SINCE} and ctx.memory.scans == {}


def test_a_failed_later_page_keeps_the_read_pulls_and_the_resume_point(listing):
    listing.answers = [(_at(10), _full(0)), touches.FetchError("down")]
    ctx = _ctx()
    got = _scan(ctx)
    assert (got.date, got.complete, got.failed, len(got.pulls)) == (_at(10), False, "down", 100)
    assert ctx.memory.since == {"o/r": SINCE} and ctx.memory.scans == {"o/r": (_at(10), 2)}
    # 続きのページも失敗すれば、同じ続きの位置を持ち越す
    listing.answers = [touches.FetchError("again")]
    assert _scan(ctx).failed == "again"
    assert ctx.memory.scans == {"o/r": (_at(10), 2)}


def test_the_deadline_stops_the_scan_between_pages(listing):
    listing.answers = [(_at(10), _full(0))]
    listing.tick = 100.0
    ctx = _ctx()
    got = _scan(ctx)
    assert listing.read == [1] and not got.complete and got.failed is None
    assert ctx.memory.scans == {"o/r": (_at(10), 2)}


@pytest.mark.parametrize("moved, numbers", [(_at(9), [5]), (_at(11), [5, 7])])
def test_an_ended_row_rereads_the_first_page(listing, moved, numbers):
    again = _pull(7, moved)
    listing.answers = [(_at(10), [_pull(5, _at(1))]), (_at(12), [again])]
    ctx = _ctx()
    got = _scan(ctx, _targets(ended=True))
    assert listing.read == [1, 1] and got.complete and got.listed
    assert [p.number for p in got.pulls] == numbers
    assert got.date == _at(10) and ctx.memory.since == {"o/r": _at(10)}


def test_an_unconfirmed_reread_still_advances_since(listing):
    listing.answers = [(_at(10), []), (_at(12), _full(0, _at(11)))]
    ctx = _ctx()
    got = _scan(ctx, _targets(ended=True))
    assert got.complete and not got.listed and len(got.pulls) == 100
    assert ctx.memory.since == {"o/r": _at(10)}


def test_a_failed_reread_does_not_advance_since(listing):
    listing.answers = [(_at(10), []), touches.FetchError("down")]
    ctx = _ctx()
    got = _scan(ctx, _targets(ended=True))
    assert got.complete and not got.listed and got.failed == "down"
    assert ctx.memory.since == {"o/r": SINCE} and ctx.memory.scans == {}


def test_a_reread_without_time_left_leaves_the_scan_unfinished(listing):
    listing.answers = [(_at(10), [])]
    listing.tick = 100.0
    ctx = _ctx()
    got = _scan(ctx, _targets(ended=True))
    assert listing.read == [1] and not got.complete and got.failed is None
    assert ctx.memory.since == {"o/r": SINCE} and ctx.memory.scans == {}
