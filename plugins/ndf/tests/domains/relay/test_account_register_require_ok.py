"""Keychain の結果が失敗かの判定と、失敗を `LoginError` にして投げる処理の今の振る舞い（I-001 の前に固定する）。

判定は「文字列（保存先の拒否）か、`kind` が ok でない」。投げる例外は `keychain_failure` の文と同じ。
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest

from ndf.adapters import keychain
from ndf.contracts import limits
from ndf.domains.relay import account_files
from ndf.domains.relay import account_login
from ndf.domains.relay import account_register
from ndf.domains.relay import account_registry as reg

FAILED_KINDS = ("locked", "denied", "not_found", "duplicate", "unavailable", "timeout", "failed", "too_long")


@pytest.fixture(autouse=True)
def _logged_in(monkeypatch):
    """claude はログインした（項目が無いのは claude が Keychain に書かなかったため。#6224 のコードが通らない経路と分ける）。"""
    monkeypatch.setattr(account_login, "_claude", lambda: "claude")
    monkeypatch.setattr(account_login, "_identity", lambda claude, config_dir, environ: reg.Identity("a@example.com", "o1", "Org"))


def _failures():
    return [keychain.Result(k) for k in FAILED_KINDS] + [keychain.Result("failed", code=3), "refused", "not_account_local"]


def test_require_ok_passes_an_ok_result():
    assert account_register.require_ok(keychain.Result("ok", value="x"), "work1") is None


@pytest.mark.parametrize("got", _failures(), ids=repr)
def test_require_ok_raises_the_keychain_failure_for_every_non_ok(got):
    expected = account_register.keychain_failure(got, "work1")
    with pytest.raises(account_register.LoginError) as e:
        account_register.require_ok(got, "work1")
    assert (e.value.kind, str(e.value)) == (expected.kind, str(expected))


def test_require_ok_maps_kinds_to_the_decision_8_reasons():
    """主な種類の原因と文（add の案内・remove ではない）。"""
    cases = {
        keychain.Result("locked"): ("precondition", "Keychain がロックされている"),
        keychain.Result("denied"): ("refused", "Keychain の利用を許可されなかった"),
        keychain.Result("not_found"): ("refused", "Keychain に置かなかった。"),
        keychain.Result("duplicate"): ("precondition", "終了コード 不明"),
        keychain.Result("failed", code=7): ("precondition", "終了コード 7"),
        "refused": ("refused", "専用のディレクトリでない"),
    }
    for got, (kind, part) in cases.items():
        with pytest.raises(account_register.LoginError) as e:
            account_register.require_ok(got, "work1")
        assert e.value.kind == kind
        assert part in str(e.value)
        assert "ndf relay account add" in str(e.value)
        assert "account remove" not in str(e.value)


def test_require_ok_uses_the_given_name_in_the_retry():
    with pytest.raises(account_register.LoginError) as e:
        account_register.require_ok(keychain.Result("locked"), "other9")
    assert "ndf relay account add other9 をやり直す" in str(e.value)


# --- 呼び手ごとの振る舞い（同じ判定を使う箇所） ---


def _target(tmp_path: Path, pending: bool = False) -> account_files.Target:
    return account_files.Target(tmp_path, "work1", {}, pending)


@pytest.mark.parametrize(
    "got, expected",
    [(keychain.Result("not_found"), False), (keychain.Result("ok"), True)],
)
def test_final_written_reads_missing_as_false_and_ok_as_true(tmp_path, monkeypatch, got, expected):
    monkeypatch.setattr(account_files, "item_marked", lambda target, mark: got)
    assert account_register.final_written(_target(tmp_path), {"generation": "g1"}) is expected


@pytest.mark.parametrize("got", [keychain.Result("locked"), keychain.Result("duplicate"), "refused"], ids=repr)
def test_final_written_raises_when_the_mark_cannot_be_checked(tmp_path, monkeypatch, got):
    monkeypatch.setattr(account_files, "item_marked", lambda target, mark: got)
    expected = account_register.keychain_failure(got, "work1")
    with pytest.raises(account_register.LoginError) as e:
        account_register.final_written(_target(tmp_path), {"generation": "g1"})
    assert str(e.value) == str(expected)


def _pending_config(tmp_path: Path) -> None:
    reg.child_config_dir(tmp_path, "work1", pending=True).mkdir(parents=True)


@pytest.mark.parametrize("got", [keychain.Result("locked"), keychain.Result("timeout"), "refused"], ids=repr)
def test_delete_own_pending_raises_when_the_item_cannot_be_read(tmp_path, monkeypatch, got):
    _pending_config(tmp_path)
    monkeypatch.setattr(account_files, "item_read", lambda target: got)
    monkeypatch.setattr(account_files, "item_delete", lambda *a, **k: pytest.fail("読めない項目を消さない"))
    expected = account_register.keychain_failure(got, "work1")
    with pytest.raises(account_register.LoginError) as e:
        account_register.delete_own_pending(tmp_path, "work1", {}, {"pending_digest": "d"})
    assert str(e.value) == str(expected)


def test_delete_own_pending_skips_a_missing_item(tmp_path, monkeypatch):
    _pending_config(tmp_path)
    monkeypatch.setattr(account_files, "item_read", lambda target: keychain.Result("not_found"))
    monkeypatch.setattr(account_files, "item_delete", lambda *a, **k: pytest.fail("無い項目を消さない"))
    assert account_register.delete_own_pending(tmp_path, "work1", {}, {"pending_digest": "d"}) is None


@pytest.mark.parametrize("deleted, raises", [(keychain.Result("ok"), False), (keychain.Result("denied"), True), ("refused", True)])
def test_delete_own_pending_requires_the_delete_to_succeed(tmp_path, monkeypatch, deleted, raises):
    _pending_config(tmp_path)
    body = {"claudeAiOauth": {"accessToken": "t"}}
    monkeypatch.setattr(account_files, "item_read", lambda target: keychain.Result("ok", value=json.dumps(body)))
    monkeypatch.setattr(account_files, "item_delete", lambda *a, **k: deleted)
    rec = {"pending_digest": account_files.body_digest(body)}
    if raises:
        with pytest.raises(account_register.LoginError) as e:
            account_register.delete_own_pending(tmp_path, "work1", {}, rec)
        assert str(e.value) == str(account_register.keychain_failure(deleted, "work1"))
    else:
        assert account_register.delete_own_pending(tmp_path, "work1", {}, rec) is None


@pytest.mark.parametrize("got", [keychain.Result("locked"), keychain.Result("not_found"), "refused"], ids=repr)
@pytest.mark.parametrize("has_file", [False, True])
def test_read_pending_item_raises_with_the_fallback_hint(tmp_path, monkeypatch, got, has_file):
    """account_login の同じ判定: 失敗は `fallback`（予備のファイルの有無）を添えた文になる（ロックは確かめられない）。"""
    monkeypatch.setattr(account_files, "item_read", lambda target: got)
    monkeypatch.setattr(account_files, "keychain_locked", lambda: None)
    expected = account_register.keychain_failure(got, "work1", fallback=has_file)
    err = _read_error(tmp_path, _config_with_fallback(tmp_path, has_file))
    assert (err.kind, str(err)) == (expected.kind, str(expected))


def test_read_pending_item_returns_the_body_on_ok(tmp_path, monkeypatch):
    body = {"claudeAiOauth": {"accessToken": "t"}}
    monkeypatch.setattr(account_files, "item_read", lambda target: keychain.Result("ok", value=json.dumps(body)))
    assert account_login._read_pending_item(tmp_path, "work1", tmp_path, {}) == body


# --- 項目が無く予備のファイルがあるときの Keychain のロック（#5331 の決定 3・4） ---

LOCKED_FILE = Path("/Users/u/Library/Keychains/my login.keychain-db")


def _config_with_fallback(tmp_path: Path, has_file: bool = True) -> Path:
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    if has_file:
        (config_dir / reg.CRED_FILE).write_text("{}")
    return config_dir


def _read_error(tmp_path: Path, config_dir: Path) -> account_register.LoginError:
    with pytest.raises(account_register.LoginError) as e:
        account_login._read_pending_item(tmp_path, "work1", config_dir, {})
    return e.value


def test_5331_5_a_locked_default_keychain_names_its_path_in_the_unlock_guidance(tmp_path, monkeypatch):
    """条件 5: 項目が無く予備のファイルがあり、既定の Keychain がロックなら、そのパスを付けた解除を案内し、更新を案内しない。"""
    monkeypatch.setattr(account_files, "item_read", lambda target: keychain.Result("not_found"))
    monkeypatch.setattr(account_files, "keychain_locked", lambda: LOCKED_FILE)
    err = _read_error(tmp_path, _config_with_fallback(tmp_path))
    text = str(err)
    quoted = shlex.quote(str(LOCKED_FILE))
    assert err.kind == "precondition"
    assert f"security unlock-keychain {quoted} で解除してから ndf relay account add work1 をやり直す" in text
    assert f"Keychain（{quoted}）がロックされている（SSH のセッションでは自動で解除されない）" in text
    assert "claude を更新して" not in text
    assert str(err) == str(account_register.keychain_failure(keychain.Result("locked"), "work1", keychain_file=LOCKED_FILE))


def test_5331_6_an_unlocked_keychain_keeps_the_current_text(tmp_path, monkeypatch):
    """条件 6 (1): ロックでなければ（`keychain_locked` が None）、今と同じ「claude が Keychain に書けなかった」の文。"""
    monkeypatch.setattr(account_files, "item_read", lambda target: keychain.Result("not_found"))
    monkeypatch.setattr(account_files, "keychain_locked", lambda: None)
    err = _read_error(tmp_path, _config_with_fallback(tmp_path))
    expected = account_register.keychain_failure(keychain.Result("not_found"), "work1", fallback=True)
    assert (err.kind, str(err)) == (expected.kind, str(expected))
    assert "claude を更新してから" in str(err) and "unlock-keychain" not in str(err)


@pytest.mark.parametrize("got", [keychain.Result("not_found"), keychain.Result("locked")], ids=repr)
def test_5331_6_without_the_fallback_file_the_lock_is_not_checked(tmp_path, monkeypatch, got):
    """条件 6 (2): 予備のファイルが無ければロックを確かめず（`security` を打たず）、文は今と同じ。"""
    monkeypatch.setattr(account_files, "item_read", lambda target: got)
    monkeypatch.setattr(account_files, "keychain_locked", lambda: pytest.fail("予備のファイルが無いのにロックを確かめた"))
    err = _read_error(tmp_path, _config_with_fallback(tmp_path, has_file=False))
    expected = account_register.keychain_failure(got, "work1", fallback=False)
    assert (err.kind, str(err)) == (expected.kind, str(expected))


@pytest.mark.parametrize("remove", [False, True])
def test_5331_6_a_direct_lock_does_not_name_the_default_keychain(tmp_path, monkeypatch, remove):
    """条件 6: 項目の操作が直接ロックを返したら、解除する Keychain を断定せず、ファイルを指す解除と一覧の手段を案内する。"""
    monkeypatch.setattr(account_files, "item_read", lambda target: keychain.Result("locked"))
    monkeypatch.setattr(account_files, "keychain_locked", lambda: pytest.fail("直接ロックを返した経路ではロックを確かめない"))
    err = account_register.keychain_failure(keychain.Result("locked"), "work1", remove=remove)
    text = str(err)
    verb = "remove" if remove else "add"
    assert err.kind == "precondition"
    assert text.startswith("Keychain がロックされている（SSH のセッションでは自動で解除されない）。")
    assert f"security unlock-keychain <Keychain のファイル> で解除してから ndf relay account {verb} work1 をやり直す" in text
    assert "security list-keychains" in text
    assert str(_read_error(tmp_path, _config_with_fallback(tmp_path))) == str(
        account_register.keychain_failure(keychain.Result("locked"), "work1", fallback=True)
    )


# --- keychain_locked（既定の Keychain のパスを引き、show-keychain-info で確かめる） ---


class _Clock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _lock_fakes(monkeypatch, path, info_kind="locked", path_takes=0.0):
    """`default_keychain_path` と `keychain_info` を差し替える。パスを引くと時計が `path_takes` 秒進む。"""
    clock = _Clock()
    calls: dict[str, list] = {"path": [], "info": []}
    monkeypatch.setattr(account_files.time, "monotonic", clock)

    def default_path(seconds, retry_after):
        calls["path"].append((seconds, retry_after))
        clock.now += path_takes
        return path

    def info(p, seconds):
        calls["info"].append((p, seconds))
        return keychain.Result(info_kind, code=36 if info_kind == "locked" else None)

    monkeypatch.setattr(account_files.keychain, "default_keychain_path", default_path)
    monkeypatch.setattr(account_files.keychain, "keychain_info", info)
    return calls


def test_5331_7_keychain_locked_returns_the_path_and_shares_the_wait(monkeypatch):
    """条件 5・7: ロックならそのパス。パスを引くのに `relay.keychain` の秒を、`show-keychain-info` には残りの秒を渡す。

    診断は利用者の操作を待たないので、許可の画面へ応答する待ち（`prompt_seconds()`）より短い。"""
    calls = _lock_fakes(monkeypatch, LOCKED_FILE, path_takes=3.0)
    assert account_files.keychain_locked() == LOCKED_FILE
    total = limits.seconds(account_files.QUIET_LIMIT)
    assert total < account_files.prompt_seconds()
    assert calls["path"] == [(total, limits.seconds("relay.keychain-recheck"))]
    assert calls["info"] == [(LOCKED_FILE, pytest.approx(total - 3.0))]


@pytest.mark.parametrize("kind", ["ok", "unavailable", "timeout", "failed", "denied"])
def test_5331_7_keychain_locked_is_none_unless_show_keychain_info_says_locked(monkeypatch, kind):
    """条件 6・7: 0・起動できない・時間切れ・36 でも 0 でもない終了コードなら None（文は今と同じになる）。"""
    calls = _lock_fakes(monkeypatch, LOCKED_FILE, info_kind=kind)
    assert account_files.keychain_locked() is None
    assert len(calls["info"]) == 1


def test_5331_7_keychain_locked_is_none_when_the_default_path_is_unknown(monkeypatch):
    """条件 7: 既定の Keychain のパスを引けなければ `show-keychain-info` を打たずに None。"""
    calls = _lock_fakes(monkeypatch, None)
    assert account_files.keychain_locked() is None
    assert calls["info"] == []


@pytest.mark.parametrize("extra", [0.0, 1.0])
def test_5331_7_keychain_locked_is_none_when_the_lookup_used_up_the_wait(monkeypatch, extra):
    """条件 7: パスを引くのに `relay.keychain` の秒を使い切ったら `show-keychain-info` を打たずに None。"""
    calls = _lock_fakes(monkeypatch, LOCKED_FILE, path_takes=limits.seconds(account_files.QUIET_LIMIT) + extra)
    assert account_files.keychain_locked() is None
    assert calls["info"] == []
