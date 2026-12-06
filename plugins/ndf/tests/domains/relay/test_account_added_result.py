"""登録の結果 `Added` の形（I-011 の前に今の振る舞いを固定する）。

登録済みの結果を作る 3 か所（`_register`・`_continue_commit`・`_registered_result`）は、どれも
`needs_code=False` で `url` と `expires_at` を持たず、本人のメールアドレスと組織名を載せる。組織名が空なら None にする。
偽の Keychain・ログインの子と補助は `relay_mac_fakes`（tests/support）のものを使う。"""

from __future__ import annotations

import json

import pytest
from relay_mac_fakes import (  # noqa: F401 mac_fixture は fixture の mac として使う
    _Crash,
    _crash_before,
    _mac_login,
    _mac_start,
    mac_fixture,
)

from ndf.domains.relay import account_login
from ndf.domains.relay import account_register
from ndf.domains.relay import account_registry as reg

ORG_CASES = [("Org", "Org"), ("", None)]


def _who(monkeypatch, org_name: str) -> None:
    monkeypatch.setattr(account_login, "_identity", lambda claude, config_dir, environ: reg.Identity("a@example.com", "o1", org_name))


def _done(org_name):
    return account_login.Added("work1", needs_code=False, url=None, expires_at=None, email="a@example.com", org_name=org_name)


@pytest.mark.parametrize(("org", "expected"), ORG_CASES)
def test_register_returns_the_identity_without_url(mac, monkeypatch, org, expected):
    """`_register`: 2 回目の登録の結果。組織名が空なら None。"""
    _who(monkeypatch, org)
    _mac_start(mac)
    assert _mac_login(mac) == _done(expected)


@pytest.mark.parametrize(("org", "expected"), ORG_CASES)
def test_continue_commit_before_placing_returns_the_identity_of_the_commit(mac, monkeypatch, org, expected):
    """`_continue_commit`: `account.json` を置く前に止まった確定の続き。結果は確定の記録の本人から作る。"""
    _who(monkeypatch, org)
    real = _crash_before(monkeypatch, "placing")
    _mac_start(mac)
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_write_commit", real)
    _who(monkeypatch, "ignored")  # 続きは本人を確かめ直さず、確定の記録の本人を使う
    assert account_login.add(mac.store, "work1", None, mac.env, now=99999.0) == _done(expected)


@pytest.mark.parametrize(("org", "expected"), ORG_CASES)
def test_continue_commit_after_placing_returns_the_identity_of_the_commit(mac, monkeypatch, org, expected):
    """`_continue_commit`: `account.json` まで置いた後（後始末だけが残る）の続き。"""
    _who(monkeypatch, org)
    _mac_start(mac)
    real = account_register.reg.discard
    monkeypatch.setattr(account_register.reg, "discard", lambda path: (_ for _ in ()).throw(OSError("busy")))
    _mac_login(mac)
    monkeypatch.setattr(account_register.reg, "discard", real)
    assert (reg.pending_dir(mac.store, "work1") / "commit.json").is_file()
    assert account_login._continue_commit(mac.store, "work1", mac.env, 99999.0) == _done(expected)


@pytest.mark.parametrize(("org", "expected"), ORG_CASES)
def test_registered_result_returns_the_saved_identity(tmp_path, org, expected):
    """`_registered_result`: 保存した登録から作る。組織名が空・記録の無い登録は None。"""
    d = tmp_path / "work1"
    d.mkdir()
    row = {"name": "work1", "email": "a@example.com", "needs_relogin": False, "org_id": "o1", "org_name": org}
    (d / reg.ACCOUNT_FILE).write_text(json.dumps(row), encoding="utf-8")
    assert account_login._registered_result(tmp_path, "work1") == _done(expected)


def test_registered_result_without_org_name_key_is_none(tmp_path):
    d = tmp_path / "work1"
    d.mkdir()
    row = {"name": "work1", "email": "a@example.com", "needs_relogin": False}
    (d / reg.ACCOUNT_FILE).write_text(json.dumps(row), encoding="utf-8")
    assert account_login._registered_result(tmp_path, "work1") == _done(None)


def test_registered_result_is_none_when_absent_or_waiting_for_relogin(tmp_path):
    assert account_login._registered_result(tmp_path, "work1") is None
    d = tmp_path / "work1"
    d.mkdir()
    row = {"name": "work1", "email": "a@example.com", "needs_relogin": True, "org_name": "Org"}
    (d / reg.ACCOUNT_FILE).write_text(json.dumps(row), encoding="utf-8")
    assert account_login._registered_result(tmp_path, "work1") is None
