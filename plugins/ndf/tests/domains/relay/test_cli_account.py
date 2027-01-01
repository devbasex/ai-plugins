"""`ndf relay account list` が打った時点の使用率で出す（#5215 の Task 2。受け入れ条件 1・2・3・7・9）。

偽の API（httpcore と同じく trace を呼ぶ偽の転送）・差し替えた時計・一時ディレクトリの登録簿で、`cli.main` を通して確かめる。
本物の時間は待たない。トークンの値はすべて偽の値。
"""

from __future__ import annotations

import json
import os
import signal
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import httpcore
import httpx
import pytest

from ndf.adapters import claude_usage, training
from ndf.contracts import internal, result, text_view
from ndf.domains.relay import account_fresh, account_training, accounts, cli, cli_account, launch_target, wrapper_winsize
from ndf.domains.relay import account_registry as reg

NOW = 1_795_000_000.0
LATER = NOW + 3600
WEEK = NOW + 5 * 86400
ACCESS = "fake-access-u5215-list"
REFRESH = "fake-refresh-u5215-list"
TOKEN_BODY = {"access_token": "fake-new-access-u5215-list", "expires_in": 3600, "refresh_token": "fake-new-refresh-u5215-list"}

WITH_TRAINING = account_training.with_training


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def _usage_body(five: float = 40) -> dict:
    return {"five_hour": {"utilization": five, "resets_at": _iso(LATER)}, "seven_day": {"utilization": 20, "resets_at": _iso(WEEK)}}


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".test.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


class _Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class _Api(httpx.BaseTransport):
    """偽の API。名前ごとの応答は認可ヘッダーのアクセストークンで引く（`usage` は名前 → 応答の並び）。"""

    def __init__(self, usage: dict | None = None, token=(200, TOKEN_BODY), on_post=None) -> None:
        self.usage = usage or {}
        self.token, self.on_post = token, on_post
        self.gets: list[str] = []
        self.grove: dict[str, tuple[int, object]] = {}  # アクセストークン → 学習の設定の応答（既定は Off）
        self.training: list[tuple[str, str]] = []  # 学習の設定への (メソッド, アクセストークン)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        trace = request.extensions.get("trace")
        if trace is not None:
            trace("http11.send_request_headers.started", {"request": httpcore.Request(request.method.encode(), str(request.url))})
            trace("http11.send_request_headers.complete", {"return_value": None})
        who = request.headers.get("authorization", "").removeprefix("Bearer ")
        if str(request.url) == training.CLAUDE_URL:
            self.training.append((request.method, who))
            status, body = self.grove.get(who, (200, {"grove_enabled": False}))
        elif request.method == "GET" and str(request.url) == claude_usage.USAGE_URL:
            self.gets.append(who)
            status, body = self.usage.get(who, (200, _usage_body()))
        elif request.method == "POST" and str(request.url) == claude_usage.TOKEN_URL:
            if self.on_post:
                self.on_post()
            status, body = self.token
        else:
            return httpx.Response(404)
        return httpx.Response(status, json=body)


@pytest.fixture
def world(tmp_path, monkeypatch) -> dict:
    """登録簿（動いていない OAuth のアカウントを置く）と、差し替えた時計と転送を `cli_account` へ入れる手を返す。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    shared = tmp_path / "shared"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(shared))
    monkeypatch.delenv("NDF_SHARED_CONFIG_DIR", raising=False)
    monkeypatch.delenv("NDF_ACCOUNTS_DIR", raising=False)
    monkeypatch.delenv("NDF_SUPERVISE_CLAUDE_FALLBACK", raising=False)
    _write_json(shared / ".claude.json", {"projects": {}})
    _write_json(shared / reg.CRED_FILE, {"claudeAiOauth": _oauth("fake-shared-access")})
    return {"store": shared / "ndf" / "accounts"}


def _oauth(access: str, expires: float = LATER) -> dict:
    return {"accessToken": access, "refreshToken": REFRESH, "expiresAt": int(expires * 1000), "scopes": ["user:profile"]}


def _add(w: dict, name: str, expires: float = LATER, needs_relogin: bool = False, oauth: dict | None = None) -> None:
    acc = w["store"] / name
    _write_json(
        acc / reg.ACCOUNT_FILE,
        {"name": name, "email": f"{name}@example.com", "needs_relogin": needs_relogin, "generation": "g1"},
    )
    _write_json(acc / reg.CONFIG_FILE, {"oauthAccount": {"emailAddress": f"{name}@example.com"}})
    _write_json(acc / reg.CRED_FILE, {"claudeAiOauth": oauth or _oauth(f"tok-{name}", expires)})


# リフレッシュトークンの期限が切れて Claude Code がログインを終えた認証ファイル（#5215 の追加の報告の形のまま）
ENDED_LOGIN = {"accessToken": "", "refreshToken": "", "expiresAt": 0, "scopes": ["user:profile"], "loginEnded": "time_limit"}


def _record(w: dict, name: str, at: float) -> None:
    _write_json(
        accounts.fetch_path(w["store"], name, "g1"),
        {"at": at, "fetched_at": at, "error": None, "windows": {"five_hour": {"percent": 5.0, "resets_at": LATER}}},
    )


def _install(monkeypatch, api: _Api, clock: _Clock, mono: _Clock, runner: account_fresh.FreshRunner | None = None) -> None:
    """一覧の時計・単調時計・取得の転送と並べ方を差し替える。取得の本体は本物のまま。"""
    real = account_fresh.fetch_fresh_all
    runner = runner or account_fresh.FreshRunner(
        start=lambda job: job(), take=lambda q, left: account_fresh._next_result(q, 0), monotonic=mono
    )
    monkeypatch.setattr(cli_account, "time", SimpleNamespace(time=clock, monotonic=mono))
    _route_training(monkeypatch, api)
    monkeypatch.setattr(
        account_fresh,
        "fetch_fresh_all",
        lambda store, generations, since, deadline: real(store, generations, since, deadline, accounts.FetchOptions(api, clock), runner),
    )


@pytest.fixture(autouse=True)
def _no_real_training(monkeypatch):
    """`_install` を呼ばないテストの一覧も、本物の学習の設定へ通信しない。"""
    _route_training(monkeypatch, _Api())


def _route_training(monkeypatch, api: _Api) -> None:
    monkeypatch.setattr(account_training, "with_training", partial(WITH_TRAINING, transport=api))


def _list(capsys, last_result) -> dict:
    capsys.readouterr()
    assert cli.main(["account", "list"]) == 0
    return last_result(capsys.readouterr().out)


def _by(got: dict) -> dict:
    return {r["name"]: r for r in got["items"]}


# ---------------------------------------------------------------- 受け入れ条件 1・7: 打つたびにアカウントの数だけ API を呼ぶ


def test_c1_c7_list_fetches_every_account_once_even_right_after_the_last_fetch(world, monkeypatch, capsys, last_result):
    for name in ("work1", "work2", "work3"):
        _add(world, name)
        _record(world, name, NOW - 10)  # 300 秒の間隔の中
    api = _Api({"tok-work2": (200, _usage_body(five=77))})
    _install(monkeypatch, api, _Clock(NOW + 1), _Clock(985.0))
    by = _by(_list(capsys, last_result))
    assert sorted(api.gets) == ["tok-work1", "tok-work2", "tok-work3"]
    assert by["work2"]["five_hour"] == 77.0 and by["work1"]["five_hour"] == 40.0  # 一覧の値はその応答の値
    for row in by.values():
        assert row["error"] is None and row["fetched_at"] == "2026-11-18T11:06:41.000000+00:00" and row["state"] == "使える"


# ---------------------------------------------------------------- 受け入れ条件 2: 続けて 2 回打つと 2 回とも呼ぶ


def test_c2_two_lists_in_a_row_both_call_the_api_and_the_second_is_later(world, monkeypatch, capsys, last_result):
    _add(world, "work1")
    api, clock = _Api(), _Clock(NOW + 1.25)
    _install(monkeypatch, api, clock, _Clock(985.0))
    first = _by(_list(capsys, last_result))["work1"]
    clock.t = NOW + 1.75  # 同じ秒の中で続けて打つ
    second = _by(_list(capsys, last_result))["work1"]
    assert len(api.gets) == 2
    # 秒で切り捨てると、1 回目は打った時刻（.25 秒）より前に、2 回目は 1 回目と同じ時刻に見える
    assert first["fetched_at"] == "2026-11-18T11:06:41.250000+00:00" and second["fetched_at"] == "2026-11-18T11:06:41.750000+00:00"


# ---------------------------------------------------------------- 受け入れ条件 3: 取れなかった行は理由を出し、数値を出さない


def test_c3_a_failed_account_shows_the_code_and_no_number_while_others_keep_theirs(world, monkeypatch, capsys, last_result):
    _add(world, "work1")
    _add(world, "work2")
    _record(world, "work1", NOW - 10)  # 古い記録の数値（5%）を今の値として出さない
    api = _Api({"tok-work1": (429, {})})
    _install(monkeypatch, api, _Clock(NOW + 1), _Clock(985.0))
    by = _by(_list(capsys, last_result))
    bad, good = by["work1"], by["work2"]
    assert bad["error"] == "http-429" and bad["fetched_at"] is None
    assert bad["percent"] is None and bad["five_hour"] is None and bad["seven_day"] is None
    assert bad["state"] == "使用率を取れなかった（http-429）"
    assert good["error"] is None and good["five_hour"] == 40.0 and good["state"] == "使える"


def test_c3_the_command_exits_zero_on_every_failure_code(world, monkeypatch, capsys, last_result):
    _add(world, "work1")
    _install(monkeypatch, _Api({"tok-work1": (500, {})}), _Clock(NOW + 1), _Clock(985.0))
    got = _list(capsys, last_result)  # 終了コード 0 は _list が確かめる
    assert _by(got)["work1"]["error"] is not None and got["status"] == "ok"


def test_c3_an_ended_login_is_listed_as_relogin_with_the_fix_while_a_429_stays_temporary(world, monkeypatch, capsys, last_result):
    """リフレッシュトークンの期限切れ（トークンが空・`loginEnded` が `time_limit`）は、待っても直らないので「再登録が要る」と
    直し方の 1 行で出す。一時的な 429 は今どおり「取れなかった」のまま。どちらも数値を出さない。"""
    _add(world, "ended", oauth=ENDED_LOGIN)
    _add(world, "busy")
    _record(world, "ended", NOW - 86400)  # 最後に取れた古い記録（5%）を今の値として出さない
    api = _Api({"tok-busy": (429, {})})
    _install(monkeypatch, api, _Clock(NOW + 1), _Clock(985.0))
    got = _list(capsys, last_result)
    by = _by(got)
    ended, busy = by["ended"], by["busy"]
    assert ended["state"] == reg.RELOGIN_STATE and ended["fetched_at"] is None
    assert ended["percent"] is None and ended["five_hour"] is None and ended["seven_day"] is None
    assert busy["state"] == "使用率を取れなかった（http-429）" and busy["percent"] is None
    assert api.gets == ["tok-busy"]  # 空のトークンは送らない
    assert reg.load(world["store"], "ended").needs_relogin is True
    assert reg.load(world["store"], "busy").needs_relogin is False
    assert got["warnings"] == [launch_target.RELOGIN_LINE.format(name="ended")]


def test_c3_an_empty_access_token_with_a_usable_refresh_token_stays_temporary(world, monkeypatch, capsys, last_result):
    """アクセストークンだけが空なら、リフレッシュトークンで直りうるので再登録が要ると記録しない。"""
    _add(world, "work1", oauth={**ENDED_LOGIN, "refreshToken": REFRESH})
    _install(monkeypatch, _Api(), _Clock(NOW + 1), _Clock(985.0))
    got = _list(capsys, last_result)
    row = _by(got)["work1"]
    assert row["state"] == "使用率を取れなかった（token）" and row["percent"] is None
    assert (
        reg.load(world["store"], "work1").needs_relogin is False and "warnings" not in got
    )  # 直し方の行が無い（空の一覧は結果に載らない）


# ---------------------------------------------------------------- 学習の設定（#6584）


def test_list_shows_the_training_setting_read_on_every_call(world, monkeypatch, capsys, last_result):
    for name in ("off", "on", "fails"):
        _add(world, name)
    _add(world, "stale", expires=NOW - 60)  # 期限切れ。使用率の取得が更新した後のトークンで確かめる
    _add(world, "ended", needs_relogin=True)
    api = _Api()
    api.grove = {"tok-on": (200, {"grove_enabled": True}), "tok-fails": (500, {})}
    _install(monkeypatch, api, _Clock(NOW + 1), _Clock(985.0))
    before = training.save([training.Reading("claude", False, "今のアカウントの記録")], NOW).read_bytes()

    got = _list(capsys, last_result)

    by = _by(got)
    assert {n: r["training"] for n, r in by.items()} == {"off": False, "on": True, "fails": None, "stale": False, "ended": None}
    assert by["fails"]["training_reason"] == "HTTP 500" and "ログインが切れている" in by["ended"]["training_reason"]
    assert by["fails"]["five_hour"] == 40.0 and by["fails"]["state"] == "使える"  # 確かめられなくても使用率は出る
    # On でも書き換えず、記録も変えない
    assert sorted(api.training) == [("GET", t) for t in sorted(["tok-off", "tok-on", "tok-fails", "fake-new-access-u5215-list"])]
    assert training.cache_path().read_bytes() == before
    text = json.dumps(got)
    assert "tok-" not in text and "fake-new-access" not in text
    _list(capsys, last_result)
    assert len(api.training) == 8  # 打つたびに確かめる


def test_list_keeps_the_other_rows_when_one_check_breaks(world, monkeypatch, capsys, last_result):
    _add(world, "good")
    _add(world, "odd", oauth=_oauth("tok-日本語"))  # 見出しへ載せられないトークン
    _install(monkeypatch, _Api(), _Clock(NOW + 1), _Clock(985.0))

    got = _list(capsys, last_result)

    by = _by(got)
    assert by["good"]["training"] is False and by["odd"]["training"] is None
    assert "日本語" not in json.dumps(got, ensure_ascii=False)


@pytest.mark.parametrize(
    ("fallback", "expected"),
    [("CLAUDE_CODE_USE_BEDROCK=1 AWS_REGION=us-east-1", False), ("ANTHROPIC_AUTH_TOKEN=sk-fake-metered", None), ("AWS_REGION=x", None)],
)
def test_list_judges_the_metered_and_key_rows_without_sending(world, monkeypatch, capsys, last_result, fallback, expected):
    reg.make_store(world["store"])
    reg.write(reg.book_path(world["store"]), {"version": 1, "use": "off", "keys": {"k1": {"key": "sk-fake", "account": "x"}}})
    monkeypatch.setenv("NDF_SUPERVISE_CLAUDE_FALLBACK", fallback)
    api = _Api()
    _install(monkeypatch, api, _Clock(NOW + 1), _Clock(985.0))

    got = _list(capsys, last_result)

    by = _by(got)
    assert by["k1"]["training"] is False and by[reg.METERED]["training"] is expected
    assert api.training == [] and "sk-fake" not in json.dumps(got)


# ---------------------------------------------------------------- 一覧のそのほかの行


def test_6586_list_shows_the_login_expiry_of_each_account_and_no_token(world, monkeypatch, capsys, last_result):
    """アカウントごとにログインの期限を出す。資格情報に期限が無い・時刻にできなければ null。トークンの値は出さない。"""
    ends = {"work1": (LATER + 86400) * 1000, "work2": None, "work3": "soon", "work4": 1e300}
    for name, ms in ends.items():
        _add(world, name, oauth={**_oauth(f"tok-{name}"), **({} if ms is None else {"refreshTokenExpiresAt": ms})})
    _install(monkeypatch, _Api({}), _Clock(NOW), _Clock(1000.0))
    capsys.readouterr()
    assert cli.main(["account", "list"]) == 0
    out = capsys.readouterr().out
    by = _by(last_result(out))
    assert {n: r["login_expires_at"] for n, r in by.items()} == {
        "work1": internal.stamp(LATER + 86400),
        "work2": None,
        "work3": None,
        "work4": None,
    }
    assert "tok-" not in out and REFRESH not in out


@pytest.mark.parametrize(
    ("size", "limit", "all_columns"),
    [((24, 120), 120, True), ((24, 60), 60, False), (None, 80, False)],
    ids=["wide", "narrow", "pipe"],
)
def test_8078_the_table_follows_the_terminal_and_a_pipe_gets_a_fixed_width(world, monkeypatch, capsys, size, limit, all_columns):
    """表は出すときの端末の幅に合わせる。端末でない出力は、環境変数 COLUMNS があっても 80 桁で出す。"""
    _add(world, "a-very-long-account-name-of-32ch")
    _install(monkeypatch, _Api(), _Clock(NOW), _Clock(1000.0))
    monkeypatch.setenv("COLUMNS", "200")
    monkeypatch.setattr(wrapper_winsize, "dims", lambda: size)
    monkeypatch.setattr(result, "_chosen", result.TEXT)
    capsys.readouterr()
    assert cli.main(["account", "list"]) == 0
    head, line, row = capsys.readouterr().out.splitlines()[2:5]
    assert row.startswith("a-very-long-account-name-of-32ch") and text_view.display_width(line) <= limit
    assert ("取得" in head) is all_columns and "状態" in head


def test_no_oauth_account_still_lists_the_key_rows_and_calls_nothing(world, monkeypatch, capsys, last_result):
    reg.make_store(world["store"])
    reg.write(reg.book_path(world["store"]), {"version": 1, "use": "off", "keys": {"k1": {"key": "sk-fake", "account": "x"}}})
    api = _Api()
    _install(monkeypatch, api, _Clock(NOW + 1), _Clock(985.0))
    got = _list(capsys, last_result)
    assert [r["name"] for r in got["items"]] == ["k1"] and api.gets == []


def test_a_registration_that_needs_relogin_keeps_the_relogin_state_and_the_code(world, monkeypatch, capsys, last_result):
    _add(world, "work1", needs_relogin=True)
    _install(monkeypatch, _Api({"tok-work1": (401, {})}), _Clock(NOW + 1), _Clock(985.0))
    got = _list(capsys, last_result)
    row = _by(got)["work1"]
    assert row["state"] == reg.RELOGIN_STATE and row["error"] is not None and row["five_hour"] is None
    assert got["warnings"] == [launch_target.RELOGIN_LINE.format(name="work1")]


# ---------------------------------------------------------------- 受け入れ条件 9: 締切をまたいで更新が拒まれた行


def _deferred(mono: _Clock, before_take=None):
    """取得を溜めておき、一覧が結果を受け取りに来たときにテストが順に走らせる差し替え（本物のスレッドと時間を使わない）。

    `before_take` は溜めた取得を走らせた後、結果を受け取る前に呼ぶ（シグナルを渡すなど）。結果は溜まった分だけ受ける。
    """
    jobs: list = []

    def take(q, left):
        while jobs:
            jobs.pop(0)()
        if before_take is not None:
            before_take()
        return account_fresh._next_result(q, 0)

    return account_fresh.FreshRunner(start=jobs.append, take=take, monotonic=mono)


def test_c9_a_refresh_rejected_after_the_deadline_is_listed_as_timeout_and_relogin(world, monkeypatch, capsys, last_result, held_writes):
    """POST を 12 秒より前に始め、通信の期限（3 秒）の内に拒否を受ける。拒否を保存するために登録の排他を取り直す間に締切（15 秒）を
    過ぎる。締切の後に終わった結果は採らず、その行を `timeout` と「再登録が要る」で出す。`needs_relogin` の記録は、一覧が保存待ちに
    入ってから進める（入る前は記録されていない）。"""
    _add(world, "work1", expires=NOW - 10)  # アクセストークンが切れていて更新を始める
    clock, mono = _Clock(NOW + 1), _Clock(985.0)  # 締切は 985 + 15 = 1000、POST を始めてよいのは 997 まで
    posted: list[bool] = []
    real_locked = reg.locked

    @contextmanager
    def locked(store, name, *args, **kwargs):
        with real_locked(store, name, *args, **kwargs):
            if posted:  # 拒否を受けた後に取り直した排他（拒否の保存）の中で締切を越える
                mono.t = 1001.0
            yield

    monkeypatch.setattr(reg, "locked", locked)
    held_writes.hold(reg, "mark_relogin", None)
    waited: list[tuple[float, bool]] = []
    held_writes.on_wait = lambda: waited.append((mono.t, reg.load(world["store"], "work1").needs_relogin))
    # 拒否の応答は時計を進めずに返す（通信の期限の内）
    _install(monkeypatch, _Api(token=(400, {}), on_post=lambda: posted.append(True)), clock, mono, _deferred(mono))
    row = _by(_list(capsys, last_result))["work1"]
    assert posted and waited == [(1001.0, False)]  # 締切の後に、記録の前の保存待ちに入った
    assert row["error"] == "timeout" and row["state"] == reg.RELOGIN_STATE
    assert row["percent"] is None and reg.load(world["store"], "work1").needs_relogin is True


# ---------------------------------------------------------------- 一覧の取得の間に受けた SIGTERM


class _BrokenStderr:
    """読み手が閉じたパイプの標準エラー。書こうとした回数を数え、`BrokenPipeError` を投げる。"""

    def __init__(self) -> None:
        self.tries = 0

    def write(self, text: str) -> int:
        self.tries += 1
        raise BrokenPipeError(32, "Broken pipe")

    def flush(self) -> None:
        self.tries += 1
        raise BrokenPipeError(32, "Broken pipe")


def _auth_access(w: dict, name: str) -> str:
    return json.loads((w["store"] / name / reg.CRED_FILE).read_text(encoding="utf-8"))["claudeAiOauth"]["accessToken"]


@pytest.mark.parametrize(
    ("first", "term_at", "broken_stderr"),
    [
        (signal.SIGTERM, None, False),  # 更新の POST の応答を待つ間に SIGTERM
        (signal.SIGINT, "before_cleanup", False),  # Ctrl+C を捕まえてから後始末に入るまでの間に SIGTERM
        (signal.SIGINT, "while_saving", False),  # Ctrl+C の後、保存を待つ間に SIGTERM
        (signal.SIGINT, "while_saving", True),  # 同じ。標準エラーのパイプが閉じている
    ],
)
def test_sigterm_resends_only_after_the_new_token_is_saved(world, monkeypatch, held_writes, first, term_at, broken_stderr):
    """更新の POST の応答を待つ間に中断か `SIGTERM` を受けても、新しいトークンを認証ファイルへ保存してから `SIGTERM` を送り直す。

    取得の本体（更新の POST と認証ファイルへの保存）は本物を動かし、順序はテストが進める（本物のスレッドと時間を使わない）。
    1 つ目のシグナルは、POST を送った後・応答を保存する前（偽の API の `on_post`）にハンドラーへ渡し、ハンドラーが投げた例外は
    一覧が結果を受け取りに来た時点で投げ直す（主スレッドに届いた形）。認証ファイルへの保存は、中断を受けた一覧が保存待ちに
    入ってから進める。保存待ちを飛ばすか、送り直しがハンドラーの中で起きれば、旧いトークンで記録される。
    2 つ目のシグナルは 1 回だけ渡す。
    """
    _add(world, "work1", expires=NOW - 10)  # アクセストークンが切れていて更新を始める
    pending: list[BaseException] = []
    resent: list[tuple[int, str]] = []
    raised_by_second: list[BaseException] = []
    sent: list[int] = []
    stderr = _BrokenStderr()
    # 送り直した時点の認証ファイルのトークンを記録する（本物の既定の扱いでは pytest ごと終わる）
    monkeypatch.setattr(cli_account.signal, "raise_signal", lambda signum: resent.append((signum, _auth_access(world, "work1"))))

    def on_post() -> None:
        try:
            signal.getsignal(first)(first, None)
        except BaseException as exc:  # noqa: BLE001 1 つ目のシグナルは例外になる約束（主スレッドで投げ直す）
            pending.append(exc)

    def second() -> None:
        """2 つ目のシグナルを 1 回だけ渡す。例外にしたら記録し、後の手順はそのまま進める。"""
        if sent:
            return
        sent.append(signal.SIGTERM)
        try:
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        except BaseException as exc:  # noqa: BLE001 2 つ目のシグナルは例外にしない約束（したら下で落とす）
            raised_by_second.append(exc)

    real_cleanup = account_fresh._interrupted
    held_writes.hold(accounts.account_dir, "replace_auth", True)
    if term_at == "while_saving":
        held_writes.on_wait = second

    def cleanup(gate) -> None:
        if term_at == "before_cleanup":
            second()
        real_cleanup(gate)

    monkeypatch.setattr(account_fresh, "_interrupted", cleanup)
    if broken_stderr:
        monkeypatch.setattr(sys, "stderr", stderr)

    def deliver() -> None:
        assert len(pending) == 1, "取得が更新の POST を送らなかった"
        raise pending[0]

    mono = _Clock(985.0)
    _install(monkeypatch, _Api(on_post=on_post), _Clock(NOW + 1), mono, _deferred(mono, deliver))
    previous = {s: signal.signal(s, h) for s, h in ((signal.SIGINT, signal.default_int_handler), (signal.SIGTERM, signal.SIG_DFL))}
    try:
        with pytest.raises(KeyboardInterrupt):
            cli.main(["account", "list"])
        assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL and signal.getsignal(signal.SIGINT) is signal.default_int_handler
    finally:
        for s, h in previous.items():
            signal.signal(s, h)
    assert raised_by_second == [] and sent == ([signal.SIGTERM] if term_at else []) and held_writes.waits >= 1
    assert resent == [(signal.SIGTERM, TOKEN_BODY["access_token"])]  # 新しいトークンを保存した後に 1 回だけ送り直した
    assert stderr.tries == 0  # ハンドラーは標準エラーへ書かない（読み手が止まっても終われる）


def test_the_save_notice_does_not_raise_on_a_broken_stderr(monkeypatch):
    """後始末の知らせは、標準エラーへ書けなくても例外にしない（保存待ちを抜けない）。"""
    stderr = _BrokenStderr()
    monkeypatch.setattr(sys, "stderr", stderr)
    account_fresh.tell_saving()
    assert stderr.tries >= 1


# ---------------------------------------------------------------- _oauth_rows の行の組み立て


def _fresh_row(name: str, percent: float = 30.0, limited: bool = False):
    return account_fresh.account_decide.Usage(name, percent, percent, None, None, limited)


def _rows(world, fresh: dict, rows: list | None = None):
    out, _ = reg.list_rows(world["store"], {}, None, lambda generations: (rows or [], fresh))
    return {r["name"]: r for r in out}


def test_rows_state_follows_the_fetch_result(world):
    for name in ("ok", "limited", "norow", "failed", "relogin", "late", "gone"):
        _add(world, name)
    _add(world, "marked", needs_relogin=True)
    fresh = {
        "ok": account_fresh.Fresh(NOW, None, _fresh_row("ok")),
        "limited": account_fresh.Fresh(NOW, None, _fresh_row("limited", 100.0, True)),
        "norow": account_fresh.Fresh(NOW, None, None),
        "failed": account_fresh.Fresh(None, "429"),
        "relogin": account_fresh.Fresh(None, "401", None, True),
        "late": account_fresh.Fresh(None, "timeout", None, True),  # 取得の途中で再ログインが要ると分かった
        "marked": account_fresh.Fresh(NOW, None, _fresh_row("marked")),  # 取得の前から記録がある
    }
    by = _rows(world, fresh, [fresh[n].row for n in ("ok", "limited", "marked")])
    assert by["ok"]["state"] == "使える" and by["ok"]["fetched_at"] == "2026-11-18T11:06:40.000000+00:00" and by["ok"]["error"] is None
    assert by["limited"]["state"] == "上限"
    assert by["norow"]["state"] == "残量不明" and by["norow"]["fetched_at"] == "2026-11-18T11:06:40.000000+00:00"
    assert by["failed"]["state"] == "使用率を取れなかった（429）" and by["failed"]["percent"] is None
    assert by["relogin"]["state"] == reg.RELOGIN_STATE and by["relogin"]["error"] == "401"
    assert by["late"]["state"] == reg.RELOGIN_STATE and by["late"]["error"] == "timeout"
    assert by["marked"]["state"] == reg.RELOGIN_STATE
    assert by["gone"]["state"] == "残量不明" and "fetched_at" not in by["gone"]  # 結果の無い名前は何も足さない


def test_rows_keep_a_broken_registration_as_it_was(world):
    _add(world, "work1")
    (world["store"] / "work2").mkdir()
    (world["store"] / "work2" / reg.ACCOUNT_FILE).write_text("{broken", encoding="utf-8")
    seen: list = []

    def usages(generations):
        seen.append(dict(generations))
        return [], {}

    rows, warnings = reg.list_rows(world["store"], {}, None, usages)
    assert seen == [{"work1": "g1"}] and len(warnings) == 1  # 壊れた登録は取らない
    assert {r["name"]: r["state"] for r in rows} == {"work1": "残量不明", "work2": "broken"}


def test_rows_skip_a_registration_removed_while_reading(world, monkeypatch):
    # 名前を並べた後に登録が消えたら（`load` が None）、行も警告も出さず、使用率も引かない
    _add(world, "work1")
    _add(world, "gone")
    loaded = reg.load
    monkeypatch.setattr(reg, "load", lambda store, name: None if name == "gone" else loaded(store, name))
    seen: list = []
    rows, warnings = reg.list_rows(world["store"], {}, None, lambda generations: (seen.append(dict(generations)) or [], {}))
    assert ([r["name"] for r in rows], warnings, seen) == (["work1"], [], [{"work1": "g1"}])
