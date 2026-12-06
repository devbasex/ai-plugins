"""macOS のアカウントの登録（#5138 の Task 9。5138:7・5138:11・5138:12、I19・I20）。"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.domains.relay import account_login
from ndf.domains.relay import account_register
from ndf.domains.relay import account_registry as reg

BODY = {"claudeAiOauth": {"accessToken": "tok-a", "refreshToken": "ref-a"}}


class _Login:
    """ログインの子（`claude auth login`）の代わり。起動しない。認可の URL を出力へ書き、認可コードを受ける FIFO の読み手を持つ。"""

    def __init__(self) -> None:
        self.fds: list[int] = []
        self.envs: list[dict] = []

    def __call__(self, argv, *, env, stdin, stdout, **_):
        assert argv[1:] == ["auth", "login"]
        out = stdout
        self.envs.append(dict(env))
        self.fds.append(os.dup(stdin))  # 2 回目の書き込みが読み手の無い FIFO で失敗しないよう、子の代わりに持つ
        os.write(out, b"Open https://claude.ai/oauth/authorize?x=1\n")
        return SimpleNamespace(pid=999_999_999, poll=lambda: None)  # 実在しない pid（誤ってシグナルを送っても届かない）

    def close(self) -> None:
        for fd in self.fds:
            os.close(fd)


class _Crash(Exception):
    """確定の途中で止まった（プロセスが落ちた）ことの代わり。"""


class _Mac:
    """`security` の代わり。項目を (アカウント名, サービス名) の主キーで持つ。`marks` は項目の識別子（`-G`）、`fail` は操作ごとの失敗の種類。"""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], str] = {}
        self.marks: dict[tuple[str, str], str] = {}
        self.fail: dict[str, str] = {}
        self.after: dict[str, str] = {}  # 操作は反映したうえで返す結果の種類（打ち切られたが反映された場合）
        self.calls: list[str] = []

    def _key(self, config_dir, environ):
        from ndf.adapters import keychain

        return keychain.account_name(environ), keychain.service_name(config_dir)

    def _res(self, op, ok):
        from ndf.adapters import keychain

        self.calls.append(op)
        return keychain.Result(self.fail[op]) if op in self.fail else ok

    def _matches(self, key, mark) -> bool:
        return key in self.items and (mark is None or self.marks.get(key) == mark)

    def read(self, config_dir, environ, seconds):
        from ndf.adapters import keychain

        got = self.items.get(self._key(config_dir, environ))
        ok = keychain.Result("ok", value=got) if got is not None else keychain.Result("not_found", code=44)
        return self._res("read", ok)

    def write(self, config_dir, environ, payload, seconds, create=False, mark=None):
        from ndf.adapters import keychain

        key = self._key(config_dir, environ)
        # -U は -G の値も更新先を探す条件にする（Apple の keychain_add.c）。識別子の違う項目は見つからず、作ろうとして重なる
        dup = key in self.items and (create or (mark is not None and self.marks.get(key) != mark))
        res = self._res("write", keychain.Result("duplicate", code=45) if dup else keychain.Result("ok"))
        if res.kind == "ok":
            self.items[key] = payload
            if mark is not None:
                self.marks[key] = mark
        return res

    def delete(self, config_dir, environ, seconds, mark=None):
        from ndf.adapters import keychain

        key = self._key(config_dir, environ)
        res = self._res("delete", keychain.Result("ok"))
        if res.kind == "ok" and self._matches(key, mark):
            self.items.pop(key, None)
            self.marks.pop(key, None)
        return keychain.Result(self.after["delete"]) if "delete" in self.after and res.kind == "ok" else res

    def exists(self, config_dir, environ, seconds, mark=None):
        from ndf.adapters import keychain

        if mark is not None:
            found = self._matches(self._key(config_dir, environ), mark)
        else:
            found = any(s == keychain.service_name(config_dir) for _, s in self.items)
        return self._res("exists", keychain.Result("ok") if found else keychain.Result("not_found", code=44))

    def has(self, config_dir, environ) -> bool:
        return self._key(config_dir, environ) in self.items


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """macOS の登録の環境: 偽の Keychain・ログインの子と本人確認の差し替え・保存先を返す（claude も security も起動しない）。"""
    from ndf.domains.relay import account_files

    fake = _Mac()
    monkeypatch.setattr(account_files, "keeps_in_keychain", lambda: True)
    for fn in ("read", "write", "delete", "exists"):
        monkeypatch.setattr(account_files.keychain, fn, getattr(fake, fn))
    login = _Login()
    monkeypatch.setattr(account_login, "_claude", lambda: "claude")
    monkeypatch.setattr(account_login, "require_claude", lambda claude, env: None)
    monkeypatch.setattr(account_login.subprocess, "Popen", login)
    monkeypatch.setattr(account_login, "_start_time", lambda pid: None)  # 子は生きていない（止めるシグナルを送らない）
    monkeypatch.setattr(account_login, "_identity", lambda claude, config_dir, environ: reg.Identity("a@example.com", "o1", "Org"))
    store = tmp_path / "store"
    env = {"PATH": "/usr/bin:/bin", "USER": "alice", "HOME": str(tmp_path / "home"), "CLAUDE_CONFIG_DIR": str(tmp_path / "shared")}
    fake.store, fake.env, fake.login = store, env, login
    yield fake
    login.close()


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
    final = mac._key(str(reg.child_config_dir(mac.store, name)), mac.env)
    mac.items[final] = json.dumps({"claudeAiOauth": {"accessToken": "old", "refreshToken": "old"}})
    mac.marks[final] = "a" * 32  # 前の登録の確定が、その世代を識別子として付けた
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


def test_5138_mac_a_failed_pending_delete_keeps_the_commit_and_a_rerun_deletes_it(mac):
    """途中の項目を消せなければ記録（placing）と途中の config を残し、打ち直しが突き合わせて消してから登録を終える。"""
    _mac_start(mac)
    mac.fail["delete"] = "locked"
    with pytest.raises(account_login.LoginError):
        _mac_login(mac)
    pending = reg.pending_dir(mac.store, "work1")
    assert json.loads((pending / "commit.json").read_text())["stage"] == "placing"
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
    """本登録の項目へ書く前に止まり、途中の項目も無くなっていれば、続けられないので確定を捨てて 1 回目からやり直させる。"""
    if relogin:
        _registered_for_relogin(mac)
    _stop_at_started(mac)
    mac.items.pop(mac._key(str(reg.child_config_dir(mac.store, "work1", pending=True)), mac.env))  # 利用者が消した
    with pytest.raises(account_login.LoginError, match="1 回目からやり直す") as exc:
        account_login.add(mac.store, "work1", None, mac.env, now=2000.0)
    assert exc.value.kind == "refused" and not reg.pending_dir(mac.store, "work1").exists()
    assert _mac_item(mac) is None  # 新しい資格情報はまだ書いていない（登録し直しの前の項目は消した後）
    if relogin:  # 今の登録は needs_relogin のまま使わせない
        assert reg.load(mac.store, "work1").needs_relogin is True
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


def test_5138_mac_login_child_does_not_get_the_secure_storage_override(mac):
    """決定 7: 資格情報の保存先を上書きする変数をログインの子へ渡さない（共有の資格情報へ書かせない）。"""
    mac.env["CLAUDE_SECURESTORAGE_CONFIG_DIR"] = str(mac.store.parent / "shared")
    _mac_start(mac)
    env = mac.login.envs[-1]
    assert "CLAUDE_SECURESTORAGE_CONFIG_DIR" not in env
    assert env["CLAUDE_CONFIG_DIR"] == str(reg.child_config_dir(mac.store, "work1", pending=True))


def _stop_at_started(mac):
    """記録を stage=started まで書き、本登録の項目へ書く手前で止める（書き込みの失敗。記録は残る）。"""
    _mac_start(mac)
    mac.fail["write"] = "locked"
    with pytest.raises(account_login.LoginError):
        _mac_login(mac)
    del mac.fail["write"]
    assert json.loads((reg.pending_dir(mac.store, "work1") / "commit.json").read_text())["stage"] == "started"


def test_5138_mac_a_rerun_does_not_overwrite_an_item_created_by_another_registration(mac):
    """I19: 止まっている間に名前の衝突した別の登録が本登録の項目を作ったら、打ち直しはそれを上書きも削除もしない。"""
    _stop_at_started(mac)
    final = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)
    mac.items[final] = "someone-elses"
    mac.calls.clear()
    with pytest.raises(account_login.LoginError) as exc:
        account_login.add(mac.store, "work1", None, mac.env, now=1002.0)
    assert exc.value.kind == "refused" and "別の名前" in str(exc.value)
    assert mac.items[final] == "someone-elses" and _mac_item(mac, pending=True) is None
    assert mac.calls.count("read") == 1  # 読むのは途中の項目だけ。衝突した本登録の項目の値は読まない
    assert not reg.pending_dir(mac.store, "work1").exists() and reg.names(mac.store) == []


def test_5138_mac_a_rerun_refuses_an_owner_registered_meanwhile(mac):
    """止まっている間に同じ本人が別の名前で登録されたら、打ち直しは確定せずに途中の状態を捨てる。"""
    _stop_at_started(mac)
    other = reg.account_dir(mac.store, "work2")
    other.mkdir()
    reg.write(other / reg.ACCOUNT_FILE, {"name": "work2", "email": "a@example.com", "org_id": "o1", "generation": "b" * 32})
    with pytest.raises(account_login.LoginError, match="同じメールアドレスと組織で登録済み: work2"):
        account_login.add(mac.store, "work1", None, mac.env, now=1002.0)
    assert reg.names(mac.store) == ["work2"] and _mac_item(mac) is None and _mac_item(mac, pending=True) is None
    assert not reg.pending_dir(mac.store, "work1").exists()


def test_5138_mac_a_rerun_does_not_revive_a_removed_registration(mac, monkeypatch):
    """登録し直しを止めている間に登録が外されたら、打ち直しは登録を戻さず、この確定が書いた項目を消す。"""
    _registered_for_relogin(mac)
    _mac_start(mac)
    real = _crash_before(monkeypatch, "placing")
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_write_commit", real)
    shutil.rmtree(reg.account_dir(mac.store, "work1"))  # account remove の代わり
    with pytest.raises(account_login.LoginError, match="登録が外されたか置き換わった"):
        account_login.add(mac.store, "work1", None, mac.env, now=1002.0)
    assert reg.load(mac.store, "work1") is None and _mac_item(mac) is None and _mac_item(mac, pending=True) is None
    assert not reg.pending_dir(mac.store, "work1").exists()


@pytest.mark.parametrize("replaced", ["not json", json.dumps({"claudeAiOauth": {"accessToken": "other", "refreshToken": "other"}})])
def test_5138_mac_a_replaced_pending_item_is_not_written_nor_deleted(mac, replaced):
    """止まっている間に途中の項目が置き換わったら、確定を始めたときの中身と違うので本登録へ書かず、その項目にも触れない。"""
    _stop_at_started(mac)
    pending = mac._key(str(reg.child_config_dir(mac.store, "work1", pending=True)), mac.env)
    mac.items[pending] = replaced
    with pytest.raises(account_login.LoginError, match="確かめられない"):
        account_login.add(mac.store, "work1", None, mac.env, now=1002.0)
    assert mac.items[pending] == replaced and _mac_item(mac) is None
    assert not reg.pending_dir(mac.store, "work1").exists() and reg.names(mac.store) == []


def test_5138_mac_a_rerun_removes_the_old_config_the_new_login_did_not_create(mac, monkeypatch):
    """Value 3: 新しいログインが .claude.json を作らなかった登録し直しは、置く直前で止まって打ち直しても前の oauthAccount を残さない。"""
    d = _registered_for_relogin(mac)
    (d / reg.CONFIG_FILE).write_text('{"oauthAccount": {"emailAddress": "old"}}')
    _mac_start(mac)
    real = account_register._replace_on_relogin

    def crash(*a, **k):
        raise _Crash("before placing")

    monkeypatch.setattr(account_register, "_replace_on_relogin", crash)
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_replace_on_relogin", real)
    assert account_login.add(mac.store, "work1", None, mac.env, now=1002.0).email == "a@example.com"
    assert not (d / reg.CONFIG_FILE).exists() and not reg.load(mac.store, "work1").needs_relogin


def test_5138_mac_a_rerun_after_placement_still_settles_the_old_generation(mac):
    """Value 3・6: 前の世代の片付けに失敗したら確定の記録を残し、打ち直しが片付けを続ける。"""
    _registered_for_relogin(mac)
    _mac_start(mac)
    mac.items[mac._key(str(reg.child_config_dir(mac.store, "work1", pending=True)), mac.env)] = json.dumps(BODY)
    got = account_login.add(mac.store, "work1", "good", mac.env, now=1001.0, settle=lambda old, new: False)
    assert got.email == "a@example.com" and (reg.pending_dir(mac.store, "work1") / "commit.json").is_file()
    settled = []
    account_login.add(mac.store, "work1", None, mac.env, now=1002.0, settle=lambda old, new: settled.append((old, new)) or True)
    assert settled == [("a" * 32, reg.generation(mac.store, "work1"))]
    assert not reg.pending_dir(mac.store, "work1").exists()


def test_5138_mac_an_expired_pending_item_that_cannot_be_deleted_is_tried_once(mac):
    """期限切れの途中の項目を消せなければ、同じ名前の登録はその失敗で止まり、同じ削除を打ち直さない。"""
    _mac_start(mac)
    mac.fail["delete"] = "locked"
    mac.calls.clear()
    with pytest.raises(account_login.LoginError, match="ロックを解除"):
        account_login.add(mac.store, "work1", None, mac.env, now=5000.0)
    assert mac.calls.count("delete") == 1


def test_5138_mac_a_stop_after_the_pending_item_was_deleted_does_not_touch_a_later_pending_item(mac, monkeypatch):
    """placing の後に確定を捨てるとき、後から同じ名前で作られた途中の項目に触れない（確定の途中の項目は消し終えている）。"""
    _registered_for_relogin(mac)
    _mac_start(mac)
    real = account_register._replace_on_relogin

    def crash(*a, **k):
        raise _Crash("before placing")

    monkeypatch.setattr(account_register, "_replace_on_relogin", crash)
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_replace_on_relogin", real)
    shutil.rmtree(reg.account_dir(mac.store, "work1"))  # account remove の代わり
    later = mac._key(str(reg.child_config_dir(mac.store, "work1", pending=True)), mac.env)
    mac.items[later] = "later-login"
    with pytest.raises(account_login.LoginError, match="登録が外されたか置き換わった"):
        account_login.add(mac.store, "work1", None, mac.env, now=1002.0)
    assert mac.items[later] == "later-login" and _mac_item(mac) is None


def test_5138_mac_dropping_a_commit_deletes_only_the_item_with_its_mark(mac, monkeypatch):
    """確定を捨てるとき、本登録の項目は中身が同じでも、この確定の識別子が無ければ消さない。識別子の付いた項目が無いと
    確かめた後なので、削除も打たない。"""
    _mac_start(mac)
    real = _crash_before(monkeypatch, "item_written")
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_write_commit", real)
    final = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)
    mac.marks.pop(final)  # 同じ中身の、識別子の無い別の項目に置き換わった
    mac.items.pop(mac._key(str(reg.child_config_dir(mac.store, "work1", pending=True)), mac.env))
    with pytest.raises(account_login.LoginError, match="1 回目からやり直す"):
        account_login.add(mac.store, "work1", None, mac.env, now=1002.0)
    assert json.loads(mac.items[final]) == BODY and mac.calls[-2:] == ["read", "exists"]  # 無かった途中の項目・識別子の確かめ


def test_5138_mac_a_rerun_under_another_user_keeps_the_commit(mac, monkeypatch):
    """確定を始めたときと USER が違えば、別の項目を指すので何も消さずに止まり、記録を残す。"""
    _mac_start(mac)
    real = _crash_before(monkeypatch, "placing")
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_write_commit", real)
    other = {**mac.env, "USER": "bob"}
    mac.calls.clear()
    with pytest.raises(account_login.LoginError, match="USER") as exc:
        account_login.add(mac.store, "work1", None, other, now=1002.0)
    assert exc.value.kind == "precondition" and mac.calls == []
    assert (reg.pending_dir(mac.store, "work1") / "commit.json").is_file() and json.loads(_mac_item(mac)) == BODY
    assert account_login.add(mac.store, "work1", None, mac.env, now=1003.0).email == "a@example.com"


@pytest.mark.parametrize("removed_by_commit", [False, True])
def test_5138_mac_a_broken_registration_resumes_only_when_the_commit_removed_it(mac, removed_by_commit):
    """前の登録が壊れていた確定は、確定自身が account.json を途中のディレクトリへ移したときだけ、登録が無い状態から続ける。"""
    mac.store.mkdir()
    rec = {
        "old_generation": "",
        "generation": "c" * 32,
        "stage": "started",
        "email": "a@example.com",
        "keychain": account_register.commit_keys(mac.store, "work1", mac.env),
    }
    if removed_by_commit:
        reg.pending_dir(mac.store, "work1").mkdir()
        (reg.pending_dir(mac.store, "work1") / account_register.BROKEN_ACCOUNT_FILE).write_text("{")
        account_login._recheck_commit(mac.store, "work1", mac.env, rec, None)
    else:
        with pytest.raises(account_login.LoginError, match="登録が外されたか置き換わった"):
            account_login._recheck_commit(mac.store, "work1", mac.env, rec, None)


def test_5138_mac_relogin_replaces_the_item_and_marks_it_with_the_new_generation(mac):
    """登録し直しは前の世代の識別子が付いた項目だけを消してから、新しい世代の識別子を付けて作る（-U は識別子の違う項目を
    更新できない）。前の項目の値は読まず、security の起動は 4 回（途中の項目を読む・前の項目を消す・作る・途中の項目を消す）。"""
    _registered_for_relogin(mac)
    _mac_start(mac)
    mac.calls.clear()
    assert _mac_login(mac).email == "a@example.com"
    assert mac.calls == ["read", "delete", "write", "delete"]
    final = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)
    assert json.loads(mac.items[final]) == BODY and mac.marks[final] == reg.generation(mac.store, "work1")
    assert not reg.load(mac.store, "work1").needs_relogin


@pytest.mark.parametrize("mark", [None, "b" * 32], ids=["unmarked", "other"])
def test_5138_mac_relogin_keeps_an_item_without_the_old_generation_mark(mac, mark):
    """Value 6: 本登録の項目に前の世代の識別子が付いていなければ、前の登録が作ったと確かめられないので、消さずに止まる。"""
    _registered_for_relogin(mac)
    final = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)
    mac.items[final] = "someone-elses"
    mac.marks.pop(final)
    if mark is not None:
        mac.marks[final] = mark
    _mac_start(mac)
    with pytest.raises(account_login.LoginError, match="別の名前"):
        _mac_login(mac)
    assert mac.items[final] == "someone-elses" and mac.marks.get(final) == mark
    assert mac.calls.count("read") == 1  # 読むのは途中の項目だけ


def test_5138_mac_register_measures_the_line_with_the_mark(mac):
    """決定 8: 識別子を足すと 1 行に収まらない資格情報は、書き込みを始めずに長さ超過で止まる。"""
    from ndf.adapters import keychain
    from ndf.domains.relay import account_files

    config = str(reg.child_config_dir(mac.store, "work1"))
    n = 3000
    while not keychain.line_fits(config, mac.env, account_files._dumps({"claudeAiOauth": {"accessToken": "x" * n}}), create=True):
        n -= 1
    body = {"claudeAiOauth": {"accessToken": "x" * n}}  # 識別子なしの作成なら収まる最大の長さ
    _mac_start(mac)
    with pytest.raises(account_login.LoginError, match="1 行に収まらない"):
        _mac_login(mac, body=body)
    assert "write" not in mac.calls and reg.names(mac.store) == []


def test_5138_mac_a_rerun_after_the_pending_delete_keeps_a_later_pending_item(mac, monkeypatch):
    """途中の項目を消すときに止まった打ち直しは（記録は placing）、後から同じ名前で作られた途中の項目を消さない。"""
    from ndf.domains.relay import account_files

    _mac_start(mac)
    real = account_files.item_delete

    def crash_on_pending(target, mark=None):
        if target.pending:
            raise _Crash("deleting the pending item")
        return real(target, mark=mark)

    monkeypatch.setattr(account_register.account_files, "item_delete", crash_on_pending)
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register.account_files, "item_delete", real)
    assert json.loads((reg.pending_dir(mac.store, "work1") / "commit.json").read_text())["stage"] == "placing"
    later = mac._key(str(reg.child_config_dir(mac.store, "work1", pending=True)), mac.env)
    mac.items[later] = json.dumps({"claudeAiOauth": {"accessToken": "later", "refreshToken": "later"}})
    assert account_login.add(mac.store, "work1", None, mac.env, now=1002.0).email == "a@example.com"
    assert later in mac.items and json.loads(_mac_item(mac)) == BODY


def _crash_on_final_write(monkeypatch):
    """本登録の項目を書く直前に止まる（その前の手順は終わっている）。戻す関数を返す。"""
    from ndf.domains.relay import account_files

    real = account_files.item_write

    def crash(target, body, create=False, mark=None):
        if not target.pending:
            raise _Crash("before writing the final item")
        return real(target, body, create=create, mark=mark)

    monkeypatch.setattr(account_register.account_files, "item_write", crash)
    return lambda: monkeypatch.setattr(account_register.account_files, "item_write", real)


def test_5138_mac_a_relogin_rerun_after_the_old_item_was_deleted_does_not_delete_a_later_item(mac, monkeypatch):
    """登録し直しで前の項目を消した後に止まった打ち直しは、その間に同じ名前で作られた項目を消さずに止まる。"""
    _registered_for_relogin(mac)
    _mac_start(mac)
    restore = _crash_on_final_write(monkeypatch)
    with pytest.raises(_Crash):
        _mac_login(mac)
    restore()
    final = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)
    assert final not in mac.items  # 前の項目は消した
    mac.items[final] = "someone-elses"
    with pytest.raises(account_login.LoginError, match="別の名前"):
        account_login.add(mac.store, "work1", None, mac.env, now=1002.0)
    assert mac.items[final] == "someone-elses" and reg.load(mac.store, "work1").needs_relogin


def test_5138_mac_a_relogin_rerun_keeps_the_item_it_already_wrote(mac, monkeypatch):
    """Value 3: 本登録の項目を書いた後に止まった登録し直しは、打ち直しで項目を消し直さず、次の手順から続ける。"""
    _registered_for_relogin(mac)
    _mac_start(mac)
    real = _crash_before(monkeypatch, "item_written")
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_write_commit", real)
    mac.calls.clear()
    assert account_login.add(mac.store, "work1", None, mac.env, now=1002.0).email == "a@example.com"
    assert mac.calls == ["read", "write", "exists", "delete"]  # 作成は重なって返り、識別子で書き込み済みと分かる。消すのは途中の項目だけ
    assert json.loads(_mac_item(mac)) == BODY and not reg.load(mac.store, "work1").needs_relogin


@pytest.mark.parametrize("replaced", [False, True])
def test_5138_mac_a_rerun_from_item_written_deletes_only_its_own_pending_item(mac, monkeypatch, replaced):
    """item_written からの打ち直しは途中の項目を突き合わせ、この確定の項目だけを消す（置き換わった項目には触れない）。"""
    _mac_start(mac)
    real = _crash_before(monkeypatch, "placing")
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_write_commit", real)
    pending = mac._key(str(reg.child_config_dir(mac.store, "work1", pending=True)), mac.env)
    other = json.dumps({"claudeAiOauth": {"accessToken": "other", "refreshToken": "other"}})
    if replaced:
        mac.items[pending] = other
    assert account_login.add(mac.store, "work1", None, mac.env, now=1002.0).email == "a@example.com"
    assert mac.items.get(pending) == (other if replaced else None)


def test_5138_mac_a_stop_before_the_pending_delete_still_deletes_it_on_rerun(mac, monkeypatch):
    """Value 3・6: placing を書いて途中の項目を消す前に止まっても、打ち直しはこの確定の途中の項目を消してから成功を返す。"""
    from ndf.domains.relay import account_files

    _mac_start(mac)
    real = account_files.item_delete

    def crash_on_pending(target, mark=None):
        if target.pending:
            raise _Crash("before deleting the pending item")
        return real(target, mark=mark)

    monkeypatch.setattr(account_register.account_files, "item_delete", crash_on_pending)
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register.account_files, "item_delete", real)
    assert _mac_item(mac, pending=True) is not None  # この確定の途中の項目が残っている
    assert account_login.add(mac.store, "work1", None, mac.env, now=1002.0).email == "a@example.com"
    assert _mac_item(mac, pending=True) is None and not reg.pending_dir(mac.store, "work1").exists()


def _crash_on_final_delete(monkeypatch):
    """前の世代の識別子が付いた本登録の項目を消す直前に止まる。戻す関数を返す。"""
    from ndf.domains.relay import account_files

    real = account_files.item_delete

    def crash(target, mark=None):
        if not target.pending and mark == "a" * 32:
            raise _Crash("before deleting the old item")
        return real(target, mark=mark)

    monkeypatch.setattr(account_register.account_files, "item_delete", crash)
    return lambda: monkeypatch.setattr(account_register.account_files, "item_delete", real)


def test_5138_mac_a_relogin_rerun_before_the_old_item_was_deleted_continues(mac, monkeypatch):
    """Value 3: 前の項目を消す前に止まった登録し直しは、打ち直しで前の世代の識別子が付いた項目を消し、確定を続ける。"""
    _registered_for_relogin(mac)
    _mac_start(mac)
    restore = _crash_on_final_delete(monkeypatch)
    with pytest.raises(_Crash):
        _mac_login(mac)
    restore()
    assert "old" in _mac_item(mac)  # 前の項目は残っている
    assert account_login.add(mac.store, "work1", None, mac.env, now=1002.0).email == "a@example.com"
    final = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)
    assert json.loads(mac.items[final]) == BODY and mac.marks[final] == reg.generation(mac.store, "work1")


def test_5138_mac_a_relogin_delete_that_timed_out_after_deleting_does_not_delete_a_later_item(mac):
    """削除の結果が打ち切りで分からなくても、打ち直しは前の世代の識別子が付いていない項目を消さずに止まる。"""
    _registered_for_relogin(mac)
    _mac_start(mac)
    mac.after["delete"] = "timeout"  # 前の項目は消えたが、結果は打ち切りで返る
    with pytest.raises(account_login.LoginError, match="応答"):
        _mac_login(mac)
    del mac.after["delete"]
    final = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)
    assert final not in mac.items
    mac.items[final] = "someone-elses"
    with pytest.raises(account_login.LoginError, match="別の名前"):
        account_login.add(mac.store, "work1", None, mac.env, now=1002.0)
    assert mac.items[final] == "someone-elses"


def test_5138_mac_a_rerun_without_the_pending_item_keeps_the_final_item_already_written(mac, monkeypatch):
    """Value 3: 本登録の項目へ書いた後に止まり、途中の項目が無くなっていても、書き終えた資格情報を捨てずに確定を続ける。"""
    _mac_start(mac)
    real = _crash_before(monkeypatch, "item_written")
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_write_commit", real)
    mac.items.pop(mac._key(str(reg.child_config_dir(mac.store, "work1", pending=True)), mac.env))
    mac.calls.clear()
    assert account_login.add(mac.store, "work1", None, mac.env, now=1002.0).email == "a@example.com"
    assert json.loads(_mac_item(mac)) == BODY and reg.load(mac.store, "work1").email == "a@example.com"
    assert mac.calls == ["read", "exists"]  # 無いと分かった途中の項目を、確定の中で読み直さない


def test_5138_mac_a_rerun_before_writing_does_not_look_up_the_mark_first(mac):
    """本登録の項目へ書く前に止まった新規登録の打ち直しは、作成を先に試し、識別子の検索を挟まない。"""
    _stop_at_started(mac)
    mac.calls.clear()
    assert account_login.add(mac.store, "work1", None, mac.env, now=1002.0).email == "a@example.com"
    assert mac.calls == ["read", "write", "delete"]


def test_5138_mac_register_accepts_a_body_that_fits_the_create_line(mac):
    """決定 8: 長さは実際に送る作成の 1 行（-U なし・識別子つき）で測り、収まる資格情報を断らない。"""
    from ndf.adapters import keychain
    from ndf.domains.relay import account_files

    target = account_files.Target(mac.store, "work1", mac.env)
    n = 3000
    while not keychain.line_fits(
        target.config_dir, mac.env, account_files._dumps({"claudeAiOauth": {"accessToken": "x" * n}}), create=True, mark="0" * 32
    ):
        n -= 1
    body = {"claudeAiOauth": {"accessToken": "x" * n}}
    assert account_files.fits(target, body)
    assert not keychain.line_fits(target.config_dir, mac.env, account_files._dumps(body), mark="0" * 32)  # 更新の 1 行では収まらない


def test_5138_mac_a_broken_registration_keeps_its_record_and_can_start_again(mac):
    """利用者のデータ: 壊れた登録を同じ名前で登録し直して作成が重なれば、退避した account.json を元へ戻して止まる。
    元の記録を残したまま、同じ名前の 1 回目を名前の確かめを差し替えずに始められる。"""
    d = _registered_for_relogin(mac)
    (d / reg.ACCOUNT_FILE).write_text("{broken")
    final = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)
    mac.marks.pop(final)  # 世代が分からないので前の項目は消さず、作成が重なる
    kept = mac.items[final]
    _mac_start(mac)
    mac.calls.clear()
    with pytest.raises(account_login.LoginError, match="別の名前"):
        _mac_login(mac)
    assert mac.calls == ["read", "write", "exists", "delete"]  # 前の世代が分からないので前の項目を消す起動は無い（4 回）
    assert (d / reg.ACCOUNT_FILE).read_text() == "{broken" and not reg.pending_dir(mac.store, "work1").exists()
    assert mac.items[final] == kept  # 項目には触れない
    assert _mac_start(mac).needs_code


def test_5138_mac_relogin_with_an_unmarked_item_does_not_guide_to_a_deletion(mac):
    """登録し直しで識別子の外れた項目に重なれば、調べるための項目の名前と別の名前での登録を案内する。
    項目や登録を消すコマンドは案内しない（確かめた対象に結び付かず、後で打ち直すと登録し直した後の登録まで消すため）。"""
    from ndf.adapters import keychain

    d = _registered_for_relogin(mac)
    final = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)
    mac.marks.pop(final)
    _mac_start(mac)
    with pytest.raises(account_login.LoginError) as exc:
        _mac_login(mac)
    service = keychain.service_name(str(reg.child_config_dir(mac.store, "work1")))
    text = str(exc.value)
    assert exc.value.kind == "refused" and service in text and "別の名前" in text
    assert "remove" not in text and "security delete-generic-password" not in text
    assert final in mac.items and (d / reg.ACCOUNT_FILE).is_file()  # 項目にも登録にも触れない


def test_5138_a_broken_registration_is_refused_off_macos(tmp_path, monkeypatch):
    """macOS 以外の登録し直しは壊れた記録を退避せずに消すので、壊れた登録は名前の確かめで止める（今までどおり）。"""
    from ndf.domains.relay import account_files

    monkeypatch.setattr(account_files, "keeps_in_keychain", lambda: False)
    d = reg.account_dir(tmp_path, "work1")
    d.mkdir(parents=True)
    (d / reg.ACCOUNT_FILE).write_text("{broken")
    with pytest.raises(reg.AccountError):
        account_login.check_name(tmp_path, "work1")


def test_5138_11_sweep_removes_a_finished_commit_dir_but_keeps_one_still_committing(mac, monkeypatch):
    real = _crash_before(monkeypatch, "placing")
    _mac_start(mac)
    with pytest.raises(_Crash):
        _mac_login(mac)
    monkeypatch.setattr(account_register, "_write_commit", real)
    assert account_login.sweep_pending(mac.store, now=99999.0) == set()  # 確定の途中は期限を過ぎても捨てない
    assert (reg.pending_dir(mac.store, "work1") / "commit.json").is_file()
    got = account_login.add(mac.store, "work1", None, mac.env, now=99999.0)  # 打ち直しが確定を終える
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
    with pytest.raises(account_login.LoginError, match="ロックを解除"):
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
    assert reg.pending_dir(mac.store, "work1").exists()  # 保存先を直した後の打ち直しが同じ項目を消す
    monkeypatch.setattr(account_login.account_files, "check_target", real)
    account_login.discard_pending(mac.store, "work1", mac.env)
    assert not reg.pending_dir(mac.store, "work1").exists()


def test_5138_remove_purge_item_deletes_only_the_final_item_and_treats_absent_as_done(mac):
    _registered_for_relogin(mac)
    assert account_login.check_item(mac.store, "work1", mac.env) is True and mac.calls == ["exists"]  # 値は読まない
    assert account_login.purge_item(mac.store, "work1", mac.env) is None and _mac_item(mac) is None
    assert account_login.purge_item(mac.store, "work1", mac.env) is None  # 既に無い


def test_5138_remove_does_not_touch_an_item_of_another_owner(mac):
    _registered_for_relogin(mac)
    final = mac._key(str(reg.child_config_dir(mac.store, "work1")), mac.env)
    mac.marks[final] = "b" * 32  # 同じサービス名を別のアカウントの確定が取った
    assert account_login.check_item(mac.store, "work1", mac.env) is False
    assert account_login.purge_item(mac.store, "work1", mac.env) is None and _mac_item(mac) is not None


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
    kind, text = account_login.purge_item(mac.store, "work1", mac.env)
    assert kind == "precondition" and "ロックを解除" in text and "account remove work1" in text and _mac_item(mac) is not None


def test_5138_remove_check_item_refuses_a_shared_target(mac, monkeypatch):
    _registered_for_relogin(mac)
    monkeypatch.setattr(account_login.account_files, "check_target", lambda target: "not_account_local")
    kind, text = account_login.check_item(mac.store, "work1", mac.env)
    assert kind == "refused" and "remove" in text
