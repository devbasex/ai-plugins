"""ログインの期限の予告（#6586）: 3 日前から 1 日に 1 回まで、登録し直すと止まり、読めない期限では出さない。"""

from __future__ import annotations

import json
import math
import time
from types import SimpleNamespace

import pytest

from ndf.domains.hooks import outbox
from ndf.domains.hooks.guards import login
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


SLACK = {"SLACK_BOT_TOKEN": "fake-token", "SLACK_CHANNEL_ID": "C0"}


class _Host(wrapper_fetch.FetchSteps):
    """`Wrapper` の代わりに、予告の手が読む属性だけを持つ。"""

    def __init__(self, store, ends, environ):
        self.store, self.reads, self.said, self.logged = store, [], [], []
        self.s = SimpleNamespace(state_dir=store / "state", cwd=store, environ=environ)
        self.reader = SimpleNamespace(login_ends=lambda now: (self.reads.append(now), ends)[1])
        self._say, self._log = self.said.append, self.logged.append


@pytest.fixture
def sent(monkeypatch):
    got = []
    monkeypatch.setattr(outbox, "notify", lambda state, kind, payload, env: got.append((kind, payload["text"])))
    monkeypatch.setattr(outbox, "lenient_notify_env", lambda env, cwd: env)
    return got


def test_a_running_wrapper_sends_the_notice_once_a_day_and_never_shows_it(tmp_path, sent):
    """動き続けるラッパーも、起動の後に期限が近づいたアカウントを通知の送り先へ知らせる。画面には出さない（#7049）。"""
    host = _Host(tmp_path, {"work1": NOW + 3 * DAY + 1800}, SLACK)
    for at in (NOW, NOW + 3599, NOW + 3600, NOW + 7200):
        host._tell_logins(at)
    assert host.reads == [NOW, NOW + 3600, NOW + 7200]
    ((kind, text),) = sent
    assert kind == "login-expiry" and "work1" in text and host.said == []
    host._tell_logins(NOW + 3600 + DAY)
    assert len(sent) == 2 and host.said == []


def test_a_wrapper_without_a_destination_does_not_silence_one_that_has_it(tmp_path, sent):
    ends = {"work1": NOW + DAY}
    bare = _Host(tmp_path, ends, {})
    bare._tell_logins(NOW)
    assert sent == [] and bare.said == []
    _Host(tmp_path, ends, SLACK)._tell_logins(NOW)
    assert len(sent) == 1


def test_a_notice_that_cannot_be_queued_is_logged_and_does_not_stop_the_wrapper(tmp_path, sent, monkeypatch):
    def broken(*args):
        raise OSError("書けない")

    monkeypatch.setattr(outbox, "notify", broken)
    host = _Host(tmp_path, {"work1": NOW + DAY}, SLACK)
    host._tell_logins(NOW)
    assert host.logged == [{"kind": "login_notice_failed", "error": "OSError"}]


@pytest.mark.parametrize("slack_first", [True, False])
def test_the_slack_notice_and_the_talk_notice_do_not_stop_each_other(tmp_path, sent, slack_first):
    """Slack への送信と hook の案内は、どちらが先でも両方が届く（#7049）。"""
    host, state = _Host(tmp_path, {"work1": NOW + DAY}, SLACK), tmp_path / "state"
    told = []

    def talk():
        login.claim_rows(state, {}, NOW)  # 共通の fixture が、裏の処理の起動を止めている
        path = login.record_path(state)
        path.write_text(json.dumps({**login.read_notices(path), "rows": [{"name": "work1", "text": "work1"}]}), encoding="utf-8")
        told.extend(login.claim_rows(state, {}, NOW))

    for step in (lambda: host._tell_logins(NOW), talk) if slack_first else (talk, lambda: host._tell_logins(NOW)):
        step()
    assert len(sent) == 1 and told == ["work1"]
