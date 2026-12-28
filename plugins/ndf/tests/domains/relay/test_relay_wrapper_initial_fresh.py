"""最初のセグメントの選択を、打った時点の使用率で行う（#5215 の Task 3。受け入れ条件 4・5・6・7・10、決定 4・9）。

詳細設計の「最初のセグメントの選択」の単体テストの観点の `_initial`・`_launch_target`・`_fallback`・`Choice`・
`Inputs.excluded` と、`relay.cli._run` の割り込みの信号を縛る。取得は `Settings.fresh` へ差し替えた偽物か、偽の転送を渡した
`fetch_fresh_all` で行い、本物のネットワークと時間を使わない。値はすべて偽の値。
"""

from __future__ import annotations

import io
import json
import os
import shutil
import signal
import sys
import termios
import time
from pathlib import Path

import httpcore
import httpx
import pytest

from ndf import identity
from ndf.adapters import claude_usage, cli_floor
from ndf.contracts import facts
from ndf.domains.relay import (
    account_choice,
    account_decide,
    account_dir,
    account_fresh,
    accounts,
    cli,
    launch_inputs,
    launch_target,
    markers,
    signals,
    stop_signal,
    switch_decide,
    wrapper,
    wrapper_launch,
)
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay.account_decide import Usage
from ndf.domains.relay.account_fresh import Fresh
from relay_children import FakeChild, Spawner, clock_ticks, make_settings, no_work, put_usages, register, rows_of

BEDROCK_DECL = "CLAUDE_CODE_USE_BEDROCK=1 AWS_REGION=us-east-1"
FETCHED = 1_795_000_000.0


@pytest.fixture(autouse=True)
def cli_version(monkeypatch):
    # 起動の前の下限の確かめも差し替え、ホストの本物の Claude Code の `--version` を子プロセスで打たない
    monkeypatch.setattr(account_choice, "claude_version", lambda env, cwd, exe_of=None: "2.1.330")
    monkeypatch.setattr(cli_floor, "require", lambda *a, **k: False)


def ok(name: str, five: float, limited: bool = False) -> Fresh:
    return Fresh(FETCHED, None, Usage(name, five, five, None, None, limited))


def failed(code: str = "429") -> Fresh:
    return Fresh(None, code)


class FakeFresh:
    """`Settings.fresh` の偽物。名前ごとの結果を返し、呼ばれた世代の表を残す（無い名前は `timeout`）。"""

    def __init__(self, **results: Fresh) -> None:
        self.results = results
        self.calls: list[dict[str, str]] = []

    def __call__(self, store, generations, since, deadline):
        self.calls.append(dict(generations))
        return {n: self.results.get(n, failed(account_fresh.FRESH_TIMEOUT)) for n in generations}


def _run(tmp_path, children, fresh, environ=None, prepare=None, raw_done=None, prompt="最初の 1 行", wall=None):
    s = make_settings(tmp_path, environ={**make_settings(tmp_path).environ, **(environ or {})}, fresh=fresh)
    spawn = Spawner(children)
    out = io.BytesIO()
    w = wrapper.Wrapper(s, spawn=spawn, clock=clock_ticks(), out=out, wall=wall)
    w.raw_done = raw_done
    if prepare:
        prepare(s.state_dir)
    try:
        ended = w.run(prompt)
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    return ended, spawn, w, out.getvalue().decode("utf-8", errors="replace")


def _envs(spawn) -> list:
    return [env.get("NDF_CLAUDE_ACCOUNT") for _, env in spawn.calls]


def _choice(w) -> dict:
    return rows_of(w, "account_choice")[0]


# ---------------------------------------------------------------- 受け入れ条件 4・7: API の今の値で選ぶ


class _Api(httpx.BaseTransport):
    """偽の使用率の API。httpcore と同じく trace に要求のヘッダーの書き込みを知らせてから、名前の順に `fives` の値を返す。"""

    def __init__(self, fives: list[float]) -> None:
        self.fives, self.gets = list(fives), 0

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        trace = request.extensions.get("trace")
        if trace is not None:
            trace("http11.send_request_headers.started", {"request": httpcore.Request(request.method.encode(), str(request.url))})
            trace("http11.send_request_headers.complete", {"return_value": None})
        if request.method != "GET" or str(request.url) != claude_usage.USAGE_URL:
            return httpx.Response(404)
        five = self.fives[self.gets]
        self.gets += 1
        later = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() + 3600))
        return httpx.Response(200, json={"five_hour": {"utilization": five, "resets_at": later}, "seven_day": None})


def _live_tokens(store, *names) -> None:
    """登録の資格情報に期限を付ける（更新の POST を打たせない）。"""
    for n in names:
        oauth = {"accessToken": f"fake-access-{n}", "refreshToken": f"fake-refresh-{n}", "expiresAt": int((time.time() + 7200) * 1000)}
        (store / n / reg.CRED_FILE).write_text(json.dumps({"claudeAiOauth": oauth}))


def test_5215_4_7_right_after_the_last_fetch_the_start_fetches_each_account_once_and_skips_the_api_limit(tmp_path):
    # 受け入れ条件 4・7: 最後の取得の直後でも、起動の選択はアカウントの数だけ API を呼び、記録では使えるが API で上限の名前を選ばない
    store = register(tmp_path, "work1", "work2")
    _live_tokens(store, "work1", "work2")
    put_usages(store, [Usage("work1", 5.0, 5.0, None, None, False), Usage("work2", 50.0, 50.0, None, None, False)], time.time() - 10)
    api = _Api([100.0, 40.0])  # 名前の順に work1・work2

    def fresh(st, generations, since, deadline):
        runner = account_fresh.FreshRunner(
            start=lambda job: job(), take=lambda q, left: account_fresh._next_result(q, 0), monotonic=lambda: deadline - 15
        )
        return account_fresh.fetch_fresh_all(st, generations, since, deadline, accounts.FetchOptions(api), runner)

    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], fresh)
    assert api.gets == 2 and _envs(spawn) == ["work2"]


def test_5215_4_the_start_chooses_by_the_fetched_rows_not_the_record(tmp_path):
    store = register(tmp_path, "work1", "work2")
    put_usages(store, [Usage("work1", 5.0, 5.0, None, None, False), Usage("work2", 50.0, 50.0, None, None, False)])
    fake = FakeFresh(work1=ok("work1", 100.0, limited=True), work2=ok("work2", 60.0))
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], fake)
    assert fake.calls == [{"work1": "g1", "work2": "g1"}] and _envs(spawn) == ["work2"]


def test_5215_7_the_fetch_runs_even_when_an_account_is_explicit(tmp_path):
    register(tmp_path, "work1", "work2")
    fake = FakeFresh(work1=ok("work1", 10.0), work2=ok("work2", 10.0))
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], fake, {"NDF_CLAUDE_ACCOUNT": "work2"})
    assert len(fake.calls) == 1 and _envs(spawn) == ["work2"]


def test_5215_no_oauth_account_fetches_nothing_and_says_nothing(tmp_path):
    register(tmp_path)
    fake = FakeFresh()
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], fake)
    assert fake.calls == [] and _envs(spawn) == [None]
    assert "使用率" not in shown


def test_5215_raw_done_is_called_once_after_the_fetch(tmp_path):
    register(tmp_path, "work1")
    order: list[str] = []
    fake = FakeFresh(work1=ok("work1", 10.0))

    def fresh(*a):
        order.append("fetch")
        return fake(*a)

    _run(tmp_path, [FakeChild([], 0)], fresh, raw_done=lambda: order.append("raw_done"))
    assert order == ["fetch", "raw_done"]


# ---------------------------------------------------------------- 受け入れ条件 5: 取れなかった名前は後に回し、1 行を出す


def test_5215_5_an_unknown_account_is_tried_after_the_fetched_one_with_one_line(tmp_path):
    register(tmp_path, "work1", "work2")
    fake = FakeFresh(work1=failed("429"), work2=ok("work2", 60.0))
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], fake)
    assert _envs(spawn) == ["work2"]
    assert shown.count(wrapper_launch.FRESH_PARTIAL_LINE.format(names="work1（429）")) == 1
    row = _choice(w)
    assert row["unknown"] == ["work1"] and row["order"] == ["work2", "work1"]


def test_5215_5_an_unknown_explicit_name_is_tried_even_if_its_old_record_is_limited(tmp_path):
    # `_launch_target` は今回の取得の行で上限を判定し、行に無い（取れなかった）名前を上限として外さない
    store = register(tmp_path, "work1", "work2")
    put_usages(store, [Usage("work1", None, None, None, None, True)])
    fake = FakeFresh(work1=failed("timeout"), work2=ok("work2", 100.0, limited=True))
    children = [FakeChild([], 0), FakeChild([], 0)]  # 起動の後は記録の上限で替えうる（最初の起動先だけを見る）
    ended, spawn, w, _ = _run(tmp_path, children, fake, prepare=lambda state: accounts.use(state, "work1"))
    assert _envs(spawn)[0] == "work1"


# ---------------------------------------------------------------- 受け入れ条件 5: ログインが期限で終わったアカウントは選ばない

# 利用者の報告（#5215 の追加の報告、2026-12-05）の認証ファイルの形: トークンが空・`expiresAt` が 0・`loginEnded` が "time_limit"
ENDED_LOGIN = {"claudeAiOauth": {"accessToken": "", "refreshToken": "", "expiresAt": 0, "loginEnded": "time_limit"}}


def _end_login(store, name) -> None:
    (store / name / reg.CRED_FILE).write_text(json.dumps(ENDED_LOGIN))


def test_5215_5_an_ended_login_is_not_started_even_among_the_unknown_and_is_told_once(tmp_path, monkeypatch):
    # 取れなかった名前（work2）は後に回して試すが、ログインが期限で終わった名前（work1）は取りにいかず、用意もせず、再登録の 1 行で知らせる
    store = register(tmp_path, "work1", "work2", "work3")
    _end_login(store, "work1")
    prepared: list[str] = []
    real = account_dir.prepare
    monkeypatch.setattr(account_dir, "prepare", lambda st, n, *a: (prepared.append(n), real(st, n, *a))[1])
    fake = FakeFresh(work2=failed("429"), work3=ok("work3", 60.0))
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], fake)
    assert fake.calls == [{"work2": "g1", "work3": "g1"}] and _choice(w)["order"] == ["work3", "work2"]
    assert _envs(spawn) == ["work3"] and "work1" not in prepared
    assert shown.count(launch_target.RELOGIN_LINE.format(name="work1")) == 1


def test_5215_5_an_explicit_ended_login_is_not_started_when_nothing_was_fetched(tmp_path):
    # どれも取れないときは明示だけを試すが、明示がログインの終わった名前なら起動せず、既定のログインへ替える
    store = register(tmp_path, "work1", "work2")
    _end_login(store, "work1")
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], FakeFresh(work2=failed("429")), {"NDF_CLAUDE_ACCOUNT": "work1"})
    assert _envs(spawn) == [None] and spawn.gated == []
    assert shown.count(launch_target.RELOGIN_LINE.format(name="work1")) == 1


def test_5215_5_the_inputs_exclude_an_ended_login_as_unusable_until_it_logs_in_again(tmp_path):
    store = register(tmp_path, "work1", "work2")
    _end_login(store, "work1")
    s = make_settings(tmp_path)
    r = launch_inputs.Reader(store, s.state_dir, s.environ, tmp_path, [wrapper.CLAUDE])
    now = time.time()
    got = r.read(now, True)
    assert got.candidates() == ["work2"] and got.excluded("work1") == "unusable"
    _live_tokens(store, "work1")  # ndf relay account add work1 で登録し直した後の認証ファイル
    assert r.read(now, True).candidates() == ["work1", "work2"]


@pytest.mark.parametrize(
    "oauth, relogin",
    [
        (ENDED_LOGIN["claudeAiOauth"], True),  # 報告の形（トークンが空・loginEnded が time_limit）
        ({"accessToken": "", "refreshToken": "fake-refresh", "refreshTokenExpiresAt": 1000}, True),  # 値は残るが期限切れ
        ({"accessToken": "fake-access", "refreshToken": ""}, True),  # リフレッシュトークンが空
        ({"accessToken": "", "refreshToken": "fake-refresh"}, False),  # 更新できる（一覧も再登録を記録しない）
    ],
)
def test_5215_5_the_launch_choice_judges_relogin_with_the_same_refresh_dead_as_the_list(tmp_path, oauth, relogin):
    # 起動の選択の「再登録が要る」は、一覧と同じ判定（account_dir.refresh_dead）で決まる（値と判定は 1 か所）
    store = register(tmp_path, "work1")
    (store / "work1" / reg.CRED_FILE).write_text(json.dumps({"claudeAiOauth": oauth}))
    now = 2_000.0  # 差し替えた時計。期限切れの形の refreshTokenExpiresAt（1 秒）より後
    assert account_choice.registered(store, now, make_settings(tmp_path).environ)["work1"].needs_relogin is relogin
    assert account_dir.refresh_dead(oauth, now) is relogin


def test_5215_5_the_relogin_judgment_follows_the_clock_without_touching_the_file(tmp_path):
    # 認証ファイルの中身は覚えてよいが、リフレッシュトークンの期限の判定は選ぶたびに今の時刻で行う（ファイルのスタンプで覚えない）
    store = register(tmp_path, "work1", "work2")
    expires = 5_000.0
    oauth = {"accessToken": "fake-access", "refreshToken": "fake-refresh", "refreshTokenExpiresAt": int(expires * 1000)}
    (store / "work1" / reg.CRED_FILE).write_text(json.dumps({"claudeAiOauth": oauth}))
    s = make_settings(tmp_path)
    r = launch_inputs.Reader(store, s.state_dir, s.environ, tmp_path, [wrapper.CLAUDE])
    before = r.read(expires - 1, True)
    assert before.candidates() == ["work1", "work2"] and list(before.fetch) == ["work1", "work2"]
    assert launch_target.RELOGIN_LINE.format(name="work1") not in launch_target.start_notes(store, s.environ, expires - 1)
    after = r.read(expires, True)  # ファイルは同じまま、時計だけを期限へ進める
    assert after.candidates() == ["work2"] and after.excluded("work1") == "unusable" and list(after.fetch) == ["work2"]
    assert launch_target.start_notes(store, s.environ, expires).count(launch_target.RELOGIN_LINE.format(name="work1")) == 1


def test_5215_7_the_fetch_also_covers_held_and_unready_accounts(tmp_path):
    # 取得の対象は起動の候補と分ける（PR 5235 の r1-7）。外した間の名前と、起動の前の確かめに外れた名前も 1 回ずつ取る
    store = register(tmp_path, "work1", "work2", "work3")
    (store / "work3" / reg.CONFIG_FILE).write_text("[1]")  # 設定ファイルが壊れていて起動の前の確かめに外れる
    now = time.time()
    fake = FakeFresh(work1=ok("work1", 10.0), work2=ok("work2", 5.0), work3=ok("work3", 5.0))
    ended, spawn, w, _ = _run(
        tmp_path, [FakeChild([], 0)], fake, prepare=lambda state: accounts.hold(state, "work2", "g1", now + 3600, now)
    )
    assert fake.calls == [{"work1": "g1", "work2": "g1", "work3": "g1"}] and _envs(spawn) == ["work1"]
    assert _choice(w)["order"] == ["work1"]


# ---------------------------------------------------------------- 最初の起動のバージョンの確かめ（PR 5235 の r2-1・r2-4）


def test_5215_the_shared_since_is_taken_before_the_version_check(tmp_path, monkeypatch):
    # 確かめを待つ間に別のプロセスが保存した取得を使い回せるよう、基準の時刻は確かめの前の時刻にする
    register(tmp_path, "work1")
    t, seen, at_fetch = [FETCHED], [], []

    def require(*a, **k):
        seen.append(t[0])
        t[0] += 30.0  # 確かめを待つ間に時間が進む
        return False

    monkeypatch.setattr(cli_floor, "require", require)
    fake = FakeFresh(work1=ok("work1", 10.0))

    def fresh(store, generations, since, deadline):
        at_fetch.append((since, len(seen)))
        return fake(store, generations, since, deadline)

    _run(tmp_path, [FakeChild([], 0)], fresh, wall=wrapper.WallClock(now=lambda: t[0]))
    ((since, checks),) = at_fetch
    assert since == seen[checks - 1]


def test_5215_the_first_start_checks_the_version_with_the_launch_id_it_starts_with(tmp_path, monkeypatch):
    register(tmp_path)
    envs: list = []
    monkeypatch.setattr(cli_floor, "require", lambda name, exe, env, cwd: envs.append(env) or False)
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], FakeFresh())
    launches = {e.get(signals.LAUNCH_ENV) for e in envs if e is not None} - {None}
    assert launches == {spawn.calls[0][1][signals.LAUNCH_ENV]}


# ---------------------------------------------------------------- 受け入れ条件 6: どれも取れない


def test_5215_6_nothing_fetched_without_explicit_starts_the_default_login_with_one_line(tmp_path):
    register(tmp_path, "work1", "work2")
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], FakeFresh(work1=failed("429"), work2=failed("token")))
    assert _envs(spawn) == [None] and spawn.gated == []
    assert shown.count(wrapper_launch.FRESH_NONE_LINE.format(target=account_decide.DEFAULT_LOGIN)) == 1
    assert ended.cause == ""


def test_5215_6_nothing_fetched_tries_the_environment_name_before_the_pin(tmp_path):
    register(tmp_path, "work1", "work2", "work3")
    fake = FakeFresh()
    ended, spawn, w, shown = _run(
        tmp_path, [FakeChild([], 0)], fake, {"NDF_CLAUDE_ACCOUNT": "work1"}, prepare=lambda state: accounts.use(state, "work2")
    )
    assert _envs(spawn) == ["work1"] and _choice(w)["order"] == ["work1", "work2"]
    assert shown.count(wrapper_launch.FRESH_NONE_LINE.format(target="work1")) == 1


def _broken_pin(state: Path) -> None:
    accounts.pin_path(state).parent.mkdir(parents=True, exist_ok=True)
    accounts.pin_path(state).write_text("{", encoding="utf-8")


def test_6177_a_broken_pin_with_a_usable_environment_name_starts_only_that_name(tmp_path):
    """現状固定（#6177 の _initial）: 指定が壊れていても環境変数の名前が使えれば止めず、その名前だけを明示にする。"""
    register(tmp_path, "work1", "work2")
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], FakeFresh(), {"NDF_CLAUDE_ACCOUNT": "work1"}, prepare=_broken_pin)
    assert _envs(spawn) == ["work1"] and ended.cause == ""
    row = _choice(w)
    assert (row["order"], row["unknown"], row["fallback"]) == (["work1"], ["work1", "work2"], None)
    assert shown.count(wrapper_launch.FRESH_NONE_LINE.format(target="work1")) == 1


def test_6177_a_broken_pin_without_an_environment_name_stops(tmp_path):
    """現状固定（#6177 の _initial）: 指定が壊れていて環境変数の名前も無ければ、指定の読めなさで止める。"""
    register(tmp_path, "work1", "work2")
    with pytest.raises(accounts.AccountError, match="アカウントの指定を読めない"):
        _run(tmp_path, [FakeChild([], 0)], FakeFresh(), prepare=_broken_pin)


def test_5215_6_10_nothing_fetched_with_metered_env_tries_the_pinned_oauth_first(tmp_path):
    register(tmp_path, "work1", "work2")
    environ = {"NDF_SUPERVISE_CLAUDE_FALLBACK": BEDROCK_DECL, "NDF_CLAUDE_ACCOUNT": reg.METERED}
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], FakeFresh(), environ, prepare=lambda state: accounts.use(state, "work2"))
    assert _envs(spawn) == ["work2"]
    row = _choice(w)
    assert row["order"] == ["work2"] and row["fallback"] == reg.METERED


def test_5215_6_10_when_the_pinned_oauth_cannot_start_the_metered_connection_starts(tmp_path, monkeypatch):
    store = register(tmp_path, "work1", "work2")
    _break_after_initial(monkeypatch, store, "work2")
    environ = {"NDF_SUPERVISE_CLAUDE_FALLBACK": BEDROCK_DECL, "NDF_CLAUDE_ACCOUNT": reg.METERED}
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], FakeFresh(), environ, prepare=lambda state: accounts.use(state, "work2"))
    assert _envs(spawn) == [reg.METERED]


def test_5215_6_10_when_metered_cannot_start_either_the_default_login_starts(tmp_path, monkeypatch):
    store = register(tmp_path, "work1", "work2")
    _break_after_initial(monkeypatch, store, "work2")
    environ = {"NDF_CLAUDE_ACCOUNT": reg.METERED}  # 従量の接続の設定が無い
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], FakeFresh(), environ, prepare=lambda state: accounts.use(state, "work2"))
    assert _envs(spawn) == [None]


def _break_after_initial(monkeypatch, store, name):
    """最初の起動先を決めた後に `name` の認証ファイルを消す（用意で落ちる）。"""
    real = wrapper.Wrapper._initial

    def initial(self, now):
        choice = real(self, now)
        (store / name / reg.CRED_FILE).unlink()
        return choice

    monkeypatch.setattr(wrapper.Wrapper, "_initial", initial)


# ---------------------------------------------------------------- 受け入れ条件 10: 明示した従量の接続は替え先だけ


def test_5215_10_a_usable_registered_account_is_started_before_the_explicit_metered(tmp_path):
    register(tmp_path, "work1", "work2")
    environ = {"NDF_SUPERVISE_CLAUDE_FALLBACK": BEDROCK_DECL, "NDF_CLAUDE_ACCOUNT": reg.METERED}
    fake = FakeFresh(work1=ok("work1", 10.0), work2=ok("work2", 100.0, limited=True))
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], fake, environ)
    assert fake.calls == [{"work1": "g1", "work2": "g1"}] and _envs(spawn) == ["work1"]
    row = _choice(w)
    assert row["order"] == ["work1"] and row["fallback"] == reg.METERED


def test_5215_10_every_registered_account_limited_starts_the_metered(tmp_path):
    register(tmp_path, "work1")
    environ = {"NDF_SUPERVISE_CLAUDE_FALLBACK": BEDROCK_DECL, "NDF_CLAUDE_ACCOUNT": reg.METERED}
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], FakeFresh(work1=ok("work1", 100.0, limited=True)), environ)
    assert _envs(spawn) == [reg.METERED] and _choice(w)["order"] == []


def test_5215_10_no_registered_account_starts_the_metered(tmp_path):
    register(tmp_path)
    environ = {"NDF_SUPERVISE_CLAUDE_FALLBACK": BEDROCK_DECL, "NDF_CLAUDE_ACCOUNT": reg.METERED}
    fake = FakeFresh()
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], fake, environ)
    assert fake.calls == [] and _envs(spawn) == [reg.METERED]


# ---------------------------------------------------------------- 既定のログインが引き継ぐ変数（決定 4・C3）

LOGGED_IN = {"claudeAiOauth": {"accessToken": "fake-access-default", "refreshToken": "fake-refresh-default"}}


def _default_login(tmp_path, body=LOGGED_IN) -> None:
    """既定のログインの認証ファイルを、共有の設定ディレクトリに置く。"""
    (tmp_path / "claude" / reg.CRED_FILE).write_text(json.dumps(body))


PARENT = {"ANTHROPIC_API_KEY": "sk-fake-parent", "CLAUDE_CODE_USE_BEDROCK": "1", "ANTHROPIC_PROFILE": "fake-profile"}
BASE_URL = {"ANTHROPIC_BASE_URL": "https://fake.example.invalid"}


def test_5215_6_the_default_login_names_the_inherited_variables_without_values(tmp_path):
    register(tmp_path)
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], FakeFresh(), {**PARENT, **BASE_URL})
    names = sorted([*PARENT, *BASE_URL])
    assert shown.count(wrapper_launch.INHERIT_LINE.format(names="・".join(names))) == 1
    assert not any(v in shown for v in [*PARENT.values(), *BASE_URL.values()])
    assert spawn.calls[0][0][-1] == "最初の 1 行"  # 使用率を取れなかった起動ではないので渡す


def test_5215_6_without_the_variables_the_default_login_says_no_inherit_line(tmp_path):
    register(tmp_path)
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], FakeFresh())
    assert wrapper_launch.INHERIT_LINE.split("{")[0] not in shown


def test_5215_6_an_added_table_row_is_named_without_changing_the_code(tmp_path, monkeypatch):
    register(tmp_path)
    real = facts.ids
    added = lambda *a, **k: (*real(*a, **k), *(("FAKE_NEW_AUTH",) if k.get("child") == "account-drop" else ()))  # noqa: E731
    monkeypatch.setattr(facts, "ids", added)
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], FakeFresh(), {"FAKE_NEW_AUTH": "x"})
    assert shown.count(wrapper_launch.INHERIT_LINE.format(names="FAKE_NEW_AUTH")) == 1


@pytest.mark.parametrize("parent", [{"ANTHROPIC_API_KEY": "sk-fake"}, {}], ids=["inherited", "nothing-inherited"])
@pytest.mark.parametrize("result", [failed("429"), ok("work1", 100.0, limited=True)], ids=["nothing-fetched", "all-limited"])
def test_5215_6_a_default_login_after_registered_accounts_does_not_send_the_prompt(tmp_path, parent, result):
    # 取得の結果（どれも取れない・どれも上限）と引き継ぐ変数の有無によらず、送り先を確かめていない既定のログインへは送らない（C3）
    register(tmp_path, "work1")
    _default_login(tmp_path)
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], FakeFresh(work1=result), parent)
    argv = spawn.calls[0][0]
    assert _envs(spawn) == [None] and argv[-1] != "最初の 1 行"
    assert shown.count(wrapper_launch.PROMPT_HELD) == 1
    # 送らなかったプロンプトは中継の入力として残さない（利用者が打ち直す最初の入力を利用者の入力として数える）
    assert not markers.marker_path(w.s.state_dir, argv[2]).exists()
    assert w.section.input_at is None


@pytest.mark.parametrize("names, discarded", [(("work1",), 1), ((), 0)], ids=["registered", "no-registered"])
def test_5215_6_a_default_login_after_registered_accounts_discards_the_typeahead(tmp_path, monkeypatch, names, discarded):
    register(tmp_path, *names)
    calls: list[int] = []
    monkeypatch.setattr(wrapper.Wrapper, "_discard_typed", lambda self: calls.append(1) or True)
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], FakeFresh(work1=failed("429")), prompt="")
    assert _envs(spawn) == [None] and len(calls) == discarded


def test_5215_discard_typed_flushes_the_unread_input_of_the_terminal(tmp_path, monkeypatch):
    # 端末の入力の破棄は `tcflush` の `TCIFLUSH` を利用者の端末へ打つ（本物の端末と時間を使わない）
    flushed: list = []
    monkeypatch.setattr(wrapper_launch.termios, "tcflush", lambda fd, how: flushed.append((fd, how)))
    w = wrapper.Wrapper(make_settings(tmp_path), spawn=Spawner([]), clock=clock_ticks(), out=io.BytesIO(), stdin_fd=7)
    assert w._discard_typed() is True and flushed == [(7, termios.TCIFLUSH)]


def test_5215_a_typeahead_that_cannot_be_flushed_stops_before_the_notice_and_the_launch(tmp_path, monkeypatch):
    # 先行入力を捨てられなければ、送らなかったとは案内せず、既定のログインの子も起動しない（子が端末から読んで送るのを防ぐ。C3）
    register(tmp_path, "work1")

    def refuse(fd, how):
        raise termios.error("fake: the terminal refuses")

    monkeypatch.setattr(wrapper_launch.termios, "tcflush", refuse)
    s = make_settings(tmp_path, fresh=FakeFresh(work1=failed("429")))
    spawn, out = Spawner([FakeChild([], 0)]), io.BytesIO()
    read_fd, write_fd = os.pipe()  # 端末の代わり（`tcflush` は差し替えてあり、端末の属性は触らない）
    try:
        w = wrapper.Wrapper(s, spawn=spawn, clock=clock_ticks(), out=out, stdin_fd=read_fd)
        ended = w.run("最初の 1 行")
    finally:
        os.close(read_fd)
        os.close(write_fd)
    shown = out.getvalue().decode("utf-8", errors="replace")
    assert spawn.calls == [] and wrapper_launch.PROMPT_HELD not in shown
    assert ended.cause == "precondition" and wrapper_launch.TYPEAHEAD_KEPT in ended.reason
    assert [r["reason"] for r in rows_of(w, "typeahead")] == ["kept"]


def test_5215_the_prompt_is_held_even_when_the_fetch_targets_vanish(tmp_path):
    # 送らない判定は取得を始める前の候補で決める。取得の間に最後の登録が消えて取得の結果が空でも、既定のログインへ送らない
    store = register(tmp_path, "work1")

    def fresh(*a):  # 取得の間に、別の端末が最後の登録を消す
        shutil.rmtree(store / "work1")
        return {}

    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], fresh, {})
    assert _envs(spawn) == [None] and spawn.calls[0][0][-1] != "最初の 1 行"
    assert shown.count(wrapper_launch.PROMPT_HELD) == 1


def test_5215_an_explicit_only_account_with_an_ended_login_holds_the_prompt(tmp_path):
    # 唯一の登録済みアカウントを明示し、そのログインが期限で終わって候補から外れても、既定のログインへ送らない
    store = register(tmp_path, "work1")
    _end_login(store, "work1")
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], FakeFresh(), {"NDF_CLAUDE_ACCOUNT": "work1"})
    assert _envs(spawn) == [None] and spawn.calls[0][0][-1] != "最初の 1 行"
    assert shown.count(wrapper_launch.PROMPT_HELD) == 1


def test_5215_5_a_pending_token_keeps_an_old_expired_login_in_the_fetch(tmp_path):
    # 保留ファイルがあれば、古い認証ファイルの期限切れで外さない（取得と起動の前の確かめが書き戻してから判定する）
    store = register(tmp_path, "work1")
    _end_login(store, "work1")
    (store / "work1" / reg.PENDING_FILE).write_text("{}")
    s = make_settings(tmp_path)
    r = launch_inputs.Reader(store, s.state_dir, s.environ, tmp_path, [wrapper.CLAUDE])
    assert r.read(time.time(), True).fetch == {"work1": "g1"}


def test_5215_5_the_relogin_judgment_does_not_follow_a_link_to_another_credentials_file(tmp_path):
    # 起動の候補の判定も、起動の前の確かめと同じく実体を固定して読み、別のアカウントの認証ファイルを指すリンクを読まない
    store = register(tmp_path, "work1", "work2")
    _end_login(store, "work2")
    (store / "work1" / reg.CRED_FILE).unlink()
    (store / "work1" / reg.CRED_FILE).symlink_to(store / "work2" / reg.CRED_FILE)
    accs = account_choice.loaded(store)
    ends = account_choice.refresh_ends(store, accs, make_settings(tmp_path).environ)
    assert ends["work1"] is None and ends["work2"] == float("-inf")


def test_5215_a_hangup_during_the_fetch_interrupts_it_and_restores_the_handler(tmp_path):
    # `ndf relay stop`・`restart` の tmux の終了（SIGHUP）を中断として受け、取得の中断の処理（保存を待つ）へ通す。
    # 信号は送らず、取得の間に登録されたハンドラーを直接呼ぶ
    register(tmp_path, "work1")
    before = signal.getsignal(signal.SIGHUP)

    def fresh(*a):
        signal.getsignal(signal.SIGHUP)(signal.SIGHUP, None)
        return {}

    with pytest.raises(KeyboardInterrupt):
        _run(tmp_path, [FakeChild([], 0)], fresh)
    assert signal.getsignal(signal.SIGHUP) is before


def test_5215_6_an_empty_prompt_still_names_the_inherited_variables(tmp_path):
    register(tmp_path)
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], FakeFresh(), PARENT, prompt="")
    assert shown.count(wrapper_launch.INHERIT_LINE.format(names="・".join(sorted(PARENT)))) == 1
    assert wrapper_launch.PROMPT_HELD not in shown


def test_5215_too_old_claude_is_refused_before_fetching_usage(tmp_path, monkeypatch):
    register(tmp_path, "work1")

    def refuse(*a, **k):
        raise cli_floor.TooOld("claude", "/fake/claude", "0.0.1", "9.9.9")

    monkeypatch.setattr(cli_floor, "require", refuse)
    fake = FakeFresh(work1=ok("work1", 10.0))
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], fake)
    assert ended.cause == "precondition" and fake.calls == [] and spawn.calls == []


def test_5215_a_stop_during_the_version_check_is_handled_before_fetching_usage(tmp_path, monkeypatch):
    register(tmp_path, "work1")
    # 確かめを待つ間に `ndf relay stop --all` が停止ファイルを置いた形（保存先は子の環境のラッパーのディレクトリ）
    put = lambda name, argv0, env, cwd: stop_signal.location_stop(Path(env[identity.env_name("relay-dir")]))  # noqa: E731
    monkeypatch.setattr(cli_floor, "require", put)
    fake = FakeFresh(work1=ok("work1", 10.0))
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], fake)
    assert ended.reason == wrapper_launch.STOP_REASON and fake.calls == [] and spawn.calls == []


# ---------------------------------------------------------------- Choice・Inputs.excluded


def test_5215_choice_without_rows_is_the_old_shape():
    got = launch_target.Choice(("work1",))
    assert (got.rows, got.hold) == (None, False)


def test_5215_excluded_reads_the_given_rows_instead_of_the_record():
    usage = launch_inputs.UsageCache((), 0.0, [Usage("work1", None, None, None, None, True)], frozenset(), {})
    inputs = launch_inputs.Inputs(
        usage=usage, launch={n: launch_inputs.LaunchCache({}, None) for n in ("work1", "work2")}, names=("work1", "work2")
    )
    assert inputs.excluded("work1") == "limited"  # 渡さなければ今どおり記録で判定する
    assert inputs.excluded("work1", rows=[]) is None  # 行に無い名前は外さない
    assert inputs.excluded("work2", rows=[Usage("work2", 100.0, 100.0, None, None, True)]) == "limited"
    assert inputs.excluded("gone", rows=[]) == "unusable"  # 登録と起動の可否は今のまま


# ---------------------------------------------------------------- relay.cli._run: 取得が返るまで割り込みの信号を残す


def test_5215_run_keeps_isig_until_the_fetch_returns(tmp_path, monkeypatch):
    master, slave = os.openpty()
    seen: list[bool] = []
    quit_chars: list[bytes] = []

    def lflag() -> bool:
        return bool(termios.tcgetattr(slave)[3] & termios.ISIG)

    class Probe:
        raw_done = None

        def __init__(self, settings, out=None, stdin_fd=None):
            pass

        def run(self, prompt):
            seen.append(lflag())
            cc = termios.tcgetattr(slave)[6]
            quit_chars.extend([cc[termios.VQUIT], cc[termios.VSUSP]])
            self.raw_done()
            seen.append(lflag())
            return wrapper.Ended("", "")

    stdin = os.fdopen(slave, "r", closefd=False)
    try:
        monkeypatch.setattr(sys, "stdin", stdin)
        monkeypatch.setattr(sys, "stdout", type("T", (io.StringIO,), {"isatty": lambda self: True, "buffer": io.BytesIO()})())
        monkeypatch.setattr(cli.wrapper, "Wrapper", Probe)
        monkeypatch.setattr(cli, "wrapper_settings", lambda *a: None)
        monkeypatch.setattr(cli.signals, "require_keys", lambda: None)
        before = termios.tcgetattr(slave)
        assert cli._run(cli._parse(["run"])) == 0
        assert seen == [True, False]  # 取得の間は Ctrl+C が効き、返った後は生の入力
        assert quit_chars == [bytes([0]), bytes([0])]  # 取得の間も Ctrl+\・Ctrl+Z は信号にしない（Ctrl+C だけが中断）
        assert termios.tcgetattr(slave) == before  # 終わりに元の属性へ戻す
    finally:
        stdin.close()
        os.close(slave)
        os.close(master)


# ---------------------------------------------------------------- #5250: 打ち直しの送り先（決定 3・6）

RESUMED = "0b5c1e2a-3d4f-4a5b-8c6d-7e8f90a1b2c3"


@pytest.mark.parametrize("resume", [True, False], ids=["resume", "new"])
def test_5250_a_held_resume_stops_instead_of_opening_on_the_default_login(tmp_path, resume):
    # 決定 3: 保留が立つ起動で同じ会話を開くなら、登録済みのアカウントで起動できないとき既定のログインへ落とさず止まる
    register(tmp_path, "work1")
    changes = {"first_session": RESUMED, "first_resume": True} if resume else {}
    s = make_settings(tmp_path, fresh=FakeFresh(work1=failed("429")), **changes)
    spawn = Spawner([FakeChild([], 0)])
    w = wrapper.Wrapper(s, spawn=spawn, clock=clock_ticks(), out=io.BytesIO())
    try:
        ended = w.run("最初の 1 行")
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    if resume:
        assert spawn.calls == [] and ended.cause == "account_unavailable"
        assert ended.reason == wrapper_launch.RESUME_HELD.format(why=w.last_skip)
    else:
        assert _envs(spawn) == [None] and spawn.calls[0][0][-1] != "最初の 1 行"


def test_5250_without_registered_accounts_a_resume_opens_on_the_default_login(tmp_path):
    register(tmp_path)
    s = make_settings(tmp_path, fresh=FakeFresh(), first_session=RESUMED, first_resume=True)
    spawn = Spawner([FakeChild([], 0)])
    w = wrapper.Wrapper(s, spawn=spawn, clock=clock_ticks(), out=io.BytesIO())
    try:
        ended = w.run("最初の 1 行")
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    assert _envs(spawn) == [None] and spawn.calls[0][0][1:3] == ["--resume", RESUMED] and ended.cause == ""


def _handover_run(tmp_path, monkeypatch, fresh, children, handover="work-a", broken=None, over=False, store=None):
    """`Settings.handover` を置いて同じ会話を開く（`cli._run` は最初の入力を渡さない）。`over` なら文脈の量を上限より上にする。"""
    if broken is not None:
        _break_after_initial(monkeypatch, store, broken)
    if over:
        monkeypatch.setattr(wrapper.observe, "context_tokens", lambda *a, **k: 10**9)
    s = make_settings(tmp_path, fresh=fresh, first_session=RESUMED, first_resume=True, handover=handover)
    spawn = Spawner(children)
    w = wrapper.Wrapper(s, spawn=spawn, clock=clock_ticks(), out=io.BytesIO())
    try:
        ended = w.run("")
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    return ended, spawn, w


def test_5250_a_handover_value_asks_once_on_the_same_account(tmp_path, monkeypatch):
    # 決定 6 (a): 値の名前と同じアカウントで開けたら、最初の起動に固定の文を付け、引継ぎの起動し直しを足さない
    register(tmp_path, "work-a")
    children = [no_work(FakeChild([b"x"] + [b""] * 6, 0))]
    ended, spawn, w = _handover_run(tmp_path, monkeypatch, FakeFresh(**{"work-a": ok("work-a", 10.0)}), children, over=True)
    ((argv, env),) = spawn.calls
    assert env["NDF_CLAUDE_ACCOUNT"] == "work-a" and argv[1:3] == ["--resume", RESUMED]
    assert argv[-1] == switch_decide.HANDOVER_PROMPT and w.section.handover_asked is True


def test_5250_without_the_handover_value_the_context_asks_by_relaunching(tmp_path, monkeypatch):
    register(tmp_path, "work-a")
    children = [no_work(FakeChild([b"x"] + [b""] * 6, None)), FakeChild([], 0)]
    ended, spawn, w = _handover_run(tmp_path, monkeypatch, FakeFresh(**{"work-a": ok("work-a", 10.0)}), children, handover=None, over=True)
    assert [argv[-1] == switch_decide.HANDOVER_PROMPT for argv, _ in spawn.calls] == [False, True]


@pytest.mark.parametrize("other", ["work-b", None], ids=["another-account", "default-login"])
def test_5250_a_handover_value_sends_nothing_to_another_destination(tmp_path, monkeypatch, other):
    # 決定 6 (b)(c): 登録済みの別のアカウントか既定のログインで開いたら、固定の文を送らず、引継ぎを頼んだとしない
    if other is None:
        store, fresh = register(tmp_path), FakeFresh()
    else:
        store = register(tmp_path, "work-a", "work-b")
        fresh = FakeFresh(**{"work-a": ok("work-a", 10.0), "work-b": ok("work-b", 20.0)})
    broken = "work-a" if other else None
    ended, spawn, w = _handover_run(tmp_path, monkeypatch, fresh, [FakeChild([], 0)], broken=broken, store=store)
    ((argv, env),) = spawn.calls
    assert env.get("NDF_CLAUDE_ACCOUNT") == other and switch_decide.HANDOVER_PROMPT not in argv
    assert w.section.handover_asked is False and w.section.target.dropped is True
    assert not markers.marker_path(w.s.state_dir, RESUMED).exists()


# ---------------------------------------------------------------- #7468: 登録済みのアカウントがすべて上限の最初の起動

LIMITED = ok("work1", 100.0, limited=True)


def _put_windows(store, name: str, **windows: float) -> None:
    """`name` の取得の記録に、上限に達した窓とそのリセットの時刻を書く。"""
    path = accounts.fetch_path(store, name, "g1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"windows": {k: {"percent": 98.0, "resets_at": at} for k, at in windows.items()}}))


@pytest.mark.parametrize("default", [None, ENDED_LOGIN], ids=["no-login", "ended-login"])
def test_7468_all_accounts_limited_without_other_auth_stops_and_tells_the_earliest_reset(tmp_path, default):
    store, now = register(tmp_path, "work1", "work2"), time.time()
    if default is not None:
        _default_login(tmp_path, default)
    # work1 は 5 時間の窓が先に戻っても 7 日の窓が残る。使えるようになるのは work2 が先
    _put_windows(store, "work1", five_hour=now + 3600, seven_day=now + 3 * 86400)
    _put_windows(store, "work2", seven_day=now + 86400)
    fake = FakeFresh(work1=LIMITED, work2=ok("work2", 98.0, limited=True))
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], fake)
    assert spawn.calls == [] and ended.cause == "account_unavailable"
    assert "上限" in ended.reason and f"{wrapper_launch.reset_text(now + 86400)}（work2）" in ended.reason
    assert _choice(w)["account"] is None and "上限" in _choice(w)["reason"]


def test_7468_an_unknown_reset_is_told_as_unknown(tmp_path):
    register(tmp_path, "work1")
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], FakeFresh(work1=LIMITED))
    assert spawn.calls == [] and wrapper_launch.RESET_UNKNOWN in ended.reason


def test_7468_the_same_start_works_after_the_reset_without_a_login(tmp_path):
    register(tmp_path, "work1")
    stopped, before, _, _ = _run(tmp_path, [FakeChild([], 0)], FakeFresh(work1=LIMITED))
    ended, spawn, _, _ = _run(tmp_path, [FakeChild([], 0)], FakeFresh(work1=ok("work1", 0.0)))
    assert before.calls == [] and stopped.cause == "account_unavailable"
    assert _envs(spawn) == ["work1"] and spawn.calls[0][0][-1] == "最初の 1 行" and ended.cause == ""


@pytest.mark.parametrize(
    "environ, body, settings",
    [
        ({}, LOGGED_IN, {}),
        ({}, {"claudeAiOauth": {"accessToken": "fake-access-only"}}, {}),
        ({"CLAUDE_CODE_OAUTH_TOKEN": "fake-token"}, {}, {}),
        ({}, {}, {"apiKeyHelper": "fake-helper"}),
        ({"NDF_SUPERVISE_CLAUDE_FALLBACK": BEDROCK_DECL}, {}, {}),
    ],
    ids=["login", "access-token-only", "inherited-token", "api-key-helper", "metered-setting"],
)
def test_7468_with_default_auth_or_metered_the_limited_start_still_uses_the_default_login(tmp_path, environ, body, settings):
    register(tmp_path, "work1")
    _default_login(tmp_path, body)
    (tmp_path / "claude" / "settings.json").write_text(json.dumps(settings))
    ended, spawn, _, _ = _run(tmp_path, [FakeChild([], 0)], FakeFresh(work1=LIMITED), environ)
    assert _envs(spawn) == [None] and ended.cause == ""


def test_7468_a_console_login_counts_as_default_auth(tmp_path):
    register(tmp_path, "work1")
    (tmp_path / "claude" / ".claude.json").write_text(json.dumps({"projects": {}, "mcpServers": {}, "primaryApiKey": "sk-fake"}))
    ended, spawn, _, _ = _run(tmp_path, [FakeChild([], 0)], FakeFresh(work1=LIMITED))
    assert _envs(spawn) == [None] and ended.cause == ""


def test_7468_without_registered_accounts_the_default_login_starts_even_without_auth(tmp_path):
    register(tmp_path)
    ended, spawn, _, _ = _run(tmp_path, [FakeChild([], 0)], FakeFresh())
    assert _envs(spawn) == [None] and ended.cause == ""


def test_7468_a_resume_on_the_default_login_without_auth_stops_when_all_accounts_are_limited(tmp_path, monkeypatch):
    # 会話を最後に動かしたのが既定のログインでも、認証が無ければ開かずに上限を伝える
    register(tmp_path, "work1")
    monkeypatch.setattr(wrapper.Wrapper, "_opener", lambda *a: (None, "会話"))
    s = make_settings(tmp_path, fresh=FakeFresh(work1=LIMITED), first_session=RESUMED, first_resume=True)
    spawn = Spawner([])
    ended = wrapper.Wrapper(s, spawn=spawn, clock=clock_ticks(), out=io.BytesIO()).run("")
    assert spawn.calls == [] and "上限" in ended.reason
