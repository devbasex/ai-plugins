"""リレーハブ: 席が無い続きの起動の断り（`no-seat`）と、その後の打ち直し（#4575 の決定 6）。

tmux は偽物に差し替え、ラッパーの代わりに錠を持つ。時計は進めるだけの偽物で、眠らない。
"""

from __future__ import annotations

import json
import os

import pytest

from ndf.contracts import named_cap
from ndf.domains.relay import hub, registry

from ._hub_fakes import hub_ctx, no_seat, replace, retry, spawned


@pytest.fixture
def ctx(tmp_path, hold_lock):
    yield from hub_ctx(tmp_path, hold_lock)


def test_4575_a_continuing_start_on_an_empty_seat_is_refused_with_no_seat(ctx):
    """席が空の登録への続きの起動は、`no-seat` の項目を添えて断る（行が無い場合は test_relay_hub.py の別の席のテストが確かめる。決定 6）。"""
    spawned(ctx, "t1")
    got = hub.submit(ctx, replace("t1", seated=True))
    entry = registry.read_registry(hub.hub_dir(ctx.state_dir))["t1"]
    assert (got.cause, got.items) == ("refused", [no_seat("t1", entry)])
    assert len(ctx.tmux.started) == 1


@pytest.mark.parametrize("other", [{"role": "lane", "plan": "other"}, {"role": "other", "plan": "p6"}])
def test_4575_an_empty_seat_of_another_work_is_refused_without_no_seat(ctx, other):
    """席が空でも、登録の役か計画が要求と違う行は別の作業の行なので、`no-seat` の項目なしで断る（打ち直しで置き換えさせない。決定 6）。"""
    assert hub.submit(ctx, {"kind": "spawn", "name": "t1", "role": "lane", "plan": "p6"}).ok
    got = hub.submit(ctx, replace("t1", seated=True, **other))
    assert (got.cause, got.items) == ("refused", []) and "ndf relay ls" in got.summary
    assert ctx.tmux.has("t1") and len(ctx.tmux.started) == 1
    got = hub.submit(ctx, replace("t1", seated=True, role="lane", plan="p6"))
    assert got.items == [no_seat("t1", registry.read_registry(hub.hub_dir(ctx.state_dir))["t1"])]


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

    def older_then_real(c):
        if not kinds:
            for path in (hub.hub_dir(c.state_dir) / hub.REQUESTS_DIR).glob("*.json"):
                kinds.append(json.loads(path.read_text())["kind"])
                body = {"ok": False, "summary": f"知らないリクエスト: {kinds[-1]}", "cause": "invalid", "items": []}
                hub.signals.replace_json(hub.hub_dir(c.state_dir) / "results" / path.name, body)
                path.unlink()
            return True
        return real(c)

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
    entry = registry.read_registry(hub.hub_dir(ctx.state_dir))["t1"]
    assert hub.registration_id(entry) != seen
    started = len(ctx.tmux.started)
    got = hub.submit(ctx, {**retry(ctx, "t1", role="lane", plan="p6"), "seen": seen})
    assert (got.cause, got.items) == ("refused", []) and ctx.tmux.has("t1") and len(ctx.tmux.started) == started


def test_4575_a_continuing_start_is_a_kind_that_an_unaware_hub_refuses_and_is_written_again(ctx, monkeypatch):
    """最初の続きの起動も `replace` と別の種別で頼む。種別を知らないハブが「知らないリクエスト」で断れば書き直し、対応版のハブが `no-seat` と識別子を返す。"""
    spawned(ctx, "t1")
    real, kinds = hub.drain, []

    def older_then_real(c):
        if not kinds:
            for path in (hub.hub_dir(c.state_dir) / hub.REQUESTS_DIR).glob("*.json"):
                kinds.append(json.loads(path.read_text())["kind"])
                body = {"ok": False, "summary": f"知らないリクエスト: {kinds[-1]}", "cause": "invalid", "items": []}
                hub.signals.replace_json(hub.hub_dir(c.state_dir) / "results" / path.name, body)
                path.unlink()
            return True
        return real(c)

    monkeypatch.setattr(hub, "drain", older_then_real)
    got = hub.submit(ctx, replace("t1", seated=True))
    entry = registry.read_registry(hub.hub_dir(ctx.state_dir))["t1"]
    assert kinds == [hub.REPLACE_SEATED] and (got.cause, got.items) == ("refused", [no_seat("t1", entry)])


OLD_INBOX = "requests-v2"  # 11.0.54 までのハブと頼む側が読み書きする受付箱


@pytest.mark.parametrize("asked", [{"kind": "restart", "name": "t1"}, replace("t1", seated=True), {"kind": "spawn", "name": "t2"}])
def test_4575_requests_of_this_version_are_not_written_where_an_old_hub_reads(ctx, monkeypatch, asked):
    """新版の頼む側は 11.0.54 までのハブが読む受付箱へ書かない。再起動も続きの起動も旧版に処理させない（決定 6）。"""
    spawned(ctx, "t1")
    real, seen = hub.drain, []

    def watching(c):
        seen.extend((hub.hub_dir(c.state_dir) / OLD_INBOX).glob("*.json"))
        return real(c)

    monkeypatch.setattr(hub, "drain", watching)
    hub.submit(ctx, asked)
    assert hub.REQUESTS_DIR != OLD_INBOX and seen == []


def test_4575_this_hub_leaves_requests_of_an_old_requester_to_its_own_drain(ctx):
    """11.0.54 までの頼む側の要求（`replace` に `seated: true`）は、新版のハブが処理せず、その頼む側の drain に任せる（決定 6）。"""
    spawned(ctx, "t1")
    old = hub.hub_dir(ctx.state_dir) / OLD_INBOX / "00000000000000000001-old.json"
    hub.signals.replace_json(old, {"kind": hub.REPLACE, "name": "t1", "seat": "lane:x:r1", "seated": True, "held": []})
    assert hub.drain(ctx)
    assert old.is_file() and not (hub.hub_dir(ctx.state_dir) / "results" / old.name).exists()
    assert len(ctx.tmux.started) == 1


def test_4575_an_old_style_seated_request_is_matched_against_the_seat(ctx):
    """`replace` に `seated: true` を添えた旧形式の要求も、席を照合する続きの起動として扱い、上限に空きがあっても席の無い登録を置き換えない（決定 6）。"""
    spawned(ctx, "t1")
    named_cap.write(ctx.state_dir, 3)
    got = hub.handle(ctx, {"kind": hub.REPLACE, "name": "t1", "seat": "lane:x:r1", "seated": True})
    entry = registry.read_registry(hub.hub_dir(ctx.state_dir))["t1"]
    assert (got.cause, got.items) == ("refused", [no_seat("t1", entry)]) and len(ctx.tmux.started) == 1
