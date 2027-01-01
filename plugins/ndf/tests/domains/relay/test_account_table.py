"""端末で読む `ndf relay account list` の表（#5878）。"""

from __future__ import annotations

import time

import pytest

from ndf.contracts import result, text_view
from ndf.domains.relay import account_decide, account_registry, account_table, accounts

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
        "training": False,
        "training_reason": "oauth/account/settings.grove_enabled",
    }
    return {**row, **more}


def test_the_table_shows_both_resets_and_the_fetch_time_in_the_user_zone(jst):
    """5 時間の窓のリセットと取得時刻は時分、7 日の窓のリセットは月日時分（利用者の時間帯）で別の列に出す。"""
    rows = [_oauth("free"), _oauth("weekly", seven=100.0, state="上限", training=True)]
    lines = account_table.list_text(result.result("relay", "ok", "登録", items=rows)).splitlines()
    assert lines[2].split() == "名前 5h 7d 状態 学習 5h reset 7d reset login limit 取得".split()
    assert lines[4].split() == ["free", "10%", "60%", "使える", "Off", "00:44", "12-18", "12:00", "-", "21:01"]
    assert lines[5].split() == ["weekly", "10%", "100%", "上限", "On", "00:44", "12-18", "12:00", "-", "21:01"]


def _usage(name: str, seven: float, resets: float | None, limited: bool = False) -> account_decide.Usage:
    return account_decide.Usage(name, seven, 0.0, seven, resets, limited)


def test_5933_the_list_is_in_the_use_order_and_unknown_resets_go_last():
    """表は起動に使う順（7 日のリセットの早い順）。上限・取れなかった行・API キーは後ろに元の順で置く。"""
    rows = [
        _oauth("alpha"),
        _oauth("beta"),
        _oauth("full", seven=100.0, state="上限"),
        _oauth("lost", fetched_at=None, error="timeout"),
        {"name": "aaa-key", "kind": "api_key", "state": "使える"},
        _oauth("gamma"),
        _oauth("fresh", seven=0.0),
    ]
    usages = [
        _usage("alpha", 10.0, 5 * 86400.0),
        _usage("beta", 90.0, 3 * 3600.0),
        _usage("full", 100.0, 3600.0, limited=True),
        _usage("gamma", 50.0, 86400.0),
        _usage("fresh", 0.0, None),  # 7 日の窓が始まっていない
    ]
    got = account_table.use_order(rows, usages, account_decide.Need(5.0, 1.0), {})
    assert [r["name"] for r in got] == ["beta", "gamma", "alpha", "fresh", "full", "lost", "aaa-key"]


def test_limited_rows_follow_in_the_order_they_come_back():
    """上限の行は、使える行の後に、上限の窓のリセットの早い順に並ぶ（登録の順に残さない）。"""
    rows = [
        _oauth("g3", seven=100.0, state="上限", seven_day_resets_at="2026-12-16T00:00:00+00:00"),
        _oauth("gmail", seven=100.0, state="上限", seven_day_resets_at="2026-12-14T11:00:00+00:00"),
        _oauth("main", seven=100.0, state="上限", seven_day_resets_at="2026-12-14T21:00:00+00:00"),
        _oauth(
            "both",
            five=100.0,
            seven=100.0,
            state="上限",
            five_hour_resets_at="2026-12-14T05:00:00+00:00",
            seven_day_resets_at="2026-12-15T00:00:00+00:00",
        ),
        {"name": "team-api", "kind": "api_key", "state": "使える"},
        _oauth("alpha"),
    ]
    usages = [_usage("alpha", 60.0, 86400.0)] + [_usage(n, 100.0, None, limited=True) for n in ("g3", "gmail", "main", "both")]
    got = account_table.use_order(rows, usages, account_decide.Need(5.0, 1.0), {})
    assert [r["name"] for r in got] == ["alpha", "gmail", "main", "both", "g3", "team-api"]


def test_six_accounts_and_two_keys_fit_in_80_columns(jst):
    """アカウント 6 件・API キー 2 件の表の各行が 80 桁に収まり、理由は表の下に出る。メールアドレスは表に出さない。"""
    rows = [
        _oauth("work-main", pinned=True),
        _oauth("work-sub1", five=100.0, state="上限"),
        _oauth("work-sub2", fetched_at=None, error="timeout", state="使用率を取れなかった（timeout）"),
        _oauth("personal1", fetched_at=None, error="401", state=account_registry.RELOGIN_STATE),
        _oauth("personal2", five=0.0, seven=0.0, training=None, training_reason="HTTP 500"),
        _oauth("team-ops", five=55.5, seven=99.0),
        {"name": "gmail-api", "kind": "api_key", "account": "gmail", "monthly_usd": 200.0, "state": "使える"},
        {"name": "backup-key", "kind": "api_key", "account": "backup", "monthly_usd": 1500.0, "state": "使える"},
    ]
    obj = result.result("relay", "ok", "登録: アカウント 6 件・API キー 2 件", items=rows, metrics={"accounts": 6, "keys": 2})
    text = account_table.list_text(obj)
    lines = text.splitlines()
    assert all(text_view.display_width(line) <= 80 for line in lines), [text_view.display_width(x) for x in lines]
    assert "example.com" not in text
    assert "work-sub2: timeout" in lines and "personal1: 401" in lines and lines[-1] == "personal2: HTTP 500"
    assert any(line.startswith("work-sub2") and "取れない" in line for line in lines)
    assert any(line.split()[:4] == ["gmail-api", "-", "-", "使える"] for line in lines) and "$" not in text


def test_6586_the_login_expiry_is_in_the_row_of_the_account(jst):
    """ログインの期限は行の列に、利用者の時間帯で出す。切れたログイン（状態で見分ける）・期限の無い API キーは `-` で、表の下には出さない。"""
    rows = [
        _oauth("work1", login_expires_at="2027-01-12T18:11:00+00:00"),
        _oauth("work2", login_expires_at=None, state=account_registry.RELOGIN_STATE),
        {"name": "key", "kind": "api_key", "monthly_usd": 200.0, "state": "使える", "training": False},
    ]
    lines = account_table.list_text(result.result("relay", "ok", "登録", items=rows), 120).splitlines()
    assert [line.split() for line in lines[4:]] == [
        ["work1", "10%", "60%", "使える", "Off", "00:44", "12-18", "12:00", "01-13", "03:11", "21:01"],
        ["work2", "10%", "60%", "要再登録", "Off", "00:44", "12-18", "12:00", "-", "21:01"],
        ["key", "-", "-", "使える", "Off", "-", "-", "-", "-"],
    ]


HEADS = ["名前", "5h", "7d", "状態", "学習", "5h reset", "7d reset", "login limit", "取得"]


def _table(name: str, width: int) -> list[str]:
    """1 件の表の行（見出し・区切り・1 件）。"""
    rows = [_oauth(name, state=account_registry.RELOGIN_STATE, login_expires_at=WEEK)]
    return account_table.list_text(result.result("relay", "ok", "登録", items=rows), width).splitlines()[2:]


def _words(heads: list[str]) -> list[str]:
    return " ".join(heads).split()


@pytest.mark.parametrize("name", ["a1", "work-main", "仕事用の長い名前のアカウント"])
@pytest.mark.parametrize("width", [80, 120, 200])
def test_8078_each_account_is_one_line_within_the_terminal(jst, name, width):
    """端末の幅に 1 件 1 行で収まる。幅があれば、どの列も省かず、列の間も詰めない。"""
    lines = _table(name, width)
    assert len(lines) == 3 and max(text_view.display_width(line) for line in lines) <= width
    assert lines[2].startswith(name)
    assert width == 80 or (lines[0].split() == _words(HEADS) and "5h reset  7d reset" in lines[0])


@pytest.mark.parametrize(("width", "dropped"), [(65, 0), (64, 1), (59, 1), (58, 2), (53, 3), (44, 4), (32, 5), (21, 5)])
def test_8078_a_narrow_terminal_drops_columns_in_the_fixed_order(jst, width, dropped):
    """幅が足りないほど、取得・学習・5h reset・7d reset・login limit の順に省く。名前・使用率・状態は残る。"""
    lines = _table("a1", width)
    gone = ["取得", "学習", "5h reset", "7d reset", "login limit"][:dropped]
    assert lines[0].split() == _words([h for h in HEADS if h not in gone])
    assert lines[2].split()[:4] == ["a1", "10%", "60%", "要再登録"]
    assert max(text_view.display_width(line) for line in lines) <= width


def test_8078_a_long_name_is_cut_only_after_every_droppable_column(jst):
    """省ける列をすべて省いても入らなければ、名前の末尾を切って 1 行に収める。"""
    lines = _table("a-very-long-account-name", 30)
    assert lines[2].split() == ["a-very-long-…", "10%", "60%", "要再登録"]
    assert max(text_view.display_width(line) for line in lines) <= 30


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
