"""リレーハブ: 席が無い続きの起動の断り（`no-seat`）と、その後の打ち直し（#4575 の決定 6）。

tmux は偽物に差し替え、ラッパーの代わりに錠を持つ。時計は進めるだけの偽物で、眠らない。
"""

from __future__ import annotations

import json
import os
import time

import pytest

from ndf.contracts import named_cap
from ndf.domains.relay import hub, registry

from ._hub_fakes import hub_ctx, no_seat, registration, replace, retry, spawned


@pytest.fixture
def ctx(tmp_path, hold_lock):
    yield from hub_ctx(tmp_path, hold_lock)


def test_4575_a_continuing_start_on_an_empty_seat_is_refused_with_no_seat(ctx):
    """席が空の登録への続きの起動は、`no-seat` の項目を添えて断る（行が無い場合は test_relay_hub.py の別の席のテストが確かめる。決定 6）。"""
    spawned(ctx, "t1")
    got = hub.submit(ctx, replace("t1", seated=True))
    assert (got.cause, got.items) == ("refused", [no_seat(ctx, "t1")])
    assert len(ctx.tmux.started) == 1


@pytest.mark.parametrize("other", [{"role": "lane", "plan": "other"}, {"role": "other", "plan": "p6"}])
def test_4575_an_empty_seat_of_another_work_is_refused_without_no_seat(ctx, other):
    """席が空でも、登録の役か計画が要求と違う行は別の作業の行なので、`no-seat` の項目なしで断る（打ち直しで置き換えさせない。決定 6）。"""
    assert hub.submit(ctx, {"kind": "spawn", "name": "t1", "role": "lane", "plan": "p6"}).ok
    got = hub.submit(ctx, replace("t1", seated=True, **other))
    assert (got.cause, got.items) == ("refused", []) and "ndf relay ls" in got.summary
    assert ctx.tmux.has("t1") and len(ctx.tmux.started) == 1
    got = hub.submit(ctx, replace("t1", seated=True, role="lane", plan="p6"))
    assert got.items == [no_seat(ctx, "t1")]


def test_4575_a_retry_after_no_seat_replaces_only_while_the_name_is_still_without_a_seat(ctx):
    """席なしからの打ち直し（`unseated`）は、今の登録が今も席なしのときだけ上限の判定へ進み置き換える（決定 6）。"""
    assert hub.submit(ctx, {"kind": "spawn", "name": "t1", "role": "lane", "plan": "p6"}).ok
    named_cap.write(ctx.state_dir, 3)
    assert hub.submit(ctx, retry(ctx, "t1", role="lane", plan="p6")).ok
    assert len(ctx.tmux.started) == 2 and registry.read_registry(hub.hub_dir(ctx.state_dir))["t1"]["seat"] == "lane:x:r1"


@pytest.mark.parametrize("other", [{"seat": "lane:y:r9"}, {"role": "other"}, {"plan": "other"}])
def test_4575_a_retry_after_no_seat_keeps_another_work_registered_meanwhile(ctx, other):
    """`no-seat` の応答の後に別の作業が同じ名前で登録していれば、打ち直しは上限に空きがあっても置き換えずに項目なしで断る（決定 6）。"""
    mine = {"role": "lane", "plan": "p6"}
    named_cap.write(ctx.state_dir, 3)
    seen = hub.registration_id(None)  # 応答の時は登録が無かった
    if "seat" in other:
        assert hub.submit(ctx, replace("t1", seat=other["seat"], **mine)).ok
    else:
        assert hub.submit(ctx, {"kind": "spawn", "name": "t1", **{**mine, **other}}).ok
    started = len(ctx.tmux.started)
    got = hub.submit(ctx, {**retry(ctx, "t1", **mine), "seen": seen})
    assert (got.cause, got.items) == ("refused", []) and "ndf relay ls" in got.summary
    assert ctx.tmux.has("t1") and len(ctx.tmux.started) == started


@pytest.mark.parametrize("before", [None, {"role": None, "plan": None}])
def test_4575_a_retry_keeps_a_session_registered_after_the_no_seat_answer(ctx, before):
    """応答の後に、役割も計画も付けずに同じ名前で手で起動した登録は、今も席なしに当たっても登録の識別子が変わるので置き換えない（決定 6）。

    応答の時に登録が無かった場合と、同じ中身の手動の登録を起動し直した場合（起動ごとに識別子が変わる）の両方を確かめる。"""
    named_cap.write(ctx.state_dir, 3)
    if before is not None:
        assert hub.submit(ctx, {"kind": "spawn", "name": "t1", **before}).ok
    answered = hub.submit(ctx, replace("t1", seated=True, role="lane", plan="p6"))
    seen = answered.items[0]["registration"]
    if before is not None:
        assert hub.submit(ctx, {"kind": "stop", "name": "t1"}).ok
    assert hub.submit(ctx, {"kind": "spawn", "name": "t1", "role": None, "plan": None}).ok
    started = len(ctx.tmux.started)
    got = hub.submit(ctx, {**retry(ctx, "t1", role="lane", plan="p6"), "seen": seen})
    assert (got.cause, got.items) == ("refused", []) and ctx.tmux.has("t1") and len(ctx.tmux.started) == started


def test_4575_a_retry_is_a_kind_that_an_unaware_hub_refuses_and_is_written_again(ctx, monkeypatch):
    """打ち直しは `replace` と別の種別で頼む。種別を知らないハブが「知らないリクエスト」で断れば、対応版のハブが処理するまで書き直す。"""
    assert hub.submit(ctx, {"kind": "spawn", "name": "t1", "role": "lane", "plan": "p6"}).ok
    named_cap.write(ctx.state_dir, 3)
    real, kinds = hub.drain, []

    def older_then_real(c, **kw):
        if not kinds:
            for path in (hub.hub_dir(c.state_dir) / hub.REQUESTS_DIR).glob("*.json"):
                kinds.append(json.loads(path.read_text())["kind"])
                body = {"ok": False, "summary": f"知らないリクエスト: {kinds[-1]}", "cause": "invalid", "items": []}
                hub.signals.replace_json(hub.hub_dir(c.state_dir) / "results" / path.name, body)
                path.unlink()
            return True
        return real(c, **kw)

    monkeypatch.setattr(hub, "drain", older_then_real)
    assert hub.submit(ctx, retry(ctx, "t1", role="lane", plan="p6")).ok
    assert kinds == [hub.REPLACE_UNSEATED] and hub.REPLACE_UNSEATED != hub.REPLACE


def test_4575_a_retry_refused_by_the_registry_does_not_wait_for_other_wrappers(ctx, hold_lock):
    """登録簿だけで断りが決まる打ち直しは、別のラッパーのバージョンの記録を待たずに断る（時計は偽物）。"""
    assert hub.submit(ctx, {"kind": "spawn", "name": "t1", "role": "other", "plan": "p6"}).ok
    fd = hold_lock(registry.wrapper_dir(ctx.state_dir, "t2") / registry.LOCK_FILE)  # バージョンをまだ書いていないラッパー

    def sleep(seconds):
        # 眠りを差し替えると偽の時計が進まず、記録を待つループが期限に達しない。待ちに入った時点で失敗にする
        raise AssertionError(f"記録を待った（{seconds} 秒）")

    ctx.sleep = sleep
    try:
        got = hub.submit(ctx, retry(ctx, "t1", role="lane", plan="p6"))
    finally:
        os.close(fd)
    assert (got.cause, got.items) == ("refused", [])


def test_4575_a_retry_with_the_id_from_before_a_restart_keeps_the_restarted_session(ctx):
    """席なしの応答の後に同じ名前を `ndf relay restart` で再起動すると登録の識別子が変わり、応答の識別子での打ち直しは再起動した会話を止めない（決定 6）。"""
    named_cap.write(ctx.state_dir, 3)
    assert hub.submit(ctx, {"kind": "spawn", "name": "t1"}).ok
    answered = hub.submit(ctx, replace("t1", seated=True, role="lane", plan="p6"))
    seen = answered.items[0]["registration"]
    assert hub.submit(ctx, {"kind": "restart", "name": "t1"}).ok
    assert registration(ctx, "t1") != seen
    started = len(ctx.tmux.started)
    got = hub.submit(ctx, {**retry(ctx, "t1", role="lane", plan="p6"), "seen": seen})
    assert (got.cause, got.items) == ("refused", []) and ctx.tmux.has("t1") and len(ctx.tmux.started) == started


def test_4575_a_continuing_start_is_a_kind_that_an_unaware_hub_refuses_and_is_written_again(ctx, monkeypatch):
    """最初の続きの起動も `replace` と別の種別で頼む。種別を知らないハブが「知らないリクエスト」で断れば書き直し、対応版のハブが `no-seat` と識別子を返す。"""
    spawned(ctx, "t1")
    real, kinds = hub.drain, []

    def older_then_real(c, **kw):
        if not kinds:
            for path in (hub.hub_dir(c.state_dir) / hub.REQUESTS_DIR).glob("*.json"):
                kinds.append(json.loads(path.read_text())["kind"])
                body = {"ok": False, "summary": f"知らないリクエスト: {kinds[-1]}", "cause": "invalid", "items": []}
                hub.signals.replace_json(hub.hub_dir(c.state_dir) / "results" / path.name, body)
                path.unlink()
            return True
        return real(c, **kw)

    monkeypatch.setattr(hub, "drain", older_then_real)
    got = hub.submit(ctx, replace("t1", seated=True))
    assert kinds == [hub.REPLACE_SEATED] and (got.cause, got.items) == ("refused", [no_seat(ctx, "t1")])


OLD_INBOX = "requests-v2"  # 11.0.54 までのハブと頼む側が読み書きする受付箱


@pytest.mark.parametrize("asked", [{"kind": "restart", "name": "t1"}, replace("t1", seated=True), {"kind": "spawn", "name": "t2"}])
def test_4575_requests_of_this_version_are_not_written_where_an_old_hub_reads(ctx, monkeypatch, asked):
    """新版の頼む側は 11.0.54 までのハブが読む受付箱へ書かない。再起動も続きの起動も旧版に処理させない（決定 6）。"""
    spawned(ctx, "t1")
    real, seen = hub.drain, []

    def watching(c, **kw):
        seen.extend((hub.hub_dir(c.state_dir) / OLD_INBOX).glob("*.json"))
        return real(c, **kw)

    monkeypatch.setattr(hub, "drain", watching)
    hub.submit(ctx, asked)
    assert hub.REQUESTS_DIR != OLD_INBOX and seen == []


def _old_request(ctx, body, at=None):
    """11.0.54 までの頼む側が書く要求を旧版の受付箱へ置き、そのパスを返す（要求 ID は受け付けた時刻 + 乱数）。"""
    stamp = time.time_ns() if at is None else at
    path = hub.hub_dir(ctx.state_dir) / OLD_INBOX / f"{stamp:020d}-0ld00000.json"
    hub.signals.replace_json(path, {**body, "plugin_root": str(ctx.plugin_root), "version": ctx.version})
    return path


def _result(ctx, path):
    return json.loads((hub.hub_dir(ctx.state_dir) / "results" / path.name).read_text(encoding="utf-8"))


def test_4575_an_old_style_seated_request_in_the_old_inbox_is_matched_against_the_seat(ctx):
    """11.0.54 までの頼む側が旧版の受付箱へ書く `replace` と `seated: true` の要求も、新版のハブが drain で処理し、席を照らし合わせる。
    上限に空きがあっても席の無い登録を置き換えない（決定 6）。"""
    spawned(ctx, "t1")
    named_cap.write(ctx.state_dir, 3)
    old = _old_request(ctx, {"kind": hub.REPLACE, "name": "t1", "seat": "lane:x:r1", "seated": True, "held": []})
    ctx.tmux.lookups = 0
    assert hub.drain(ctx)
    got = _result(ctx, old)
    # 旧版の頼む側は登録の識別子を読まないので、識別子を作らず tmux のセッションも照会しない
    assert not old.exists() and (got["cause"], got["items"]) == ("refused", [{"refusal": named_cap.NO_SEAT, "name": "t1"}])
    assert ctx.tmux.lookups == 0 and len(ctx.tmux.started) == 1


def test_4575_a_retry_keeps_a_session_restarted_by_an_old_hub_without_changing_the_registry(ctx):
    """席なしの応答の後に、11.0.54 までのハブが登録の行を変えずに同じ名前を再起動しても、tmux のセッションが作り直されて登録の識別子が
    変わるので、応答の識別子での打ち直しは再起動した会話を止めない（決定 6）。"""
    named_cap.write(ctx.state_dir, 3)
    assert hub.submit(ctx, {"kind": "spawn", "name": "t1"}).ok
    seen = hub.submit(ctx, replace("t1", seated=True, role="lane", plan="p6")).items[0]["registration"]
    before = registry.read_registry(hub.hub_dir(ctx.state_dir))["t1"]
    ctx.tmux.kill("t1")  # 旧版のハブの再起動: セッションを止めて作り直し、登録の行は書き戻すだけ
    ctx.tmux.start("t1", ctx.state_dir, [], {})
    assert registry.read_registry(hub.hub_dir(ctx.state_dir))["t1"] == before
    started = len(ctx.tmux.started)
    got = hub.submit(ctx, {**retry(ctx, "t1", role="lane", plan="p6"), "seen": seen})
    assert (got.cause, got.items) == ("refused", []) and ctx.tmux.has("t1") and len(ctx.tmux.started) == started


def test_4575_an_old_stop_accepted_first_runs_before_a_new_restart_of_the_same_name(ctx):
    """旧版の頼む側の停止が先に、新版の同じ名前の置き換えの起動が後に積まれたとき、新版のハブは受け付けた順に処理し、
    起動し直した会話を後から止めない（決定 6）。"""
    spawned(ctx, "t1")
    named_cap.write(ctx.state_dir, 3)
    old = _old_request(ctx, {"kind": "stop", "name": "t1"})
    assert hub.submit(ctx, replace("t1")).ok
    assert _result(ctx, old)["ok"] and ctx.tmux.has("t1") and len(ctx.tmux.started) == 2


def test_4575_an_abandoned_old_request_and_an_unread_result_are_removed_without_processing(ctx):
    """頼む側の待ちの期限を過ぎた旧版の要求は処理せずに消し、誰も読まないまま期限を過ぎた結果も消す（決定 6）。"""
    old = _old_request(ctx, {"kind": "spawn", "name": "t1"})
    unread = hub.hub_dir(ctx.state_dir) / "results" / "00000000000000000001-gone0000.json"
    hub.signals.replace_json(unread, {"ok": True, "summary": "", "cause": "", "items": []})
    ctx.clock = lambda: time.time() + ctx.hub_wait.seconds + 1
    assert hub.drain(ctx)
    assert not old.exists() and not unread.exists() and not (hub.hub_dir(ctx.state_dir) / "results" / old.name).exists()
    assert ctx.tmux.started == []


def test_4575_a_retry_does_not_replace_when_the_session_cannot_be_checked(ctx):
    """tmux の照会が失敗してセッションの有無を確かめられなければ、続きの起動は識別子を返さず、打ち直しも置き換えない。
    照会が続けて失敗しても、行を変えずに再起動された会話を再起動の前の識別子で止めない（決定 6）。"""
    named_cap.write(ctx.state_dir, 3)
    assert hub.submit(ctx, {"kind": "spawn", "name": "t1"}).ok
    ctx.tmux.unreadable = True
    answered = hub.submit(ctx, replace("t1", seated=True, role="lane", plan="p6"))
    assert answered.items == [{"refusal": named_cap.NO_SEAT, "name": "t1"}]
    entry = registry.read_registry(hub.hub_dir(ctx.state_dir))["t1"]
    started = len(ctx.tmux.started)
    got = hub.submit(ctx, {**retry(ctx, "t1", role="lane", plan="p6"), "seen": hub.registration_id(entry, None)})
    assert (got.cause, got.items) == ("refused", []) and ctx.tmux.has("t1") and len(ctx.tmux.started) == started


def _new_request(ctx, rid, body):
    path = hub.hub_dir(ctx.state_dir) / hub.REQUESTS_DIR / f"{rid}.json"
    hub.signals.replace_json(path, body)
    return path


def test_4575_requests_accepted_after_the_listing_began_wait_for_the_next_drain(ctx):
    """要求 ID の時刻が列挙を始めた時刻より後の要求は、どちらの受付箱でも次の drain へ回す。2 つの受付箱の列挙の間に書かれた
    新版の置き換えと旧版の停止を、受け付けた順と逆に処理しない（決定 6）。"""
    now = 1_800_000_000.0
    ctx.clock = lambda: now
    early = _new_request(ctx, f"{int(now * 1e9) - 1:020d}-early000", {"kind": "stop", "name": "t1"})
    late_new = _new_request(ctx, f"{int(now * 1e9) + 10**9:020d}-late0000", {"kind": "spawn", "name": "t1"})
    late_old = _old_request(ctx, {"kind": "stop", "name": "t1"}, at=int(now * 1e9) + 2 * 10**9)
    assert hub.drain(ctx)
    assert not early.exists() and late_new.exists() and late_old.exists() and ctx.tmux.started == []
    ctx.clock = lambda: now + 3
    assert hub.drain(ctx)
    assert not late_new.exists() and not late_old.exists() and _result(ctx, late_old)["ok"] and not ctx.tmux.has("t1")


def test_4575_a_requester_stops_draining_after_its_own_request(ctx):
    """頼む側の drain は自分の要求を処理した時点で止め、後ろの要求はそれぞれの頼む側に任せる。自分の要求が既に処理されていれば何も処理しない。"""
    first = _new_request(ctx, "00000000000000000001-a0000000", {"kind": "stop", "name": "t1"})
    own = _new_request(ctx, "00000000000000000002-own00000", {"kind": "stop", "name": "t1"})
    after = _new_request(ctx, "00000000000000000003-c0000000", {"kind": "stop", "name": "t1"})
    assert hub.drain(ctx, own=own)
    results = hub.hub_dir(ctx.state_dir) / "results"
    assert sorted(p.name for p in results.glob("*.json")) == [first.name, own.name] and after.exists()
    assert hub.drain(ctx, own=own) and after.exists()
