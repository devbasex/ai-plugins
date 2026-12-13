"""端末で読む `ndf relay account list` の表（#5878）。"""

from __future__ import annotations

import time

import pytest

from ndf.contracts import result, text_view
from ndf.domains.relay import account_registry, account_table, accounts

FIVE = "2026-12-13T15:44:20.121221+00:00"  # JST では 2026-12-14 00:44
WEEK = "2026-12-18T03:00:00+00:00"  # JST では 2026-12-18 12:00
FETCHED = "2026-12-13T12:01:59.999999+00:00"  # JST では 2026-12-13 21:01


@pytest.fixture
def jst(monkeypatch):
    """利用者の時間帯を日本にする（抜けるときに元の時間帯へ戻す）。"""
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _oauth(name: str, five: float = 10.0, seven: float = 60.0, **more) -> dict:
    row = {
        "name": name,
        "kind": "oauth",
        "email": f"{name}-someone-long@example.com",
        "pinned": False,
        "fetched_at": FETCHED,
        "error": None,
        "percent": max(five, seven),
        "five_hour": five,
        "seven_day": seven,
        "five_hour_resets_at": FIVE,
        "seven_day_resets_at": WEEK,
        "capacity_declared": {},
        "state": "使える",
    }
    return {**row, **more}


def test_the_next_reset_is_the_earlier_window_or_the_full_one():
    """上限でない行は早く来る窓、上限の行は上限に当たった窓のリセット。"""
    assert account_table.next_reset(_oauth("a")) == FIVE
    assert account_table.next_reset(_oauth("b", five=100.0, state="上限")) == FIVE
    assert account_table.next_reset(_oauth("c", seven=100.0, state="上限")) == WEEK
    assert account_table.next_reset(_oauth("d", five=100.0, seven=100.0, state="上限")) == WEEK
    assert account_table.next_reset(_oauth("e", five_hour_resets_at=None)) == WEEK
    assert account_table.next_reset({"name": "k", "kind": "api_key", "state": "使える"}) is None


def test_the_table_shows_the_reset_and_the_fetch_time_in_the_user_zone(jst):
    """表の次のリセットと取得時刻は利用者の時間帯の `YYYY-MM-DD HH:MM`。上限の行はその窓のリセット。"""
    rows = [_oauth("free"), _oauth("weekly", seven=100.0, state="上限")]
    lines = account_table.list_text(result.result("relay", "ok", "登録", items=rows)).splitlines()
    assert lines[2].split() == ["名前", "5h", "7d", "月の額", "状態", "次のリセット", "取得時刻"]
    assert lines[4].split() == ["free", "10%", "60%", "-", "使える", "2026-12-14", "00:44", "2026-12-13", "21:01"]
    assert lines[5].split() == ["weekly", "10%", "100%", "-", "上限", "2026-12-18", "12:00", "2026-12-13", "21:01"]


def test_six_accounts_and_two_keys_fit_in_80_columns(jst):
    """アカウント 6 件・API キー 2 件の表の各行が 80 桁に収まり、理由は表の下に出る。メールアドレスは表に出さない。"""
    rows = [
        _oauth("work-main", pinned=True),
        _oauth("work-sub1", five=100.0, state="上限"),
        _oauth("work-sub2", fetched_at=None, error="timeout", state="使用率を取れなかった（timeout）"),
        _oauth("personal1", fetched_at=None, error="401", state=account_registry.RELOGIN_STATE),
        _oauth("personal2", five=0.0, seven=0.0),
        _oauth("team-ops", five=55.5, seven=99.0),
        {"name": "gmail-api", "kind": "api_key", "account": "gmail", "monthly_usd": 200.0, "state": "使える"},
        {"name": "backup-key", "kind": "api_key", "account": "backup", "monthly_usd": 1500.0, "state": "使える"},
    ]
    obj = result.result("relay", "ok", "登録: アカウント 6 件・API キー 2 件", items=rows, metrics={"accounts": 6, "keys": 2})
    text = account_table.list_text(obj)
    lines = text.splitlines()
    assert all(text_view.display_width(line) <= 80 for line in lines), [text_view.display_width(x) for x in lines]
    assert "example.com" not in text
    assert lines[-2:] == ["work-sub2: timeout", "personal1: 401"]
    assert any(line.startswith("work-sub2") and "取れない" in line for line in lines)
    assert any(line.split()[:4] == ["gmail-api", "-", "-", "$200"] for line in lines)


def test_the_usage_row_keeps_each_window_reset():
    """取得の記録の行に、5 時間と 7 日（最大の値を出した窓）のリセットの時刻を持たせる。過ぎた窓は持たない。"""
    now = 1000.0
    rec = {
        "windows": {
            "five_hour": {"percent": 30.0, "resets_at": now + 100},
            "seven_day": {"percent": 40.0, "resets_at": now + 900},
            "seven_day_scoped": {"opus": {"percent": 100.0, "resets_at": now + 500}},
        }
    }
    u = accounts.usage_row("a", rec, now)
    assert (u.five_resets_at, u.seven, u.seven_resets_at, u.limited) == (now + 100, 100.0, now + 500, True)
    gone = accounts.usage_row("b", {"windows": {"five_hour": {"percent": 30.0, "resets_at": now - 1}}}, now)
    assert gone.five_resets_at is None and gone.five == 0.0
