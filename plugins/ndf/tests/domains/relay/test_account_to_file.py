"""macOS のアカウントの資格情報をファイルへ移す `account to-file` と、移した後の登録し直し（#6146）。claude も security も起動しない。"""

from __future__ import annotations

import json
import os
import stat
import time
from types import SimpleNamespace

import pytest
from ndf.domains.relay import account_dir as ad
from ndf.domains.relay import account_files, account_login, account_to_file, cli, shared_lock
from ndf.domains.relay import account_registry as reg
from relay_mac_fakes import _mac_item, _mac_login, _mac_start, mac_fixture  # noqa: F401

LATER = int((time.time() + 3600) * 1000)


def _body(token: str, expires: int = LATER) -> dict:
    return {"claudeAiOauth": {"accessToken": token, "refreshToken": f"ref-{token}", "expiresAt": expires}}


@pytest.fixture
def registered(mac):
    """Keychain の項目に資格情報を持つ登録済みアカウント `work1`。"""
    _mac_start(mac)
    _mac_login(mac, body=_body("tok"))
    return mac


def _cred(mac):
    return reg.account_dir(mac.store, "work1") / reg.CRED_FILE


def _read(mac):
    target = account_files.Target(mac.store, "work1", mac.env)
    local = ad.check_local(mac.store, reg.account_dir(mac.store, "work1"), ad.shared_config_file(mac.env))
    return ad.read_auth(local, target)


def test_6146_moving_keeps_the_login_in_an_owner_only_file_and_leaves_no_keychain_item(registered):
    account_to_file.move(registered.store, "work1", registered.env)
    assert json.loads(_cred(registered).read_text()) == _body("tok")
    assert stat.S_IMODE(_cred(registered).stat().st_mode) == 0o600
    assert _mac_item(registered) is None
    registered.calls.clear()
    assert _read(registered)[0] == _body("tok")  # 移した後の macOS の側はファイルから読む
    assert registered.calls == []  # security を起動しない


def test_6146_an_account_that_was_not_moved_still_uses_the_keychain(registered):
    assert _read(registered)[0] == _body("tok")
    assert not _cred(registered).exists()


def test_6146_a_failed_delete_leaves_the_account_on_the_keychain_without_a_copy(registered):
    registered.fail["delete"] = "denied"
    with pytest.raises(account_login.LoginError):
        account_to_file.move(registered.store, "work1", registered.env)
    assert not _cred(registered).exists()
    assert _read(registered)[0] == _body("tok") and account_files.in_keychain(reg.account_dir(registered.store, "work1"))


def test_6146_a_failed_delete_does_not_drop_a_login_that_only_the_file_has(registered):
    _cred(registered).write_text(json.dumps(_body("newer", LATER + 1)))
    registered.fail["delete"] = "denied"
    with pytest.raises(account_login.LoginError):
        account_to_file.move(registered.store, "work1", registered.env)
    assert json.loads(_cred(registered).read_text()) == _body("newer", LATER + 1)


def test_6146_moving_again_after_stopping_before_the_flag_continues_from_the_file(registered):
    account_to_file.move(registered.store, "work1", registered.env)
    (reg.account_dir(registered.store, "work1") / shared_lock.FILE_MARK).unlink()  # 項目を消した直後に止まった状態
    account_to_file.move(registered.store, "work1", registered.env)
    assert _read(registered)[0] == _body("tok")


def test_6146_moving_again_takes_the_later_login_when_claude_wrote_the_item_back(registered):
    account_to_file.move(registered.store, "work1", registered.env)
    key = registered._key(str(reg.child_config_dir(registered.store, "work1")), registered.env)
    registered.items[key] = json.dumps(_body("newer", LATER + 1))
    _cred(registered).unlink()
    account_to_file.move(registered.store, "work1", registered.env)
    assert _read(registered)[0] == _body("newer", LATER + 1) and _mac_item(registered) is None


def test_6146_moving_is_refused_while_the_account_is_in_use(registered):
    with reg.locked(registered.store, "work1"):
        ad.new_lease(registered.store, "work1", "g")
    with pytest.raises(reg.AccountInUse):
        account_to_file.move(registered.store, "work1", registered.env)
    assert _mac_item(registered) is not None and not _cred(registered).exists()


def test_6146_moving_is_refused_where_credentials_are_already_files(registered, monkeypatch):
    monkeypatch.setattr(account_files, "keeps_in_keychain", lambda: False)
    with pytest.raises(account_login.LoginError):
        account_to_file.move(registered.store, "work1", registered.env)
    assert _mac_item(registered) is not None


def test_6146_logging_in_again_keeps_the_moved_account_in_the_file(registered):
    account_to_file.move(registered.store, "work1", registered.env)
    with reg.locked(registered.store, "work1"):
        reg.mark_relogin(registered.store, "work1")
    _mac_start(registered)
    _mac_login(registered, body=_body("again"))
    assert _read(registered)[0] == _body("again")
    assert registered.items == {}  # 途中の項目も本登録の項目も残らない
    assert not reg.load(registered.store, "work1").needs_relogin


def test_6146_the_refresh_lock_of_a_stopped_host_is_taken_over_only_for_a_moved_account(registered):
    account = reg.account_dir(registered.store, "work1")
    lock = account / account_files.REFRESH_LOCK
    lock.mkdir()
    os.utime(lock, (1, 1))
    with account_files.refresh_lock(account) as got:
        assert not got  # 移していないアカウントは、残った排他を横取りしない
    (account / shared_lock.FILE_MARK).touch()
    with account_files.refresh_lock(account) as got:
        assert got
    assert not lock.exists()


def test_6146_a_refresh_running_on_another_host_is_waited_for(registered):
    account = reg.account_dir(registered.store, "work1")
    (account / account_files.REFRESH_LOCK).mkdir()  # 届けも flock も見えないホストの更新
    wait = account_files.refresh_wait(account, registered.store, "work1", None)
    assert wait is account_files.RefreshWait.GO  # 移していないアカウントは従来どおり
    (account / shared_lock.FILE_MARK).touch()
    assert account_files.refresh_wait(account, registered.store, "work1", None) is account_files.RefreshWait.WAIT


def test_6146_another_host_holding_the_account_is_seen_without_flock(registered):
    (reg.account_dir(registered.store, "work1") / shared_lock.FILE_MARK).touch()
    (registered.store / reg.LOCKS_DIR / "work1.shared").mkdir()  # ほかのホストが持つ排他（flock は見えない）
    with pytest.raises(reg.AccountLockTimeout), reg.locked(registered.store, "work1", wait=0):
        pass


def test_6146_the_command_explains_the_weaker_protection_before_moving(registered, monkeypatch, capsys):
    monkeypatch.setenv("NDF_ACCOUNTS_DIR", str(registered.store))
    for key in ("USER", "CLAUDE_CONFIG_DIR"):
        monkeypatch.setenv(key, registered.env[key])
    assert cli.main(["account", "to-file", "work1"]) == 3
    stopped = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert stopped["cause"]["kind"] == "input_missing" and account_to_file.WEAKER in stopped["cause"]["detail"]
    assert _mac_item(registered) is not None  # 了承の前は何も変えない
    assert cli.main(["account", "to-file", "work1", "--yes"]) == 0
    assert account_to_file.WEAKER in json.loads(capsys.readouterr().out.splitlines()[-1])["warnings"]
    assert _mac_item(registered) is None


def test_6146_a_held_lock_is_renewed_so_that_claude_does_not_take_it_for_abandoned(tmp_path):
    lock = tmp_path / "lock"
    lock.mkdir()
    os.utime(lock, (1, 1))
    fd = os.open(lock, os.O_RDONLY)
    turns = iter([False, True])  # 1 回進めたら止める
    shared_lock._push_mtime(fd, SimpleNamespace(wait=lambda seconds: next(turns)))
    os.close(fd)
    assert time.time() - lock.stat().st_mtime < 10


def test_6146_a_lock_made_again_by_another_host_is_not_removed_by_the_old_owner(tmp_path):
    lock = tmp_path / "lock"
    lock.mkdir()
    with shared_lock.keep_renewing(lock):
        lock.rename(tmp_path / "gone")
        lock.mkdir()
    assert lock.is_dir()
