"""打った時点の使用率の取得（#5215 の Task 1。受け入れ条件 7・8・9、決定 1・2・3・6・7・8・10）。

`fetch_fresh`・`fetch_fresh_all`・期限を持つ `FetchGate`・取得の記録の `failed_at`・`fetch_usage` の `LOCK_BUSY` と `since` を、
偽の API（httpcore と同じく trace を呼ぶ偽の転送）・差し替えた単調時計・一時ディレクトリの登録簿で確かめる。
本物の時間は待たない。トークンの値はすべて偽の値。
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpcore
import httpx
import pytest

from ndf.adapters import claude_usage, http
from ndf.contracts import limits
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay import account_files, account_fresh, accounts

NOW = 1_795_000_000.0
LATER = NOW + 3600
WEEK = NOW + 5 * 86400
DEADLINE = 1000.0  # 単調時計の締切（開始は 985.0）
START = DEADLINE - 15
ACCESS = "fake-access-u5215-fresh"
REFRESH = "fake-refresh-u5215-fresh"
NEW_ACCESS = "fake-new-access-u5215-fresh"
NEW_REFRESH = "fake-new-refresh-u5215-fresh"
TOKEN_BODY = {"access_token": NEW_ACCESS, "expires_in": 3600, "refresh_token": NEW_REFRESH}


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def _usage_body(five: float = 40) -> dict:
    return {"five_hour": {"utilization": five, "resets_at": _iso(LATER)}, "seven_day": {"utilization": 20, "resets_at": _iso(WEEK)}}


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".test.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def _oauth(access: str = ACCESS, expires: float = LATER, refresh_expires: float | None = None) -> dict:
    o = {"accessToken": access, "refreshToken": REFRESH, "expiresAt": int(expires * 1000), "scopes": ["user:profile"]}
    if refresh_expires is not None:
        o["refreshTokenExpiresAt"] = int(refresh_expires * 1000)
    return o


class _Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class _Api(httpx.BaseTransport):
    """偽の API。httpcore と同じく trace に要求のヘッダーの書き込みを知らせてから応答する（`method` は bytes）。"""

    def __init__(self, usage=None, token=None, on_get=None, on_post=None) -> None:
        self.usage = list(usage or [(200, _usage_body())])
        self.token = list(token or [(200, TOKEN_BODY)])
        self.on_get, self.on_post = on_get, on_post
        self.gets: list[str] = []
        self.posts: list[dict] = []

    @staticmethod
    def _next(q: list):
        return q.pop(0) if len(q) > 1 else q[0]

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        trace = request.extensions.get("trace")
        if trace is not None:
            trace("http11.send_request_headers.started", {"request": httpcore.Request(request.method.encode(), str(request.url))})
            trace("http11.send_request_headers.complete", {"return_value": None})
        if request.method == "GET" and str(request.url) == claude_usage.USAGE_URL:
            self.gets.append(request.headers.get("authorization", ""))
            if self.on_get:
                self.on_get()
            status, body = self._next(self.usage)
        elif request.method == "POST" and str(request.url) == claude_usage.TOKEN_URL:
            self.posts.append(json.loads(request.read()))
            if self.on_post:
                self.on_post()
            status, body = self._next(self.token)
        else:
            return httpx.Response(404)
        return httpx.Response(status, json=body)


@pytest.fixture
def world(tmp_path, monkeypatch) -> dict:
    """共有の設定ディレクトリの下の登録簿に、動いていない OAuth のアカウントを置く手を返す。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    shared = tmp_path / "shared"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(shared))
    monkeypatch.delenv("NDF_SHARED_CONFIG_DIR", raising=False)
    monkeypatch.delenv("NDF_ACCOUNTS_DIR", raising=False)
    _write_json(shared / ".claude.json", {"projects": {}})
    _write_json(shared / reg.CRED_FILE, {"claudeAiOauth": _oauth("fake-shared-access", LATER)})
    return {"store": shared / "ndf" / "accounts", "shared": shared}


def _add(w: dict, name: str, oauth: dict | None = None, generation: str = "g1") -> Path:
    acc = w["store"] / name
    _write_json(acc / reg.ACCOUNT_FILE, {"name": name, "email": f"{name}@example.com", "needs_relogin": False, "generation": generation})
    _write_json(acc / reg.CONFIG_FILE, {"oauthAccount": {"emailAddress": f"{name}@example.com"}})
    _write_json(acc / reg.CRED_FILE, {"claudeAiOauth": oauth or _oauth()})
    return acc


def _auth(w: dict, name: str) -> dict:
    return json.loads((w["store"] / name / reg.CRED_FILE).read_text(encoding="utf-8"))["claudeAiOauth"]


def _pair() -> str:
    """保留の `base`（POST に使った組のハッシュ）。"""
    return account_files.pair_hash(ACCESS, REFRESH)


def _record(w: dict, name: str) -> dict:
    return json.loads(accounts.fetch_path(w["store"], name, "g1").read_text(encoding="utf-8"))


def _put_record(w: dict, name: str, **row) -> None:
    _write_json(accounts.fetch_path(w["store"], name, "g1"), {"at": None, "fetched_at": None, "error": None, "windows": {}, **row})


def _sync(mono: _Clock, take=None) -> account_fresh.FreshRunner:
    """取得をその場で走らせる差し替え。結果は溜まった分だけ受ける（本物の時間を待たない）。"""
    return account_fresh.FreshRunner(
        start=lambda job: job(), take=take or (lambda q, left: account_fresh._next_result(q, 0)), monotonic=mono
    )


def _all(w: dict, names, api: _Api, clock: _Clock, mono: _Clock, runner=None) -> dict:
    gens = {n: "g1" for n in names}
    return account_fresh.fetch_fresh_all(w["store"], gens, NOW, DEADLINE, accounts.FetchOptions(api, clock), runner or _sync(mono))


def _one(w: dict, name: str, api: _Api, clock: _Clock, mono: _Clock) -> account_fresh.Fresh:
    """1 件の取得の結果（締切の後に終わった結果を `timeout` にする前の理由を確かめる）。"""
    gate = accounts.FetchGate(get_until=DEADLINE, refresh_until=DEADLINE - 3, monotonic=mono)
    return account_fresh.fetch_fresh(accounts.FetchTarget(w["store"], name, "g1"), NOW, DEADLINE, gate, accounts.FetchOptions(api, clock))


# ---------------------------------------------------------------- 受け入れ条件 7: 間隔の下限で API を呼ばない経路が無い


def test_c7_right_after_the_last_fetch_every_account_is_fetched_once(world):
    for name in ("work1", "work2", "work3"):
        _add(world, name)
        _put_record(world, name, at=NOW - 10, fetched_at=NOW - 10, windows={"five_hour": {"percent": 5.0, "resets_at": LATER}})
    api, clock, mono = _Api(), _Clock(NOW + 1), _Clock(START)
    got = _all(world, ["work1", "work2", "work3"], api, clock, mono)
    assert len(api.gets) == 3  # 300 秒の間隔の中でも、アカウントの数だけ呼ぶ
    for name, fresh in got.items():
        assert fresh.error is None and fresh.fetched_at == NOW + 1 >= NOW
        assert fresh.row is not None and fresh.row.five == 40.0
        rec = _record(world, name)
        assert rec["at"] == NOW + 1 and rec["fetched_at"] == NOW + 1 and rec["failed_at"] is None


def test_c7_no_accounts_starts_no_thread():
    started = []
    runner = account_fresh.FreshRunner(start=started.append)
    assert account_fresh.fetch_fresh_all(Path("/nonexistent"), {}, NOW, DEADLINE, runner=runner) == {}
    assert started == []


def test_c7_all_four_fetches_start_before_any_finishes(world):
    names = ["work1", "work2", "work3", "work4"]
    for name in names:
        _add(world, name)
    jobs, ran = [], []

    def take(q, left):
        if not ran:  # 4 件の起動をすべて受け取ってから、初めて取得を走らせる
            ran.append(len(jobs))
            for job in jobs:
                job()
        return account_fresh._next_result(q, 0)

    mono = _Clock(START)
    got = _all(world, names, _Api(), _Clock(NOW), mono, account_fresh.FreshRunner(start=jobs.append, take=take, monotonic=mono))
    assert ran == [4] and all(f.error is None for f in got.values())


# ---------------------------------------------------------------- 決定 1・決定 8: since 以後の成功と失敗の共有


def test_d1_a_success_after_since_is_shared_without_a_get(world):
    _add(world, "work1")
    _put_record(world, "work1", at=NOW + 2, fetched_at=NOW + 2, windows={"five_hour": {"percent": 77.0, "resets_at": LATER}})
    api = _Api()
    got = _all(world, ["work1"], api, _Clock(NOW + 3), _Clock(START))["work1"]
    assert api.gets == [] and got.fetched_at == NOW + 2 and got.row.five == 77.0


def test_d8_a_failure_after_since_is_shared_and_an_older_one_is_not(world):
    _add(world, "work1")
    _put_record(world, "work1", at=NOW + 2, error="http-429", failed_at=NOW + 2)
    api = _Api()
    assert _all(world, ["work1"], api, _Clock(NOW + 3), _Clock(START))["work1"] == account_fresh.Fresh(None, "http-429")
    assert api.gets == []
    _put_record(world, "work1", at=NOW + 2, error="http-429", failed_at=NOW - 1)  # 打つ前の失敗は共有しない
    assert _all(world, ["work1"], api, _Clock(NOW + 3), _Clock(START))["work1"].error is None
    assert len(api.gets) == 1


def test_d8_mark_writes_failed_at_with_the_error_and_success_clears_it(tmp_path):
    path = accounts.fetch_path(tmp_path, "work1", "g1")
    assert accounts._mark(path, now=NOW, error="http-429")
    rec = json.loads(path.read_text())
    assert rec["error"] == "http-429" and rec["failed_at"] == NOW
    assert accounts._mark(path, now=NOW + 1, at=NOW + 1)  # `error` に触れない書き込みは失敗の時刻を残す
    assert json.loads(path.read_text())["failed_at"] == NOW
    accounts.write_fetch(path, claude_usage.Usage(five_hour=(1.0, LATER)), NOW + 2)
    rec = json.loads(path.read_text())
    assert rec["error"] is None and rec["failed_at"] is None and rec["at"] == NOW + 1


def test_d8_a_failed_get_writes_at_error_and_failed_at(world):
    _add(world, "work1")
    api = _Api(usage=[(429, {})])
    assert _all(world, ["work1"], api, _Clock(NOW), _Clock(START))["work1"] == account_fresh.Fresh(None, "http-429")
    rec = _record(world, "work1")
    assert rec["at"] == NOW and rec["error"] == "http-429" and rec["failed_at"] == NOW


def test_d8_a_credential_failure_writes_the_error_but_not_at(world):
    acc = _add(world, "work1")
    _write_json(acc / reg.ACCOUNT_FILE, {"name": "work1", "email": "w@example.com", "needs_relogin": True, "generation": "g1"})
    api = _Api()
    got = _all(world, ["work1"], api, _Clock(NOW), _Clock(START))["work1"]
    assert got.error == "token" and got.relogin is True and api.gets == []
    rec = _record(world, "work1")
    assert rec["at"] is None and rec["error"] == "token" and rec["failed_at"] == NOW


# ---------------------------------------------------------------- 決定 3・決定 6: 排他の待ちと締切


def test_d3_busy_when_another_process_holds_the_fetch_lock(world):
    _add(world, "work1")
    api, mono = _Api(), _Clock(DEADLINE)  # 締切までの残りが 0 なので待たない
    with accounts.fetch_lock(world["store"], "work1", 0) as got:
        assert got
        assert _one(world, "work1", api, _Clock(NOW), mono).error == account_fresh.FRESH_BUSY
    assert api.gets == []


def test_d6_after_the_deadline_no_get_is_sent_and_at_is_not_written(world):
    _add(world, "work1")
    api = _Api()
    got = _one(world, "work1", api, _Clock(NOW), _Clock(DEADLINE + 1))
    assert got.error == account_fresh.FRESH_STALE and api.gets == []
    # 全体では、締切の後に終わった結果なので timeout になる
    assert _all(world, ["work1"], api, _Clock(NOW), _Clock(DEADLINE + 1))["work1"].error == account_fresh.FRESH_TIMEOUT
    assert not accounts.fetch_path(world["store"], "work1", "g1").exists()


def test_d6_unreturned_names_time_out_and_one_exception_stays_with_its_name(world, monkeypatch):
    for name in ("work1", "work2", "work3"):
        _add(world, name)
    real = account_fresh.fetch_fresh

    def fake(target, *a, **k):
        if target.name == "work2":
            raise RuntimeError("想定外")
        return real(target, *a, **k)

    monkeypatch.setattr(account_fresh, "fetch_fresh", fake)
    mono, jobs = _Clock(START), []

    def start(job):  # 名前の順の 3 件目（work3）は締切までに返らない
        jobs.append(job)
        if len(jobs) != 3:
            job()

    runner = account_fresh.FreshRunner(start=start, take=lambda q, left: account_fresh._next_result(q, 0), monotonic=mono)
    got = _all(world, ["work1", "work2", "work3"], _Api(), _Clock(NOW), mono, runner)
    assert got["work1"].error is None and got["work2"].error == "error" and got["work3"].error == account_fresh.FRESH_TIMEOUT


def test_d6_the_wait_for_the_fetch_lock_shrinks_to_the_deadline(world, monkeypatch):
    _add(world, "work1")
    waits = []
    real = accounts.fetch_lock

    @contextmanager
    def lock(store, name, wait):
        waits.append(wait)
        with real(store, name, wait) as got:
            yield got

    monkeypatch.setattr(accounts, "fetch_lock", lock)
    _all(world, ["work1"], _Api(), _Clock(NOW), _Clock(DEADLINE - 2))
    _all(world, ["work1"], _Api(), _Clock(NOW + 1), _Clock(START))
    assert waits == [2.0, 5]


def test_d6_registry_lock_waits_are_bounded_by_the_gate(world, monkeypatch):
    _add(world, "work1", _oauth(expires=NOW - 10))  # 期限切れなので更新の前の確かめも通る
    waits = []
    real = reg.locked

    @contextmanager
    def locked(store, name, wait=None):
        waits.append(wait)
        with real(store, name, wait) as x:
            yield x

    monkeypatch.setattr(reg, "locked", locked)
    _all(world, ["work1"], _Api(), _Clock(NOW), _Clock(START + 1))
    # 取得の初め（get_until まで 14 秒）・更新の前（refresh_until まで 11 秒）・保存と結果の書き込み（今どおり上限まで）
    assert waits[:2] == [14.0, 11.0] and None in waits[2:]


def test_d6_every_refresh_counts_the_post_limit_from_the_send(world, monkeypatch):
    # 期限のある取得もラッパーの見回り（期限の無いゲート）も、送り始めてから応答までを接続と別の上限で縛る
    seen = []
    real = http.request_json

    def spy(method, url, headers, timeout, *rest):
        if method == "POST":
            seen.append(rest[0].send_timeout)  # 更新の POST はいつも指定を渡す
        return real(method, url, headers, timeout, *rest)

    monkeypatch.setattr(http, "request_json", spy)
    _add(world, "work1", _oauth(expires=NOW - 10))
    _add(world, "work2", _oauth(expires=NOW - 10))
    _all(world, ["work1"], _Api(), _Clock(NOW), _Clock(START))
    target = accounts.FetchTarget(world["store"], "work2", "g1")
    accounts.fetch_usage(target, NOW, True, accounts.FetchGate(), accounts.FetchOptions(_Api(), _Clock(NOW)))
    refresh_s = limits.seconds("relay.oauth-refresh")
    assert seen == [refresh_s, refresh_s]


# ---------------------------------------------------------------- FetchGate の期限


def test_gate_without_deadlines_behaves_as_before():
    gate = accounts.FetchGate()
    assert not gate.bounded and gate.lock_wait(False) is None and gate.lock_wait(True) is None
    assert gate.start_get() and gate.begin_refresh() and gate.begin_write()
    gate.end_get(), gate.end_refresh(), gate.end_write()
    gate.close()
    assert not gate.start_get() and not gate.begin_refresh()


def test_gate_deadlines_are_judged_with_the_clock_at_the_call():
    mono = _Clock(START)
    gate = accounts.FetchGate(get_until=DEADLINE, refresh_until=DEADLINE - 3, monotonic=mono)
    assert gate.bounded and gate.lock_wait(False) == 15 and gate.lock_wait(True) == 12
    mono.t = DEADLINE - 3.001
    assert gate.begin_refresh() and gate.begin_write()
    mono.t = DEADLINE - 3
    assert not gate.begin_refresh() and not gate.begin_write() and gate.lock_wait(True) == 0
    mono.t = DEADLINE - 0.001
    assert gate.start_get() and gate.start_get() and gate.may_get()  # 401 の後の 2 回目も同じ判定
    mono.t = DEADLINE
    assert not gate.start_get() and not gate.may_get() and gate.lock_wait(False) == 0


def test_gate_halt_stops_new_work_and_wait_started_waits_only_for_writes():
    mono = _Clock(START)
    gate = accounts.FetchGate(get_until=DEADLINE, refresh_until=DEADLINE - 3, monotonic=mono)
    assert gate.start_get() and gate.begin_refresh()  # 送信中の GET と予約だけの更新
    gate.halt()
    assert not gate.start_get() and not gate.begin_refresh() and not gate.begin_write()
    gate.wait_started()  # 送信中の GET と予約は待たない
    unbounded = accounts.FetchGate()
    unbounded.halt()
    assert not unbounded.begin_write() and not unbounded.start_get() and not unbounded.bounded


def test_gate_wait_started_waits_for_a_started_write():
    """`wait_started` の待ちの条件は、通した書き込みが終わったことである（条件変数の待ちを差し替え、本物のスレッドで待たない）。"""
    gate = accounts.FetchGate(get_until=DEADLINE, refresh_until=DEADLINE - 3, monotonic=_Clock(START))
    assert gate.begin_write()
    checks = []

    def wait_for(predicate, timeout=None):  # 待ちに入った時点の条件を見て、書き込みを終わらせ、もう一度見る
        checks.append(predicate())
        gate.end_write()
        checks.append(predicate())
        return checks[-1]

    gate._cv.wait_for = wait_for
    gate.wait_started()
    assert checks == [False, True]


# ---------------------------------------------------------------- 受け入れ条件 9: 締切をまたぐトークンの更新


def _straddle(world, monkeypatch, held_writes, token, interrupt=False):
    """POST を 12 秒より前に始め、通信の期限の内に応答を受け、保存のために登録の排他を取り直す間に締切を過ぎる。

    順序はテストが進める（本物のスレッドと時間を使わない）。取得は一覧が結果を受け取りに来たときに走らせ、締切の後に終わった
    結果は採られない。`interrupt` なら、結果を受け取る前に中断を投げる。認証ファイルへの保存と `needs_relogin` の記録は、
    一覧が保存待ち（`wait_started`）に入ってから進める。`waited` には、保存待ちに入った時点の単調時計の値と、そのときの
    認証ファイルのアクセストークンと `needs_relogin` を記録する。
    """
    _add(world, "work1", _oauth(expires=NOW - 10))
    mono, jobs, posted = _Clock(START + 1), [], []
    real_locked = reg.locked

    @contextmanager
    def locked(store, name, *args, **kwargs):
        with real_locked(store, name, *args, **kwargs):
            if posted:  # 応答を受けた後に取り直した排他（応答の保存）の中で締切を越える
                mono.t = DEADLINE + 1
            yield

    monkeypatch.setattr(reg, "locked", locked)
    held_writes.hold(accounts.account_dir, "replace_auth", True)
    held_writes.hold(reg, "mark_relogin", None)
    waited = []
    held_writes.on_wait = lambda: waited.append(
        (mono.t, _auth(world, "work1")["accessToken"], reg.load(world["store"], "work1").needs_relogin)
    )

    def take(q, left):
        while jobs:
            jobs.pop(0)()
        if interrupt:
            raise KeyboardInterrupt
        return account_fresh._next_result(q, 0)

    runner = account_fresh.FreshRunner(start=jobs.append, take=take, monotonic=mono)
    # 応答は時計を進めずに返す（通信の期限の内）
    api = _Api(token=[token], on_post=lambda: posted.append(True))
    return api, runner, mono, waited


# 保存待ちに入った時点では、まだ保存も記録もしていない
NOT_YET = (DEADLINE + 1, ACCESS, False)


def test_c9_a_refresh_started_before_the_deadline_is_saved_before_returning(world, monkeypatch, held_writes):
    api, runner, mono, waited = _straddle(world, monkeypatch, held_writes, (200, TOKEN_BODY))
    got = _all(world, ["work1"], api, _Clock(NOW), mono, runner)["work1"]
    assert waited == [NOT_YET] and got.error == account_fresh.FRESH_TIMEOUT and got.relogin is False
    assert _auth(world, "work1")["accessToken"] == NEW_ACCESS and _auth(world, "work1")["refreshToken"] == NEW_REFRESH
    assert reg.load(world["store"], "work1").needs_relogin is False


def test_c9_a_refresh_rejected_after_the_deadline_marks_relogin(world, monkeypatch, held_writes):
    api, runner, mono, waited = _straddle(world, monkeypatch, held_writes, (400, {}))
    got = _all(world, ["work1"], api, _Clock(NOW), mono, runner)["work1"]
    assert waited == [NOT_YET] and got.error == account_fresh.FRESH_TIMEOUT and got.relogin is True
    assert reg.load(world["store"], "work1").needs_relogin is True


def test_c9_rejected_refresh_does_not_mark_relogin_when_the_account_came_into_use(world, monkeypatch, held_writes):
    api, runner, mono, _ = _straddle(world, monkeypatch, held_writes, (400, {}))
    monkeypatch.setattr(accounts.account_dir, "in_use", lambda store, name: mono.t > DEADLINE)  # POST の間に子が起動した
    got = _all(world, ["work1"], api, _Clock(NOW), mono, runner)["work1"]
    assert got.relogin is False and reg.load(world["store"], "work1").needs_relogin is False


def test_c9_interrupt_waits_for_the_started_refresh_then_reraises(world, monkeypatch, capsys, held_writes):
    api, runner, mono, waited = _straddle(world, monkeypatch, held_writes, (200, TOKEN_BODY), interrupt=True)
    with pytest.raises(KeyboardInterrupt):
        _all(world, ["work1"], api, _Clock(NOW), mono, runner)
    assert waited == [NOT_YET] and _auth(world, "work1")["accessToken"] == NEW_ACCESS
    assert capsys.readouterr().err == ""


def test_c9_a_second_interrupt_while_saving_is_told_once(monkeypatch, capsys):
    gate = accounts.FetchGate(get_until=DEADLINE, refresh_until=DEADLINE - 3, monotonic=_Clock(START))
    calls = []

    def wait_started():
        calls.append(True)
        if len(calls) < 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(gate, "wait_started", wait_started)
    account_fresh._interrupted(gate)
    assert len(calls) == 3 and capsys.readouterr().err.count("認証の保存を待っている") == 1
    assert not gate.begin_write()


def test_c9_an_interrupt_in_halt_or_the_notice_still_waits_for_the_save(monkeypatch):
    """停止と知らせの中で重ねて中断されても保存を待つ。停止は毎回知らせより先に行い、知らせは 1 回だけ試す。"""
    gate = accounts.FetchGate(get_until=DEADLINE, refresh_until=DEADLINE - 3, monotonic=_Clock(START))
    real_halt, steps = gate.halt, []

    def halt():
        steps.append("halt")
        real_halt()
        if steps.count("halt") == 1:
            raise KeyboardInterrupt  # 停止の中で重ねて中断

    def wait_started():
        steps.append("wait")

    def say(*a, **k):
        steps.append("say")
        raise KeyboardInterrupt  # 知らせの中でも重ねて中断

    monkeypatch.setattr(gate, "halt", halt)
    monkeypatch.setattr(gate, "wait_started", wait_started)
    monkeypatch.setattr("builtins.print", say)
    account_fresh._interrupted(gate)
    # 知らせの書き込みが止まっても新しい開始は止まっているよう、停止を知らせより先に行う（停止は何度呼んでも同じ）
    assert steps == ["halt", "halt", "say", "halt", "wait"]


def test_c9_a_thread_start_failure_halts_and_waits_for_started_writes_then_reraises(world, monkeypatch):
    for name in ("work1", "work2"):
        _add(world, name)
    waited, started = [], []
    monkeypatch.setattr(accounts.FetchGate, "wait_started", lambda gate: waited.append(gate.begin_write()))

    def start(job):
        if started:
            raise RuntimeError("can't start new thread")
        started.append(job)

    mono = _Clock(START)
    with pytest.raises(RuntimeError):
        _all(world, ["work1", "work2"], _Api(), _Clock(NOW), mono, account_fresh.FreshRunner(start=start, monotonic=mono))
    assert waited == [False]  # 停止してから保存を待った


def test_d6_a_result_finished_at_or_after_the_deadline_is_a_timeout(world):
    for name in ("work1", "work2"):
        _add(world, name)
    mono, jobs = _Clock(START), []
    api = _Api(on_get=lambda: setattr(mono, "t", START if len(api.gets) == 1 else DEADLINE))  # work2 の GET は締切ちょうどに返る

    def take(q, left):
        while jobs:  # 両方の結果を溜めてから受け取る（受け取る時刻は締切の後）
            jobs.pop(0)()
        return account_fresh._next_result(q, 0)

    runner = account_fresh.FreshRunner(start=jobs.append, take=take, monotonic=mono)
    got = _all(world, ["work1", "work2"], api, _Clock(NOW), mono, runner)
    assert len(api.gets) == 2 and got["work1"].error is None and got["work2"].error == account_fresh.FRESH_TIMEOUT


def test_d6_a_result_timed_before_the_deadline_but_queued_after_the_empty_take_is_read_at_close(world, monkeypatch):
    """通常の受け取りが空で終わった後に公開が済んだ結果も、締切の前に時刻を確定していれば `close` の読み切りで採る。

    受け手が締切まで待って空で返った後、`close` が排他を取る前に、排他の中で時刻を読んだ取得のスレッドが公開を終える順を、
    スレッドと本物の時間を使わずに作る（公開を `close` の排他の直前に走らせる）。締切ちょうどに時刻を確定した結果は採らない。
    """
    for name in ("work1", "work2"):
        _add(world, name)
    mono, jobs = _Clock(START), []
    api = _Api(on_get=lambda: setattr(mono, "t", DEADLINE - 0.001 if len(api.gets) == 1 else DEADLINE))

    class _LateOutbox(account_fresh._Outbox):
        def close(self):
            while jobs:  # 受け取りが空で終わった後、閉じる排他の前に公開が済む
                jobs.pop(0)()
            return super().close()

    monkeypatch.setattr(account_fresh, "_Outbox", _LateOutbox)
    taken = []

    def take(q, left):  # 締切まで待っても何も来なかった
        taken.append(left)
        return None

    runner = account_fresh.FreshRunner(start=jobs.append, take=take, monotonic=mono)
    got = _all(world, ["work1", "work2"], api, _Clock(NOW), mono, runner)
    assert taken == [DEADLINE - START] and len(api.gets) == 2
    assert got["work1"].error is None and got["work1"].fetched_at is not None
    assert got["work2"].error == account_fresh.FRESH_TIMEOUT


def test_c9_no_refresh_starts_after_refresh_until(world):
    _add(world, "work1", _oauth(expires=NOW - 10))
    api = _Api()
    got = _all(world, ["work1"], api, _Clock(NOW), _Clock(DEADLINE - 2))["work1"]  # 12 秒を過ぎ、15 秒の前
    assert got.error == account_fresh.FRESH_STALE and api.posts == [] and api.gets == []
    assert _auth(world, "work1")["accessToken"] == ACCESS
    assert not accounts.fetch_path(world["store"], "work1", "g1").exists()


def test_c9_a_reserved_refresh_whose_post_start_comes_after_refresh_until_sends_nothing(world, monkeypatch):
    _add(world, "work1", _oauth(expires=NOW - 10))
    mono = _Clock(START)
    real = accounts._refresh_lock

    @contextmanager
    def late(config_dir):  # 予約の後の準備の間に 12 秒を過ぎた
        mono.t = DEADLINE - 2
        with real(config_dir) as got:
            yield got

    monkeypatch.setattr(accounts, "_refresh_lock", late)
    api = _Api()
    got = _all(world, ["work1"], api, _Clock(NOW), mono)["work1"]
    assert got.error == account_fresh.FRESH_STALE and api.posts == [] and api.gets == []
    assert _auth(world, "work1")["accessToken"] == ACCESS


@pytest.mark.parametrize("late", [False, True])
def test_c9_an_expired_refresh_token_is_marked_only_before_refresh_until(world, monkeypatch, late):
    _add(world, "work1", _oauth(expires=NOW - 10, refresh_expires=NOW - 5))
    mono = _Clock(START)
    real = accounts._refresh_lock

    @contextmanager
    def lock(config_dir):
        if late:
            mono.t = DEADLINE - 2
        with real(config_dir) as got:
            yield got

    monkeypatch.setattr(accounts, "_refresh_lock", lock)
    api = _Api()
    got = _all(world, ["work1"], api, _Clock(NOW), mono)["work1"]
    assert api.posts == [] and api.gets == []
    assert reg.load(world["store"], "work1").needs_relogin is (not late)
    assert got.relogin is (not late) and got.error == (account_fresh.FRESH_STALE if late else "token")


# リフレッシュトークンの期限が切れて Claude Code がログインを終えた認証ファイル（#5215 の追加の報告の形のまま）
ENDED_LOGIN = {"accessToken": "", "refreshToken": "", "expiresAt": 0, "scopes": ["user:profile"], "loginEnded": "time_limit"}


@pytest.mark.parametrize(("late", "in_use"), [(False, False), (True, False), (False, True)])
def test_c3_an_ended_login_is_marked_for_relogin_only_before_refresh_until_and_when_not_in_use(world, monkeypatch, late, in_use):
    """トークンが空でリフレッシュトークンも無い認証は、待っても直らないので再ログインが要ると記録する。記録は認証の状態の
    書き込みなので、期限の切れたリフレッシュトークンと同じく 12 秒より前にだけ書き、そのアカウントの claude が動いていれば書かない。"""
    _add(world, "work1", dict(ENDED_LOGIN))
    monkeypatch.setattr(accounts.account_dir, "in_use", lambda store, name: in_use)
    api = _Api()
    got = _all(world, ["work1"], api, _Clock(NOW), _Clock(DEADLINE - 2 if late else START))["work1"]
    marked = not late and not in_use
    assert api.posts == [] and api.gets == []
    assert reg.load(world["store"], "work1").needs_relogin is marked and got.relogin is marked
    assert got.error == (account_fresh.FRESH_STALE if late else "token")


def test_c3_an_ended_login_is_marked_by_the_wrapper_too(world):
    """期限の無いゲート（ラッパーの見回り）でも同じ判定で記録する。"""
    _add(world, "work1", dict(ENDED_LOGIN))
    target = accounts.FetchTarget(world["store"], "work1", "g1")
    got = accounts.fetch_usage(target, NOW, True, accounts.FetchGate(), accounts.FetchOptions(_Api(), _Clock(NOW)))
    assert got is not None and got.error == "token" and reg.load(world["store"], "work1").needs_relogin is True


def test_c9_401_after_refresh_until_is_not_retried_or_recorded_as_401(world):
    _add(world, "work1")
    mono = _Clock(START)

    def on_get():
        mono.t = DEADLINE - 2

    api = _Api(usage=[(401, {})], on_get=on_get)
    got = _all(world, ["work1"], api, _Clock(NOW), mono)["work1"]
    assert got.error == account_fresh.FRESH_STALE and len(api.gets) == 1 and api.posts == []
    rec = _record(world, "work1")
    assert rec["at"] == NOW and rec["error"] is None


def test_c9_the_get_after_a_saved_refresh_is_not_sent_after_the_deadline(world):
    _add(world, "work1", _oauth(expires=NOW - 10))
    mono = _Clock(START)
    api = _Api(on_post=lambda: setattr(mono, "t", DEADLINE + 1))
    got = _one(world, "work1", api, _Clock(NOW), mono)
    assert got.error == account_fresh.FRESH_STALE and len(api.posts) == 1 and api.gets == []
    assert _auth(world, "work1")["accessToken"] == NEW_ACCESS


# ---------------------------------------------------------------- 決定 10: 保留の資格情報の書き戻し


def test_d10_pending_credentials_are_not_written_back_after_refresh_until(world):
    acc = _add(world, "work1")
    _write_json(acc / reg.PENDING_FILE, {"generation": "g1", "base": _pair(), "claudeAiOauth": _oauth(NEW_ACCESS)})
    api = _Api()
    got = _all(world, ["work1"], api, _Clock(NOW), _Clock(DEADLINE - 2))["work1"]
    assert got.error == account_fresh.FRESH_STALE and api.gets == []
    assert (acc / reg.PENDING_FILE).exists() and _auth(world, "work1")["accessToken"] == ACCESS
    assert not accounts.fetch_path(world["store"], "work1", "g1").exists()


def test_d10_pending_credentials_are_written_back_before_refresh_until(world):
    acc = _add(world, "work1")
    _write_json(acc / reg.PENDING_FILE, {"generation": "g1", "base": _pair(), "claudeAiOauth": _oauth(NEW_ACCESS)})
    api = _Api()
    got = _all(world, ["work1"], api, _Clock(NOW), _Clock(START))["work1"]
    assert got.error is None and api.gets == [f"Bearer {NEW_ACCESS}"]
    assert not (acc / reg.PENDING_FILE).exists() and _auth(world, "work1")["accessToken"] == NEW_ACCESS


# ---------------------------------------------------------------- 受け入れ条件 8: 上限の後の取り直し（fetch_usage）


def _usage(world, api, clock, force, since=None):
    target = accounts.FetchTarget(world["store"], "work1", "g1")
    return accounts.fetch_usage(target, clock(), force, accounts.FetchGate(), accounts.FetchOptions(api, clock), since)


def test_c8_forced_fetch_returns_lock_busy_when_the_lock_is_held(world):
    _add(world, "work1")
    api = _Api()
    with accounts.fetch_lock(world["store"], "work1", 0):
        assert _usage(world, api, _Clock(NOW), True) is accounts.LOCK_BUSY
        assert _usage(world, api, _Clock(NOW), False) is None
    assert api.gets == []


def test_c8_forced_fetch_reuses_a_success_after_since(world):
    _add(world, "work1")
    _put_record(world, "work1", at=NOW + 5, fetched_at=NOW + 5)
    api = _Api()
    assert _usage(world, api, _Clock(NOW + 6), True, since=NOW) is None and api.gets == []
    got = _usage(world, api, _Clock(NOW + 7), True, since=NOW + 6)  # 頼んだ時刻より前の成功は使わない
    assert got is not None and got.error is None and len(api.gets) == 1


def test_c8_the_wrapper_gate_still_writes_at_before_sending(world):
    _add(world, "work1")
    api = _Api(usage=[(500, {})])
    got = _usage(world, api, _Clock(NOW), True)
    assert got.error == "http-500"
    rec = _record(world, "work1")
    assert rec["at"] == NOW and rec["error"] == "http-500" and rec["failed_at"] == NOW


# ---------------------------------------------------------------- fresh_rows・fresh_deadline・Fresh の行


def test_fresh_rows_keeps_only_fetched_rows_and_names_the_unknown():
    row = accounts.usage_row("work1", {"windows": {"five_hour": {"percent": 10.0, "resets_at": LATER}}}, NOW)
    fresh = {
        "work1": account_fresh.Fresh(NOW, None, row),
        "work2": account_fresh.Fresh(NOW, None, None),
        "work3": account_fresh.Fresh(None, "busy"),
    }
    assert account_fresh.fresh_rows(fresh) == ([row], frozenset({"work3"}))
    assert account_fresh.fresh_rows({}) == ([], frozenset())


def test_fresh_deadline_is_http_plus_the_fresh_wait():
    assert account_fresh.fresh_deadline(100.0) == 115.0


def test_null_windows_with_spend_limit_reached_is_a_limited_row(world):
    _add(world, "work1")
    api = _Api(usage=[(200, {"five_hour": None, "seven_day": None, "extra_usage": {"spend_limit_reached": True}})])
    got = _all(world, ["work1"], api, _Clock(NOW), _Clock(START))["work1"]
    assert got.error is None and got.row is not None and got.row.limited is True and got.row.percent is None
    _add(world, "work2")
    api = _Api(usage=[(200, {"extra_usage": {"spend_limit_reached": True}})])  # 使用率のキーの無い応答は今どおり shape
    assert _all(world, ["work2"], api, _Clock(NOW), _Clock(START))["work2"].error == "shape"
