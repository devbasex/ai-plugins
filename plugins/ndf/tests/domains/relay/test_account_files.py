"""資格情報の保存先（`account_files.py`。#5138 の Task 7。5138:12・5138:16、I1・I5・I19）。

詳細設計書の「資格情報の保存先」の「単体テストの観点」を縛る。`security` は偽の Keychain に差し替え、実の項目を使わない。
登録済みアカウントは `relay_account_world` の `_world` で作る。
"""

from __future__ import annotations

import json
import os
import shlex
from pathlib import Path
from typing import Optional

import pytest
from relay_account_world import ACCESS, _world

from ndf.adapters import keychain
from ndf.domains.relay import account_dir as ad
from ndf.domains.relay import account_files as af
from ndf.domains.relay import account_registry as reg

# ---------------------------------------------------------------- 資格情報の保存先（#5138 の Task 7。5138:12・5138:16、I1・I5・I19）


class _FakeKeychain:
    """`security` の代わりに、項目を (アカウント名, サービス名) の主キーで持つ。`exists` はサービス名だけで引く。"""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], str] = {}
        self.fail: Optional[str] = None
        self.calls: list[str] = []

    def _key(self, config_dir, environ) -> tuple[str, str]:
        return keychain.account_name(environ), keychain.service_name(config_dir)

    def read(self, config_dir, environ, seconds):
        self.calls.append("read")
        if self.fail:
            return keychain.Result(self.fail)
        got = self.items.get(self._key(config_dir, environ))
        return keychain.Result("ok", value=got) if got is not None else keychain.Result("not_found", code=44)

    def write(self, config_dir, environ, payload, seconds, create=False, mark=None):
        self.calls.append("write")
        if self.fail:
            return keychain.Result(self.fail)
        self.items[self._key(config_dir, environ)] = payload
        return keychain.Result("ok")

    def delete(self, config_dir, environ, seconds, mark=None):
        self.calls.append("delete")
        if self.fail:
            return keychain.Result(self.fail)
        self.items.pop(self._key(config_dir, environ), None)
        return keychain.Result("ok")

    def exists(self, config_dir, environ, seconds, mark=None):
        self.calls.append("exists")
        if self.fail:
            return keychain.Result(self.fail)
        service = keychain.service_name(config_dir)
        return keychain.Result("ok") if any(s == service for _, s in self.items) else keychain.Result("not_found", code=44)


@pytest.fixture
def mac(monkeypatch):
    """macOS の保存先（Keychain）へ切り替え、`security` を偽の Keychain に差し替える。"""
    fake = _FakeKeychain()
    monkeypatch.setattr(af, "keeps_in_keychain", lambda: True)
    for fn in ("read", "write", "delete", "exists"):
        monkeypatch.setattr(af.keychain, fn, getattr(fake, fn))
    return fake


def _env(w: dict, **extra: str) -> dict[str, str]:
    return {"CLAUDE_CONFIG_DIR": str(w["shared"]), "USER": "alice", **extra}


def _target(w: dict, name: str = "work1", pending: bool = False, **extra: str) -> af.Target:
    return af.Target(w["store"], name, _env(w, **extra), pending)


def _local_of(w: dict) -> ad.Local:
    got = ad.check_local(w["store"], w["acc"], w["shared_file"])
    assert not isinstance(got, str), got
    return got


def _pending_config(w: dict, name: str = "work2") -> Path:
    d = reg.child_config_dir(w["store"], name, pending=True)
    d.mkdir(parents=True)
    return d


def test_5138_child_config_dir_is_the_same_string_for_a_relative_store(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = Path("rel") / "accounts"
    assert reg.child_config_dir(store, "work1") == tmp_path / "rel" / "accounts" / "work1"
    assert reg.child_config_dir(store, "work1", pending=True) == tmp_path / "rel" / "accounts" / ".pending-work1" / "config"
    assert reg.pending_dir(store, "work1") == store / ".pending-work1"
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    assert reg.child_config_dir(Path("link"), "work1") == tmp_path / "link" / "work1"  # symlink を解かない


def test_5138_keeps_in_keychain_only_on_macos(monkeypatch):
    monkeypatch.setattr(af.sys, "platform", "darwin")
    assert af.keeps_in_keychain()
    monkeypatch.setattr(af.sys, "platform", "linux")
    assert not af.keeps_in_keychain()


def test_5138_check_target_passes_registered_and_pending_account_dirs(tmp_path):
    w = _world(tmp_path)
    _pending_config(w)
    assert af.check_target(_target(w)) is None
    assert af.check_target(_target(w, "work2", pending=True)) is None


def test_5138_check_target_passes_the_same_account_from_inside_its_child(tmp_path):
    w = _world(tmp_path)
    inside = {"CLAUDE_CONFIG_DIR": str(reg.child_config_dir(w["store"], "work1")), "NDF_SHARED_CONFIG_DIR": str(w["shared"])}
    assert af.check_target(af.Target(w["store"], "work1", {**inside, "USER": "alice"})) is None


@pytest.mark.parametrize("how", ["symlink", "outside", "pending_symlink", "pending_config_symlink"])
def test_5138_check_target_refuses_a_dir_that_is_not_the_accounts_own(tmp_path, how):
    w = _world(tmp_path)
    other = tmp_path / "elsewhere"
    other.mkdir()
    if how == "symlink":
        (w["store"] / "work2").symlink_to(other)
        target = _target(w, "work2")
    elif how == "outside":
        target = af.Target(w["store"] / "nested" / "..", "work1", _env(w))
        (w["store"] / "nested").symlink_to(other)  # `nested/..` の実パスは保存先の外
    elif how == "pending_symlink":
        (other / "config").mkdir()
        reg.pending_dir(w["store"], "work2").symlink_to(other)
        target = _target(w, "work2", pending=True)
    else:
        reg.pending_dir(w["store"], "work2").mkdir()
        (reg.pending_dir(w["store"], "work2") / "config").symlink_to(other)
        target = _target(w, "work2", pending=True)
    assert af.check_target(target) == "not_account_local"


@pytest.mark.parametrize("spelling", ["plain", "slash", "dot", "symlink"])
def test_5138_check_target_refuses_the_shared_config_dir_in_any_spelling(tmp_path, spelling):
    w = _world(tmp_path)
    acc = str(reg.child_config_dir(w["store"], "work1"))
    shared = {"plain": acc, "slash": acc + "/", "dot": str(w["store"]) + "/./work1", "symlink": str(tmp_path / "alias")}[spelling]
    if spelling == "symlink":
        (tmp_path / "alias").symlink_to(w["acc"])  # 名前は違うが実パスが同じ
    assert af.check_target(af.Target(w["store"], "work1", {"CLAUDE_CONFIG_DIR": shared, "USER": "alice"})) == "not_account_local"
    inside = {"CLAUDE_CONFIG_DIR": acc, "NDF_SHARED_CONFIG_DIR": shared}
    assert af.check_target(af.Target(w["store"], "work1", inside)) == "not_account_local"


@pytest.mark.parametrize("source", ["parent", "ndf_shared", "metered", "metered_env"])
def test_5138_check_target_refuses_a_shared_securestorage_dir_naming_the_account(tmp_path, source, monkeypatch):
    w = _world(tmp_path)
    acc = str(reg.child_config_dir(w["store"], "work1"))
    environ = _env(w)
    if source == "parent":
        environ["CLAUDE_SECURESTORAGE_CONFIG_DIR"] = acc
    elif source == "ndf_shared":
        environ.update({"NDF_SHARED_SECURESTORAGE_CONFIG_DIR": acc, "CLAUDE_SECURESTORAGE_CONFIG_DIR": "/other"})
    elif source == "metered":
        decl = reg.MeteredDecl("p", {"CLAUDE_SECURESTORAGE_CONFIG_DIR": acc}, {}, "")
        monkeypatch.setattr(af.reg, "load_metered", lambda store: (decl, None))
    else:  # 子の起動と同じく、環境変数の従量の接続の設定が保存した設定より先に使われる
        environ["NDF_SUPERVISE_CLAUDE_FALLBACK"] = f"CLAUDE_CODE_USE_BEDROCK=1 CLAUDE_SECURESTORAGE_CONFIG_DIR={shlex.quote(acc)}"
        monkeypatch.setattr(af.reg, "load_metered", lambda store: (reg.MeteredDecl("p", {"AWS_PROFILE": "x"}, {}, ""), None))
    assert af.check_target(af.Target(w["store"], "work1", environ)) == "not_account_local"


def test_5138_check_target_refuses_the_shared_dir_whose_real_path_is_spelled_differently(tmp_path, monkeypatch):
    """大文字小文字を区別しないファイルシステムでは実パスの文字列が揃わない。実体の番号で同じディレクトリを見つける（r1-4）。"""
    w = _world(tmp_path)
    (tmp_path / "Alias").symlink_to(w["acc"])
    monkeypatch.setattr(af.os.path, "realpath", os.path.abspath)  # 表記を畳まない realpath の代わり（名前も実パスの文字列も違う）
    assert (
        af.check_target(af.Target(w["store"], "work1", {"CLAUDE_CONFIG_DIR": str(tmp_path / "Alias"), "USER": "alice"}))
        == "not_account_local"
    )


@pytest.mark.parametrize("how", ["config_missing", "config_file", "pending_moved"])
def test_5138_check_target_refuses_a_pending_target_that_is_not_an_existing_dir(tmp_path, how):
    w = _world(tmp_path)
    d = reg.pending_dir(w["store"], "work2")
    if how == "config_missing":
        d.mkdir()
    elif how == "config_file":
        d.mkdir()
        (d / "config").write_text("x")
    # pending_moved: 途中のディレクトリごと移された（どちらも無い）
    assert af.check_target(_target(w, "work2", pending=True)) == "not_account_local"


def test_5138_check_target_allows_only_a_missing_registered_dir_for_the_first_commit(tmp_path):
    w = _world(tmp_path)
    assert af.check_target(_target(w, "work3")) is None  # 初回の確定は本登録の項目を書いてから設定ディレクトリを置く
    (w["store"] / "work3").write_text("x")
    assert af.check_target(_target(w, "work3")) == "not_account_local"


def test_5138_read_and_replace_auth_on_macos_refuse_a_pending_target_without_running_security(tmp_path, mac):
    w = _world(tmp_path)
    _pending_config(w, "work1")
    t = _target(w, "work1", pending=True)
    assert af.read_auth(_local_of(w), t) == "not_account_local"
    assert not af.replace_auth(_local_of(w), t, "x", {}, {})
    assert mac.calls == []


def test_5138_apply_pending_on_macos_discards_a_stale_pending_without_reading_the_item(tmp_path, mac):
    w = _world(tmp_path)
    ad.write_pending(
        _local_of(w),
        "g0",
        {"accessToken": "k-a", "refreshToken": "k-r"},
        {"accessToken": "n-a", "refreshToken": "n-r", "expiresAt": 4_102_444_800_000},
    )
    mac.fail = "locked"
    assert af.apply_pending("g1", _local_of(w), _target(w)) == "none"
    assert mac.calls == [] and not (w["acc"] / reg.PENDING_FILE).exists()


def test_5138_apply_pending_keeps_a_pending_that_cannot_be_read_for_now(tmp_path, mac, monkeypatch):
    """保留を一時的に読めないときは、壊れた保留と分けて残す（まだ当てていない新しいトークンを消さない。r2-2）。"""
    w = _world(tmp_path)
    ad.write_pending(_local_of(w), "g1", {"accessToken": "k-a", "refreshToken": "k-r"}, {"accessToken": "n-a", "refreshToken": "n-r"})
    monkeypatch.setattr(af, "_read_fd", lambda fd: (os.close(fd), None)[1])
    assert af.apply_pending("g1", _local_of(w), _target(w)) == "kept"
    assert (w["acc"] / reg.PENDING_FILE).exists() and mac.calls == []


def test_5138_check_target_protects_the_saved_metered_storage_even_when_the_env_overrides_it(tmp_path, monkeypatch):
    """環境変数の従量の接続の設定はこのプロセスの起動先だけを決める。別のプロセスが使う保存した設定の項目も守る（r2-1）。"""
    w = _world(tmp_path)
    acc = str(reg.child_config_dir(w["store"], "work1"))
    saved = reg.MeteredDecl("p", {"CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDE_SECURESTORAGE_CONFIG_DIR": acc}, {}, "")
    monkeypatch.setattr(af.reg, "load_metered", lambda store: (saved, None))
    environ = _env(w, NDF_SUPERVISE_CLAUDE_FALLBACK="CLAUDE_CODE_USE_BEDROCK=1 AWS_PROFILE=prod")
    assert af.check_target(af.Target(w["store"], "work1", environ)) == "not_account_local"


def test_5138_check_target_reads_the_saved_metered_settings_once_without_the_env(tmp_path, monkeypatch):
    """環境変数の従量の接続の設定が無ければ、保存した設定は 1 回だけ読む（r3-1）。"""
    w = _world(tmp_path)
    reads: list = []
    monkeypatch.setattr(af.reg, "load_metered", lambda store: (reads.append(store), (None, None))[1])
    assert af.check_target(_target(w)) is None
    assert len(reads) == 1


def test_5138_linux_login_keeps_the_pending_config_under_the_pending_dir(tmp_path, monkeypatch):
    """Linux の途中の設定ディレクトリは、作る途中のディレクトリの下（字面の正規化で symlink の直後の `..` を畳まない。r1-7）。"""
    from ndf.domains.relay import account_login

    monkeypatch.setattr(af, "keeps_in_keychain", lambda: False)
    (tmp_path / "real" / "deep").mkdir(parents=True)
    (tmp_path / "link").symlink_to(tmp_path / "real" / "deep")
    store = tmp_path / "link" / ".." / "accounts"  # OS は real/accounts、字面の正規化は tmp_path/accounts
    assert account_login._pending_config(store, "work1") == reg.pending_dir(store, "work1") / "config"


def test_5138_check_target_still_checks_other_names_when_the_metered_settings_are_unreadable(tmp_path, monkeypatch):
    w = _world(tmp_path)
    acc = str(reg.child_config_dir(w["store"], "work1"))
    monkeypatch.setattr(af.reg, "load_metered", lambda store: (None, "壊れている"))
    assert af.check_target(_target(w)) is None
    assert af.check_target(_target(w, CLAUDE_SECURESTORAGE_CONFIG_DIR=acc)) == "not_account_local"


def test_5138_read_auth_on_macos_reads_only_the_item_and_sees_the_pair(tmp_path, mac):
    w = _world(tmp_path)
    t = _target(w)
    assert af.item_write(t, {"claudeAiOauth": {"accessToken": "k-a", "refreshToken": "k-r"}, "x": 1}).kind == "ok"
    body, seen = af.read_auth(_local_of(w), t)
    assert body["claudeAiOauth"]["accessToken"] == "k-a"  # 設定ディレクトリの認証ファイル（ACCESS）は読まない
    assert seen == af.oauth_hash({"accessToken": "k-a", "refreshToken": "k-r"})


@pytest.mark.parametrize("payload", [None, "{broken", "[1]"])
def test_5138_read_auth_on_macos_without_a_usable_item_is_no_credentials(tmp_path, mac, payload):
    w = _world(tmp_path)
    t = _target(w)
    if payload is not None:
        mac.items[(keychain.account_name(t.environ), keychain.service_name(t.config_dir))] = payload
    assert af.read_auth(_local_of(w), t) == "no_credentials"


@pytest.mark.parametrize("kind", ["locked", "denied", "timeout", "unavailable", "failed"])
def test_5138_read_auth_on_macos_that_cannot_read_the_item_is_keychain_unavailable(tmp_path, mac, kind):
    w = _world(tmp_path)
    mac.fail = kind
    assert af.read_auth(_local_of(w), _target(w)) == "keychain_unavailable"


def test_5138_read_auth_on_macos_refuses_a_shared_target_without_running_security(tmp_path, mac):
    w = _world(tmp_path)
    t = af.Target(w["store"], "work1", {"CLAUDE_CONFIG_DIR": str(w["acc"]), "USER": "alice"})
    assert af.read_auth(_local_of(w), t) == "not_account_local"
    assert not af.replace_auth(_local_of(w), t, "x", {}, {})
    assert mac.calls == []


def test_5138_replace_auth_on_macos_swaps_only_the_oauth_when_the_pair_is_unchanged(tmp_path, mac):
    w = _world(tmp_path)
    t, local = _target(w), _local_of(w)
    af.item_write(t, {"claudeAiOauth": {"accessToken": "k-a", "refreshToken": "k-r"}, "x": 1})
    body, seen = af.read_auth(local, t)
    af.item_write(t, {"claudeAiOauth": {"accessToken": "k-a", "refreshToken": "k-r"}, "x": 2, "y": 3})  # ほかの欄は後から書かれた
    assert af.replace_auth(local, t, seen, {"accessToken": "n-a", "refreshToken": "n-r"}, body)
    got, _ = af.read_auth(local, t)
    assert got == {"claudeAiOauth": {"accessToken": "n-a", "refreshToken": "n-r"}, "x": 2, "y": 3}
    assert json.loads((w["acc"] / reg.CRED_FILE).read_text())["claudeAiOauth"]["accessToken"] == ACCESS  # ファイルは触らない


def test_5138_replace_auth_on_macos_keeps_a_pair_written_after_the_read(tmp_path, mac):
    w = _world(tmp_path)
    t, local = _target(w), _local_of(w)
    af.item_write(t, {"claudeAiOauth": {"accessToken": "k-a", "refreshToken": "k-r"}})
    body, seen = af.read_auth(local, t)
    af.item_write(t, {"claudeAiOauth": {"accessToken": "u-a", "refreshToken": "u-r"}})  # 読んだ後に claude が更新した
    assert not af.replace_auth(local, t, seen, {"accessToken": "n-a", "refreshToken": "n-r"}, body)
    assert af.read_auth(local, t)[0]["claudeAiOauth"]["accessToken"] == "u-a"
    mac.fail = "locked"
    assert not af.replace_auth(local, t, seen, {"accessToken": "n-a", "refreshToken": "n-r"}, body)


def test_5138_apply_pending_on_macos_writes_the_pending_refresh_to_the_item(tmp_path, mac):
    w = _world(tmp_path)
    t = _target(w)
    af.item_write(t, {"claudeAiOauth": {"accessToken": "k-a", "refreshToken": "k-r"}})
    ad.write_pending(
        _local_of(w),
        "g1",
        {"accessToken": "k-a", "refreshToken": "k-r"},
        {"accessToken": "n-a", "refreshToken": "n-r", "expiresAt": 4_102_444_800_000},
    )
    assert af.apply_pending("g1", _local_of(w), t) == "written"
    assert af.read_auth(_local_of(w), t)[0]["claudeAiOauth"]["accessToken"] == "n-a"
    assert not (w["acc"] / reg.PENDING_FILE).exists()


def test_5138_12_a_second_account_does_not_overwrite_the_first_accounts_item(tmp_path, mac):
    w = _world(tmp_path)
    _world(tmp_path, "work2")
    first, second = _target(w), _target(w, "work2")
    af.item_write(first, {"claudeAiOauth": {"accessToken": "one-a", "refreshToken": "one-r"}})
    assert af.item_absent(second).kind == "ok"
    af.item_write(second, {"claudeAiOauth": {"accessToken": "two-a", "refreshToken": "two-r"}})
    assert json.loads(af.item_read(first).value)["claudeAiOauth"]["accessToken"] == "one-a"
    body, _ = af.read_auth(_local_of(w), first)
    assert body["claudeAiOauth"]["accessToken"] == "one-a"


def test_5138_item_delete_removes_only_the_items_own_account_name(tmp_path, mac):
    w = _world(tmp_path)
    t = _target(w)
    other = af.Target(w["store"], "work1", {**t.environ, "USER": "bob"})
    af.item_write(t, {"a": 1})
    af.item_write(other, {"b": 2})
    assert af.item_delete(t).kind == "ok"
    assert af.item_read(t).kind == "not_found" and af.item_read(other).kind == "ok"
    assert af.item_delete(t).kind == "ok"  # 項目が無い削除も ok


def test_5138_19_item_absent_refuses_an_item_of_the_same_service_under_another_user(tmp_path, mac):
    w = _world(tmp_path)
    _pending_config(w)
    t = _target(w, "work2", pending=True)
    assert af.item_absent(t).kind == "ok"
    af.item_write(af.Target(w["store"], "work2", {**t.environ, "USER": "bob"}, True), {"a": 1})
    assert af.item_absent(t) == "refused"
    mac.fail = "locked"
    assert af.item_absent(t).kind == "locked"


def test_5138_item_functions_refuse_a_shared_target_without_touching_the_item(tmp_path, mac):
    w = _world(tmp_path)
    t = af.Target(w["store"], "work1", {"CLAUDE_CONFIG_DIR": str(w["acc"]), "USER": "alice"})
    assert af.item_write(t, {"a": 1}) == "not_account_local"
    assert af.item_delete(t) == "not_account_local"
    assert af.item_read(t) == "not_account_local"
    assert af.item_absent(t) == "not_account_local"
    assert mac.calls == []


def test_5138_16_read_auth_on_linux_reads_the_file_and_never_runs_security(tmp_path, monkeypatch):
    w = _world(tmp_path)
    monkeypatch.setattr(af, "keeps_in_keychain", lambda: False)
    monkeypatch.setattr(af.keychain, "_run", lambda *a: pytest.fail("Linux で security を打った"))
    body, seen = af.read_auth(_local_of(w), _target(w))
    assert body["claudeAiOauth"]["accessToken"] == ACCESS and isinstance(seen, os.stat_result)
