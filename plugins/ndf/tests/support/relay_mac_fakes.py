"""macOS のアカウントの登録・掃除・削除のテストに共通する偽物と補助（#5138）。

test_account_register_mac.py・test_account_cleanup_mac.py が共有する。`security` とログインの子は偽物に差し替え、
claude も security も起動しない。fixture は `mac_fixture`（名前は mac）で、使うテストのモジュールが読み込む。
"""

from __future__ import annotations

import json
import os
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

    def _target(self, config_dir, environ, mark):
        """`security` が選ぶ項目の主キー。識別子があれば、アカウント名を渡さずサービス名と識別子で検索する（実物と同じ）。"""
        from ndf.adapters import keychain

        if mark is None:
            key = self._key(config_dir, environ)
            return key if key in self.items else None
        service = keychain.service_name(config_dir)
        return next((k for k in self.items if k[1] == service and self.marks.get(k) == mark), None)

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

        key = self._target(config_dir, environ, mark)
        res = self._res("delete", keychain.Result("ok", code=0 if key is not None else 44))  # 見つからなければ 44 で ok
        if res.kind == "ok" and key is not None:
            self.items.pop(key, None)
            self.marks.pop(key, None)
        return keychain.Result(self.after["delete"]) if "delete" in self.after and res.kind == "ok" else res

    def exists(self, config_dir, environ, seconds, mark=None):
        from ndf.adapters import keychain

        if mark is not None:
            found = self._target(config_dir, environ, mark) is not None
        else:
            found = any(s == keychain.service_name(config_dir) for _, s in self.items)
        return self._res("exists", keychain.Result("ok") if found else keychain.Result("not_found", code=44))

    def present(self, config_dir, environ, seconds):
        from ndf.adapters import keychain

        found = self._key(config_dir, environ) in self.items
        return self._res("present", keychain.Result("ok") if found else keychain.Result("not_found", code=44))

    def has(self, config_dir, environ) -> bool:
        return self._key(config_dir, environ) in self.items


@pytest.fixture(name="mac")
def mac_fixture(tmp_path, monkeypatch):
    """macOS の登録の環境: 偽の Keychain・ログインの子と本人確認の差し替え・保存先を返す（claude も security も起動しない）。"""
    from ndf.domains.relay import account_files

    fake = _Mac()
    monkeypatch.setattr(account_files, "keeps_in_keychain", lambda: True)
    for fn in ("read", "write", "delete", "exists", "present"):
        monkeypatch.setattr(account_files.keychain, fn, getattr(fake, fn))
    # 失敗の後のロックの確かめ（#5331）も実の security を打たない。ロックを確かめるテストは、この後で差し替える
    monkeypatch.setattr(account_files, "keychain_locked", lambda: None)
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
