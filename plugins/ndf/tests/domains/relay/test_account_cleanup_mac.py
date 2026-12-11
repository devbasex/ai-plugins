"""macOS の登録の途中の状態を捨てる処理とアカウントの削除（#5138 の Task 10・11。5138:11、I1・I18）。

偽の Keychain・ログインの子と補助は `relay_mac_fakes`（tests/support）のものを使う。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from relay_mac_fakes import (  # noqa: F401 mac_fixture は fixture の mac として使う
    BODY,
    _Crash,
    _crash_before,
    _mac_item,
    _mac_login,
    _mac_start,
    _registered_for_relogin,
    mac_fixture,
)

from ndf.domains.relay import account_login
from ndf.domains.relay import account_register
from ndf.domains.relay import account_registry as reg


def test_5138_11_sweep_removes_a_finished_commit_dir_but_keeps_one_still_committing(mac, monkeypatch):
    real = _crash_before(monkeypatch, "placing")
    _mac_start(mac)
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_write_commit", real)
    assert account_login.sweep_pending(mac.store, now=99999.0) == set()  # 確定の途中は期限を過ぎても捨てない
    assert (reg.pending_dir(mac.store, "work1") / "commit.json").is_file()
    got = account_login.add(mac.store, "work1", None, mac.env, now=99999.0)  # 実行し直しが確定を終える
    assert got.email == "a@example.com"


def test_5138_11_sweep_removes_the_dir_of_a_finished_commit(mac, monkeypatch):
    _mac_start(mac)
    real = account_register.reg.discard
    monkeypatch.setattr(account_register.reg, "discard", lambda path: (_ for _ in ()).throw(OSError("busy")))
    _mac_login(mac)
    monkeypatch.setattr(account_register.reg, "discard", real)
    assert (reg.pending_dir(mac.store, "work1") / "commit.json").is_file()
    other = mac._key(str(reg.child_config_dir(mac.store, "work1", pending=True)), mac.env)
    mac.items[other] = "someone else"  # 確定が途中の項目を消した後に、同じ名前で作られた項目
    mac.calls.clear()
    assert account_login.sweep_pending(mac.store, now=99999.0) == {"work1"}
    assert not reg.pending_dir(mac.store, "work1").exists() and reg.load(mac.store, "work1").email == "a@example.com"
    assert mac.items[other] == "someone else" and mac.calls == []  # 確定済みの掃除は Keychain に触れない


def test_5138_11_sweep_keeps_a_commit_whose_settle_failed_until_the_rerun_settles(mac):
    _mac_start(mac)
    mac.items[mac._key(str(reg.child_config_dir(mac.store, "work1", pending=True)), mac.env)] = json.dumps(BODY)
    account_login.add(mac.store, "work1", "good", mac.env, now=1001.0, settle=lambda old, new: False)
    assert (reg.pending_dir(mac.store, "work1") / "commit.json").is_file()
    assert account_login.sweep_pending(mac.store, now=99999.0) == set()  # 世代が同じでも後始末が済むまで残す
    settled = []
    got = account_login.add(mac.store, "work1", None, mac.env, now=99999.0, settle=lambda old, new: settled.append(new) or True)
    assert got.email == "a@example.com" and settled == [reg.generation(mac.store, "work1")]
    assert not reg.pending_dir(mac.store, "work1").exists()


def test_5138_11_sweep_skips_a_finished_commit_dir_it_cannot_remove(mac, monkeypatch):
    _mac_start(mac)
    real = account_register.reg.discard
    monkeypatch.setattr(account_register.reg, "discard", lambda path: (_ for _ in ()).throw(OSError("busy")))
    _mac_login(mac)
    assert account_login.sweep_pending(mac.store, now=99999.0) == set()  # 消せなければ見送り、呼び手の登録を止めない
    monkeypatch.setattr(account_register.reg, "discard", real)
    assert reg.pending_dir(mac.store, "work1").exists()


def test_5138_11_rerun_returns_the_registration_when_another_sweep_removed_the_commit_first(mac, monkeypatch):
    _mac_start(mac)
    real = account_register.reg.discard
    monkeypatch.setattr(account_register.reg, "discard", lambda path: (_ for _ in ()).throw(OSError("busy")))
    _mac_login(mac)
    monkeypatch.setattr(account_register.reg, "discard", real)
    real(reg.pending_dir(mac.store, "work1"))  # 存在を確かめた後、排他を取る前にほかの名前の掃除が消した
    got = account_login._continue_commit(mac.store, "work1", mac.env, 99999.0)
    assert (got.name, got.needs_code, got.email) == ("work1", False, "a@example.com")


def test_5138_11_sweep_keeps_a_commit_of_another_generation(mac, monkeypatch):
    _mac_start(mac)
    real = account_register.reg.discard
    monkeypatch.setattr(account_register.reg, "discard", lambda path: (_ for _ in ()).throw(OSError("busy")))
    _mac_login(mac)
    monkeypatch.setattr(account_register.reg, "discard", real)
    rec = account_register.read_commit(mac.store, "work1")
    account_register._write_commit(account_register.commit_path(mac.store, "work1"), {**rec, "generation": "f" * 32})
    assert account_login.sweep_pending(mac.store, now=99999.0) == set()
    assert reg.pending_dir(mac.store, "work1").exists()


def test_5138_11_discard_keeps_the_directory_when_the_pending_item_cannot_be_deleted(mac):
    _mac_start(mac)
    mac.items[mac._key(str(reg.child_config_dir(mac.store, "work1", pending=True)), mac.env)] = "x"
    mac.fail["delete"] = "locked"
    with pytest.raises(account_login.LoginError, match="security unlock-keychain"):
        account_login.discard_pending(mac.store, "work1", mac.env)
    assert reg.pending_dir(mac.store, "work1").exists()
    del mac.fail["delete"]
    account_login.discard_pending(mac.store, "work1", mac.env)
    assert not reg.pending_dir(mac.store, "work1").exists() and _mac_item(mac, pending=True) is None


def test_5138_11_discard_keeps_the_directory_when_the_target_is_refused(mac, monkeypatch):
    _mac_start(mac)
    real = account_login.account_files.check_target
    monkeypatch.setattr(account_login.account_files, "check_target", lambda target: "not_account_local")
    with pytest.raises(account_login.LoginError):
        account_login.discard_pending(mac.store, "work1", mac.env)
    assert reg.pending_dir(mac.store, "work1").exists()  # 保存先を直した後の実行し直しが同じ項目を消す
    monkeypatch.setattr(account_login.account_files, "check_target", real)
    account_login.discard_pending(mac.store, "work1", mac.env)
    assert not reg.pending_dir(mac.store, "work1").exists()


def test_5138_remove_purge_item_deletes_only_the_final_item_and_treats_absent_as_done(mac):
    _registered_for_relogin(mac)
    assert account_login.check_item(mac.store, "work1", mac.env) is None and mac.calls == []  # security を打たない
    assert account_login.purge_item(mac.store, "work1", mac.env) == reg.Purged() and _mac_item(mac) is None
    assert mac.calls == ["delete"]  # 識別子で選んだ項目を消せたら、主キーの項目の有無を引き直さない
    mac.calls.clear()
    assert account_login.purge_item(mac.store, "work1", mac.env) == reg.Purged()  # 既に無い
    assert mac.calls == ["delete", "present"]


def test_5138_remove_purge_item_shares_one_wait_limit_between_the_delete_and_the_lookup(mac, monkeypatch):
    from ndf.adapters import keychain

    _registered_for_relogin(mac)
    waits = []
    monkeypatch.setattr(
        account_login.account_files.keychain, "delete", lambda c, e, seconds, mark=None: keychain.Result("ok", code=44, seconds=30.0)
    )
    monkeypatch.setattr(
        account_login.account_files.keychain,
        "present",
        lambda c, e, seconds: waits.append(seconds) or keychain.Result("not_found", code=44),
    )
    assert account_login.purge_item(mac.store, "work1", mac.env) == reg.Purged()
    assert waits == [account_login.account_files.prompt_seconds() - 30.0]  # 削除が使った秒数を引いた残りだけ待つ


def test_5138_remove_purge_item_leaves_items_of_another_generation_or_account_and_reports_them(mac):
    _registered_for_relogin(mac)
    service = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)[1]
    mac.marks[("alice", service)] = "b" * 32  # 同じ主キーの項目を利用者か別の確定が作り直した
    mac.items[("bob", service)] = "bob の資格情報"  # 同じサービス名でアカウント名が違う
    got = account_login.purge_item(mac.store, "work1", mac.env)
    assert got.blocked is None and "アカウント名 alice" in got.left and f"サービス名 {service}" in got.left
    assert mac.items[("alice", service)] and mac.items[("bob", service)] == "bob の資格情報"


def test_5138_remove_purge_item_reports_an_item_that_lost_the_identifier(mac):
    _registered_for_relogin(mac)
    mac.marks.clear()  # claude の更新などで識別子が外れた項目
    got = account_login.purge_item(mac.store, "work1", mac.env)
    assert got.blocked is None and got.left and _mac_item(mac) is not None


@pytest.mark.parametrize("item_left", [False, True], ids=["gone", "left"])
def test_5138_remove_purge_item_of_a_registration_without_a_usable_generation(mac, item_left):
    d = _registered_for_relogin(mac)
    reg.write(d / reg.ACCOUNT_FILE, {"name": "work1", "email": "a@example.com", "needs_relogin": False, "generation": "g1"})
    if not item_left:
        mac.items.clear()  # 利用者が資格情報を消し終えた旧い登録
    got = account_login.purge_item(mac.store, "work1", mac.env)
    assert got.blocked is None and bool(got.left) is item_left and mac.calls == ["present"]  # 削除は打たない
    assert (_mac_item(mac) is not None) is item_left


def test_5138_remove_logout_uses_the_same_config_dir_string_as_the_check(mac, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    seen = []
    monkeypatch.setattr(account_login.shutil, "which", lambda cmd: "claude")
    monkeypatch.setattr(account_login, "_auth", lambda claude, config_dir, environ, *args: seen.append(config_dir))
    account_login.logout(Path("store"), "work1", mac.env)  # 保存先を相対パスで指定した
    assert seen == [reg.child_config_dir(Path("store"), "work1")] and seen[0].is_absolute()


def test_5138_remove_purge_item_reports_a_failure_with_the_remove_guidance(mac):
    _registered_for_relogin(mac)
    mac.fail["delete"] = "locked"
    kind, text = account_login.purge_item(mac.store, "work1", mac.env).blocked
    assert kind == "precondition" and "security unlock-keychain" in text and "account remove work1" in text and _mac_item(mac) is not None


def test_5138_remove_check_item_refuses_a_shared_target(mac, monkeypatch):
    _registered_for_relogin(mac)
    monkeypatch.setattr(account_login.account_files, "check_target", lambda target: "not_account_local")
    kind, text = account_login.check_item(mac.store, "work1", mac.env)
    assert kind == "refused" and "remove" in text
