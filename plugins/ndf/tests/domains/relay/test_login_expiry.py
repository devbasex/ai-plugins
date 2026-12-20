"""ログインの期限の予告（#6586）: 3 日前から 1 日に 1 回まで、登録し直すと止まり、読めない期限では出さない。"""

from __future__ import annotations

import math
import time
from types import SimpleNamespace

import pytest

from ndf.domains.hooks import outbox
from ndf.domains.relay import login_expiry, wrapper_fetch

DAY = 86400.0
NOW = 1_800_000_000.0


@pytest.fixture
def jst(monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_the_notice_names_the_account_the_expiry_and_the_command(tmp_path, jst):
    (line,) = login_expiry.claim_notices(tmp_path, {"work1": NOW + DAY}, NOW)  # 2027-01-16 17:00 JST
    assert "work1" in line and "01-16 17:00" in line and "ndf relay account add work1" in line


@pytest.mark.parametrize("left, told", [(3 * DAY + 1, 0), (3 * DAY, 1), (1, 1), (0, 0), (-DAY, 0)])
def test_the_notice_starts_three_days_before_and_ends_at_the_expiry(tmp_path, left, told):
    assert len(login_expiry.claim_notices(tmp_path, {"work1": NOW + left}, NOW)) == told


def test_each_account_is_told_at_most_once_a_day(tmp_path):
    ends = {"work1": NOW + 2.5 * DAY}
    assert len(login_expiry.claim_notices(tmp_path, ends, NOW)) == 1
    ends["work2"] = NOW + 2.5 * DAY
    (other,) = login_expiry.claim_notices(tmp_path, ends, NOW + DAY - 1)
    assert "work2" in other
    (again,) = login_expiry.claim_notices(tmp_path, ends, NOW + DAY)
    assert "work1" in again


def test_registering_again_stops_the_notice(tmp_path):
    assert login_expiry.claim_notices(tmp_path, {"work1": NOW + DAY}, NOW)
    assert login_expiry.claim_notices(tmp_path, {"work1": NOW + 28 * DAY}, NOW + DAY) == []


@pytest.mark.parametrize("end", [None, math.inf, -math.inf, math.nan])
def test_an_unreadable_expiry_is_neither_told_nor_shown(tmp_path, end):
    assert login_expiry.claim_notices(tmp_path, {"work1": end}, NOW) == []
    assert login_expiry.expiry_cell(end) is None


def test_a_notice_that_cannot_be_recorded_is_not_told(tmp_path, monkeypatch):
    def broken(path, data):
        raise OSError("書けない")

    monkeypatch.setattr(login_expiry.reg, "write", broken)
    assert login_expiry.claim_notices(tmp_path, {"work1": NOW + DAY}, NOW) == []


def test_a_running_wrapper_checks_the_expiry_every_hour(tmp_path, monkeypatch):
    """動き続けるラッパーも、起動の後に期限が近づいたアカウントを知らせる。"""
    monkeypatch.setattr(outbox, "notify", lambda *a: False)
    reads, said = [], []

    class Host(wrapper_fetch.FetchSteps):
        store = tmp_path
        s = SimpleNamespace(state_dir=tmp_path, cwd=tmp_path, environ={})
        reader = SimpleNamespace(login_ends=lambda now: (reads.append(now), {"work1": NOW + 3 * DAY + 1800})[1])
        _say = staticmethod(said.append)

    host = Host()
    for at in (NOW, NOW + 3599, NOW + 3600):
        host._tell_logins(at)
    assert reads == [NOW, NOW + 3600] and len(said) == 1
