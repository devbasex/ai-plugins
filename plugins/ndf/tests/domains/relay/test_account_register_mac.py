"""macOS のアカウントの登録（#5138 の Task 9。5138:7・5138:11・5138:12、I19・I20）。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from ndf.domains.relay import account_login
from ndf.domains.relay import account_register
from ndf.domains.relay import account_registry as reg

MAC_CLAUDE = """#!/bin/sh
# macOS の claude auth の代わり。login は URL を出して認可コードを待ち、ログインした目じるしのファイルを設定ディレクトリへ置く（資格情報は Keychain 側）
if [ "$2" = "login" ]; then
  echo "Open https://claude.ai/oauth/authorize?x=1"
  read code
  [ "$code" = "good" ] || exit 1
  : > "$CLAUDE_CONFIG_DIR/.mac-login"
  exit 0
fi
if [ "$2" = "status" ]; then
  if [ -f "$CLAUDE_CONFIG_DIR/.mac-login" ]; then
    echo '{"loggedIn": true, "email": "a@example.com", "orgId": "o1", "orgName": "Org"}'
  else
    echo '{"loggedIn": false}'
  fi
  exit 0
fi
exit 0
"""
BODY = {"claudeAiOauth": {"accessToken": "tok-a", "refreshToken": "ref-a"}}


class _Crash(Exception):
    """確定の途中で止まった（プロセスが落ちた）ことの代わり。"""


class _Mac:
    """`security` の代わり。項目を (アカウント名, サービス名) の主キーで持つ。`fail` は操作ごとの失敗の種類。"""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], str] = {}
        self.fail: dict[str, str] = {}
        self.calls: list[str] = []

    def _key(self, config_dir, environ):
        from ndf.adapters import keychain

        return keychain.account_name(environ), keychain.service_name(config_dir)

    def _res(self, op, ok):
        from ndf.adapters import keychain

        self.calls.append(op)
        return keychain.Result(self.fail[op]) if op in self.fail else ok

    def read(self, config_dir, environ, seconds):
        from ndf.adapters import keychain

        got = self.items.get(self._key(config_dir, environ))
        ok = keychain.Result("ok", value=got) if got is not None else keychain.Result("not_found", code=44)
        return self._res("read", ok)

    def write(self, config_dir, environ, payload, seconds):
        from ndf.adapters import keychain

        res = self._res("write", keychain.Result("ok"))
        if res.kind == "ok":
            self.items[self._key(config_dir, environ)] = payload
        return res

    def delete(self, config_dir, environ, seconds):
        from ndf.adapters import keychain

        res = self._res("delete", keychain.Result("ok"))
        if res.kind == "ok":
            self.items.pop(self._key(config_dir, environ), None)
        return res

    def exists(self, config_dir, environ, seconds):
        from ndf.adapters import keychain

        service = keychain.service_name(config_dir)
        found = any(s == service for _, s in self.items)
        return self._res("exists", keychain.Result("ok") if found else keychain.Result("not_found", code=44))

    def has(self, config_dir, environ) -> bool:
        return self._key(config_dir, environ) in self.items


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """macOS の登録の環境: 偽の Keychain・偽の claude・保存先を返す。"""
    from ndf.domains.relay import account_files

    fake = _Mac()
    monkeypatch.setattr(account_files, "keeps_in_keychain", lambda: True)
    for fn in ("read", "write", "delete", "exists"):
        monkeypatch.setattr(account_files.keychain, fn, getattr(fake, fn))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "claude"
    exe.write_text(MAC_CLAUDE)
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    store = tmp_path / "store"
    env = {"PATH": os.environ["PATH"], "USER": "alice", "HOME": str(tmp_path / "home"), "CLAUDE_CONFIG_DIR": str(tmp_path / "shared")}
    fake.store, fake.env = store, env
    return fake


def _mac_start(mac, name="work1"):
    got = account_login.add(mac.store, name, None, mac.env, now=1000.0)
    assert got.needs_code
    return got


def _mac_login(mac, name="work1", body=BODY, code="good"):
    """ログインの子が終わり、途中の項目へ資格情報が入った状態にして 2 回目を打つ。"""
    mac.items[mac._key(str(reg.child_config_dir(mac.store, name, pending=True)), mac.env)] = json.dumps(body)
    return account_login.add(mac.store, name, code, mac.env, now=1001.0)


def _mac_item(mac, name="work1", pending=False):
    return mac.items.get(mac._key(str(reg.child_config_dir(mac.store, name, pending=pending)), mac.env))


def test_5138_mac_registers_with_the_keychain_item_and_does_not_touch_the_other_account(mac):
    """条件 7・12: macOS で登録でき、2 つ目の登録は 1 つ目の項目を書き換えない。"""
    _mac_start(mac)
    got = _mac_login(mac)
    assert (got.name, got.needs_code, got.email) == ("work1", False, "a@example.com")
    assert json.loads(_mac_item(mac)) == BODY
    assert _mac_item(mac, pending=True) is None  # 途中の項目は消える
    assert not reg.pending_dir(mac.store, "work1").exists()
    assert reg.load(mac.store, "work1").email == "a@example.com"
    first = _mac_item(mac)
    _mac_start(mac, "work2")
    mac.items[mac._key(str(reg.child_config_dir(mac.store, "work2", pending=True)), mac.env)] = json.dumps(
        {"claudeAiOauth": {"accessToken": "tok-b", "refreshToken": "ref-b"}}
    )
    with pytest.raises(account_login.LoginError, match="同じメールアドレスと組織"):
        account_login.add(mac.store, "work2", "good", mac.env, now=1002.0)
    assert _mac_item(mac) == first and _mac_item(mac, "work2") is None
    assert not reg.pending_dir(mac.store, "work2").exists()


def test_5138_mac_start_gives_the_child_the_pending_config_dir_string(mac):
    _mac_start(mac)
    assert (reg.pending_dir(mac.store, "work1") / "config").is_dir()
    assert account_login._pending_config(mac.store, "work1") == reg.child_config_dir(mac.store, "work1", pending=True)


def test_5138_mac_start_refuses_when_a_same_named_item_exists_and_leaves_it(mac):
    """条件 12（I19）: 途中の項目と同じ名前の項目があれば、ログインの子を起動せず、その項目に触れない。"""
    pending = str(reg.child_config_dir(mac.store, "work1", pending=True))
    mac.items[mac._key(pending, mac.env)] = "someone-elses"
    with pytest.raises(account_login.LoginError) as exc:
        account_login.add(mac.store, "work1", None, mac.env, now=1000.0)
    assert exc.value.kind == "refused" and "別の名前" in str(exc.value)
    assert mac.items[mac._key(pending, mac.env)] == "someone-elses"
    assert "delete" not in mac.calls and not reg.pending_dir(mac.store, "work1").exists()


@pytest.mark.parametrize("kind", ["locked", "timeout", "unavailable"])
def test_5138_mac_start_does_not_take_a_failed_check_as_absent(mac, kind):
    mac.fail["exists"] = kind
    with pytest.raises(account_login.LoginError) as exc:
        account_login.add(mac.store, "work1", None, mac.env, now=1000.0)
    assert exc.value.kind == "precondition" and "work1" in str(exc.value)
    assert not (reg.pending_dir(mac.store, "work1") / "pending.json").exists() and not reg.pending_dir(mac.store, "work1").exists()


@pytest.mark.parametrize(
    "kind, cause, text",
    [
        ("locked", "precondition", "ロックを解除"),
        ("denied", "refused", "許可されなかった"),
        ("not_found", "refused", "資格情報を Keychain に置かなかった"),
        ("unavailable", "precondition", "起動できない"),
        ("timeout", "precondition", "応答が"),
        ("failed", "precondition", "security が失敗した"),
    ],
)
def test_5138_mac_register_stops_with_the_reason_when_the_item_cannot_be_read(mac, kind, cause, text):
    """条件 11: 途中の項目を読めなければ理由と次にすることを出し、登録せず、途中の状態を捨てる。"""
    _mac_start(mac)
    if kind != "not_found":
        mac.fail["read"] = kind
    with pytest.raises(account_login.LoginError) as exc:
        account_login.add(mac.store, "work1", "good", mac.env, now=1001.0)
    assert exc.value.kind == cause and text in str(exc.value) and "ndf relay account add work1" in str(exc.value)
    assert reg.names(mac.store) == [] and not reg.pending_dir(mac.store, "work1").exists()


def test_5138_mac_register_mentions_the_fallback_file_when_the_item_is_missing(mac):
    _mac_start(mac)
    (reg.pending_dir(mac.store, "work1") / "config" / reg.CRED_FILE).write_text("{}")
    with pytest.raises(account_login.LoginError, match="Keychain に書けなかった"):
        account_login.add(mac.store, "work1", "good", mac.env, now=1001.0)
    assert reg.names(mac.store) == []


def test_5138_mac_register_does_not_start_when_the_line_does_not_fit(mac):
    big = {"claudeAiOauth": {"accessToken": "x" * 5000, "refreshToken": "y"}}
    _mac_start(mac)
    with pytest.raises(account_login.LoginError, match="1 行に収まらない") as exc:
        _mac_login(mac, body=big)
    assert exc.value.kind == "precondition" and "write" not in mac.calls
    assert not reg.pending_dir(mac.store, "work1").exists() and reg.names(mac.store) == []


def test_5138_mac_register_refuses_a_same_named_final_item_without_a_registration(mac):
    """条件 12（I19）: 今の登録が無い名前の本登録の項目と同じ名前の項目があれば、書かずに止め、その項目に触れない。"""
    final = str(reg.child_config_dir(mac.store, "work1"))
    mac.items[mac._key(final, mac.env)] = "someone-elses"
    _mac_start(mac)
    with pytest.raises(account_login.LoginError) as exc:
        _mac_login(mac)
    assert exc.value.kind == "refused" and "別の名前" in str(exc.value)
    assert mac.items[mac._key(final, mac.env)] == "someone-elses"
    assert not (reg.pending_dir(mac.store, "work1") / "commit.json").exists() and not reg.pending_dir(mac.store, "work1").exists()


def _registered_for_relogin(mac, name="work1"):
    d = reg.account_dir(mac.store, name)
    d.mkdir(parents=True)
    reg.write(d / reg.ACCOUNT_FILE, {"name": name, "email": "a@example.com", "needs_relogin": True, "generation": "a" * 32})
    (d / "settings.json").write_text("{}")
    final = str(reg.child_config_dir(mac.store, name))
    mac.items[mac._key(final, mac.env)] = json.dumps({"claudeAiOauth": {"accessToken": "old", "refreshToken": "old"}})
    return d


def _crash_before(monkeypatch, stage):
    """`commit.json` の `stage` を書く直前に止まる（その手順は終わっているが、記録は前のまま）。"""
    real = account_register._write_commit

    def stop(path, rec):
        if rec.get("stage") == stage:
            raise _Crash(stage)
        real(path, rec)

    monkeypatch.setattr(account_register, "_write_commit", stop)
    return real


def test_5138_mac_a_stop_before_commit_json_is_written_starts_over(mac, monkeypatch):
    """`commit.json` を書く前に止まった状態は、途中の状態を捨てて新しい登録を始める。"""
    _mac_start(mac)
    real = _crash_before(monkeypatch, "started")
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_write_commit", real)
    assert not (reg.pending_dir(mac.store, "work1") / "commit.json").exists()
    assert _mac_item(mac, "work1", pending=True) is None and not reg.pending_dir(mac.store, "work1").exists()


@pytest.mark.parametrize("stage", ["item_written", "placing"])
@pytest.mark.parametrize("relogin", [False, True], ids=["new", "relogin"])
def test_5138_mac_rerun_after_a_crash_ends_in_the_same_state(mac, monkeypatch, stage, relogin):
    if relogin:
        _registered_for_relogin(mac)
    _mac_start(mac)
    real = _crash_before(monkeypatch, stage)
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_write_commit", real)
    assert (reg.pending_dir(mac.store, "work1") / "commit.json").is_file()
    got = account_login.add(mac.store, "work1", None, mac.env, now=9999.0)  # 期限を過ぎても、確定の途中は捨てない
    assert (got.name, got.needs_code, got.email) == ("work1", False, "a@example.com")
    assert json.loads(_mac_item(mac)) == BODY and _mac_item(mac, pending=True) is None
    assert not reg.pending_dir(mac.store, "work1").exists()
    acc = reg.load(mac.store, "work1")
    assert acc.email == "a@example.com" and not acc.needs_relogin
    if relogin:
        assert (reg.account_dir(mac.store, "work1") / "settings.json").exists()


def test_5138_mac_a_failed_write_keeps_the_state_and_a_rerun_continues(mac):
    _mac_start(mac)
    mac.fail["write"] = "locked"
    with pytest.raises(account_login.LoginError) as exc:
        _mac_login(mac)
    assert exc.value.kind == "precondition" and "ロックを解除" in str(exc.value)
    pending = reg.pending_dir(mac.store, "work1")
    assert json.loads((pending / "commit.json").read_text())["stage"] == "started"
    assert _mac_item(mac, pending=True) is not None and reg.names(mac.store) == []
    del mac.fail["write"]
    got = account_login.add(mac.store, "work1", None, mac.env, now=1002.0)
    assert got.email == "a@example.com" and json.loads(_mac_item(mac)) == BODY and not pending.exists()


def test_5138_mac_a_failed_pending_delete_keeps_commit_at_item_written(mac):
    _mac_start(mac)
    mac.fail["delete"] = "locked"
    with pytest.raises(account_login.LoginError):
        _mac_login(mac)
    pending = reg.pending_dir(mac.store, "work1")
    assert json.loads((pending / "commit.json").read_text())["stage"] == "item_written"
    assert reg.names(mac.store) == [] and (pending / "config").is_dir()
    del mac.fail["delete"]
    assert account_login.add(mac.store, "work1", None, mac.env, now=1002.0).email == "a@example.com"
    assert json.loads(_mac_item(mac)) == BODY and _mac_item(mac, pending=True) is None


def test_5138_mac_a_partial_relogin_placement_keeps_the_files_already_moved(mac, monkeypatch):
    """登録し直しで設定のファイルを 1 つ移した後に止まり、打ち直すと、移ったファイルを消さずに残りを移す。"""
    d = _registered_for_relogin(mac)
    _mac_start(mac)
    (reg.pending_dir(mac.store, "work1") / "config" / reg.CONFIG_FILE).write_text('{"oauthAccount": {"emailAddress": "new"}}')
    real = account_register.os.replace
    moved = []

    def one_then_crash(src, dst, *a, **k):
        if Path(src).name in (reg.CONFIG_FILE, reg.ACCOUNT_FILE) and Path(dst).parent == d:
            if moved:
                raise _Crash("after one file")
            moved.append(Path(src).name)
        return real(src, dst, *a, **k)

    monkeypatch.setattr(account_register.os, "replace", one_then_crash)
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register.os, "replace", real)
    assert moved == [reg.CONFIG_FILE] and (d / reg.CONFIG_FILE).exists()
    got = account_login.add(mac.store, "work1", None, mac.env, now=9999.0)
    assert got.email == "a@example.com" and (d / reg.CONFIG_FILE).exists() and not reg.load(mac.store, "work1").needs_relogin
    assert not reg.pending_dir(mac.store, "work1").exists()


def test_5138_mac_a_rerun_after_the_account_file_was_placed_only_removes_the_pending_dir(mac, monkeypatch):
    _mac_start(mac)
    real = reg.discard

    def fails(path):
        raise OSError("busy")

    monkeypatch.setattr(account_register.reg, "discard", fails)
    got = _mac_login(mac)  # 登録は済んだとして返す
    assert got.email == "a@example.com"
    monkeypatch.setattr(account_register.reg, "discard", real)
    mac.calls.clear()
    again = account_login.add(mac.store, "work1", None, mac.env, now=9999.0)
    assert again.email == "a@example.com" and mac.calls == [] and not reg.pending_dir(mac.store, "work1").exists()


@pytest.mark.parametrize("relogin", [False, True], ids=["new", "relogin"])
def test_5138_mac_a_commit_without_the_pending_item_is_dropped_and_restarts_from_the_first_call(mac, monkeypatch, relogin):
    if relogin:
        _registered_for_relogin(mac)
    _mac_start(mac)
    real = _crash_before(monkeypatch, "item_written")  # started まで進めて止める
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_write_commit", real)
    mac.items.pop(mac._key(str(reg.child_config_dir(mac.store, "work1", pending=True)), mac.env))  # 利用者が消した
    with pytest.raises(account_login.LoginError, match="1 回目からやり直す") as exc:
        account_login.add(mac.store, "work1", None, mac.env, now=2000.0)
    assert exc.value.kind == "refused" and not reg.pending_dir(mac.store, "work1").exists()
    if relogin:  # 今の登録があれば本登録の項目と needs_relogin は止まったときのまま
        assert reg.load(mac.store, "work1").needs_relogin is True and _mac_item(mac) is not None
    else:
        assert _mac_item(mac) is None  # この登録のために書いた本登録の項目を消す
    assert _mac_start(mac, "work1").needs_code


def test_5138_mac_a_commit_with_an_unreadable_pending_item_keeps_everything(mac, monkeypatch):
    _mac_start(mac)
    real = _crash_before(monkeypatch, "item_written")
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_write_commit", real)
    mac.fail["read"] = "locked"
    with pytest.raises(account_login.LoginError, match="ロックを解除"):
        account_login.add(mac.store, "work1", None, mac.env, now=2000.0)
    assert (reg.pending_dir(mac.store, "work1") / "commit.json").is_file() and _mac_item(mac, pending=True) is not None
