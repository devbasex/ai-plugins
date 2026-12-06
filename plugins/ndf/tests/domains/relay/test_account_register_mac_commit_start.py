"""macOS の確定（`register_mac`）の始まりの振る舞いを固定する（I-010 のリファクタリングの前）。

資格情報（`body`）が無いときの止まり方と、確定を始めたときに書く記録（`commit.json`）の中身を確かめる。
"""

from __future__ import annotations

import json

import pytest

from ndf.domains.relay import account_files
from ndf.domains.relay import account_login
from ndf.domains.relay import account_register
from ndf.domains.relay import account_registry as reg

from relay_mac_fakes import (  # noqa: F401 mac_fixture は fixture の mac として使う
    BODY,
    _Crash,
    _crash_before,
    _mac_item,
    _mac_start,
    _registered_for_relogin,
    mac_fixture,
)

WHO = reg.Identity("a@example.com", "o1", "Org")


def _commit(mac, name="work1"):
    return account_register.commit_path(mac.store, name)


def _call(mac, body, rec=None, final_written=False, now=1001.0, name="work1"):
    staging = account_login._pending_config(mac.store, name)
    commit = account_register.MacCommit(mac.env, body, None, rec, final_written=final_written)
    return account_register.register_mac(mac.store, name, staging, WHO, now, commit)


def _put_pending(mac, name="work1", body=BODY):
    mac.items[mac._key(str(reg.child_config_dir(mac.store, name, pending=True)), mac.env)] = json.dumps(body)


def _started_rec(mac, monkeypatch, name="work1"):
    """確定を始めて started の記録だけを残した状態にし、その記録を返す。"""
    real = _crash_before(monkeypatch, "item_written")
    with pytest.raises(_Crash):
        _call(mac, BODY, name=name)
    monkeypatch.setattr(account_register, "_write_commit", real)
    return json.loads(_commit(mac, name).read_text())


def test_new_commit_without_body_stops_before_touching_anything(mac):
    _mac_start(mac)
    mac.calls.clear()
    with pytest.raises(account_register.LoginError) as exc:
        _call(mac, None)
    assert exc.value.kind == "precondition" and str(exc.value) == "確定に使う資格情報が無い"
    assert not _commit(mac).exists()
    assert mac.calls == []  # 本登録の項目の不在も確かめない
    assert reg.pending_dir(mac.store, "work1").is_dir() and reg.names(mac.store) == []


def test_new_commit_without_body_is_refused_before_the_same_named_item_check(mac):
    """本登録の項目と同じ名前の項目があっても、資格情報が無いことを先に理由にする。"""
    final = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)
    mac.items[final] = "someone-elses"
    _mac_start(mac)
    mac.calls.clear()
    with pytest.raises(account_register.LoginError) as exc:
        _call(mac, None)
    assert exc.value.kind == "precondition" and mac.calls == []
    assert mac.items[final] == "someone-elses" and not _commit(mac).exists()


def test_new_commit_record_has_the_started_fields(mac, monkeypatch):
    _mac_start(mac)
    _put_pending(mac)
    rec = _started_rec(mac, monkeypatch)
    assert set(rec) == {
        "version", "name", "email", "org_id", "org_name", "generation", "old_generation",
        "keychain", "pending_digest", "started_at", "stage",
    }  # fmt: skip
    assert rec["version"] == 1 and rec["name"] == "work1" and rec["stage"] == "started"
    assert (rec["email"], rec["org_id"], rec["org_name"]) == ("a@example.com", "o1", "Org")
    assert rec["old_generation"] is None
    assert rec["keychain"] == account_register.commit_keys(mac.store, "work1", mac.env)
    assert rec["pending_digest"] == account_files.body_digest(BODY)
    assert rec["started_at"] == reg.iso_utc(1001.0)
    assert isinstance(rec["generation"], str) and len(rec["generation"]) == 32


def test_new_commit_records_the_current_generation_on_relogin(mac, monkeypatch):
    _registered_for_relogin(mac)
    _mac_start(mac)
    _put_pending(mac)
    rec = _started_rec(mac, monkeypatch)
    assert rec["old_generation"] == "a" * 32 and rec["generation"] != "a" * 32


def test_each_new_commit_gets_a_fresh_generation(mac, monkeypatch):
    _mac_start(mac)
    _put_pending(mac)
    first = _started_rec(mac, monkeypatch)["generation"]
    _commit(mac).unlink()
    final = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)
    mac.items.pop(final), mac.marks.pop(final)  # 1 回目が書いた本登録の項目を取り除き、新しい登録として始め直す
    second = _started_rec(mac, monkeypatch)["generation"]
    assert first != second


def test_rerun_from_started_without_body_stops_and_keeps_the_record(mac, monkeypatch):
    _mac_start(mac)
    _put_pending(mac)
    rec = _started_rec(mac, monkeypatch)
    mac.calls.clear()
    with pytest.raises(account_register.LoginError) as exc:
        _call(mac, None, rec=rec)
    assert exc.value.kind == "precondition" and str(exc.value) == "確定に使う資格情報が無い"
    assert "write" not in mac.calls and "delete" not in mac.calls
    assert json.loads(_commit(mac).read_text()) == rec  # 記録は started のまま


def test_rerun_from_started_with_the_item_written_needs_no_body(mac, monkeypatch):
    """書き込み済みと確かめた実行し直しは資格情報なしで進み、途中の項目に触れない。"""
    _mac_start(mac)
    _put_pending(mac)
    rec = _started_rec(mac, monkeypatch)
    final = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)
    mac.items[final], mac.marks[final] = json.dumps(BODY), rec["generation"]
    mac.calls.clear()
    got = _call(mac, None, rec=rec, final_written=True)
    assert got == rec["generation"]
    assert "write" not in mac.calls and "delete" not in mac.calls
    assert _mac_item(mac, pending=True) is not None  # 読み直さず触れない
    assert reg.load(mac.store, "work1").email == "a@example.com" and not _commit(mac).exists()


def test_rerun_with_a_record_does_not_write_a_new_record(mac, monkeypatch):
    """記録を渡した実行し直しは新しい世代を作らず、渡した記録の世代で確定する。"""
    _mac_start(mac)
    _put_pending(mac)
    rec = _started_rec(mac, monkeypatch)
    got = _call(mac, BODY, rec=rec, now=2000.0)
    assert got == rec["generation"]
    assert mac.marks[mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)] == rec["generation"]
    assert _mac_item(mac, pending=True) is None
