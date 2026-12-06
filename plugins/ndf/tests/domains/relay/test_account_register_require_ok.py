"""Keychain の結果が失敗かの判定と、失敗を `LoginError` にして投げる処理の今の振る舞い（I-001 の前に固定する）。

判定は「文字列（保存先の拒否）か、`kind` が ok でない」。投げる例外は `keychain_failure` の文と同じ。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf.adapters import keychain
from ndf.domains.relay import account_files
from ndf.domains.relay import account_login
from ndf.domains.relay import account_register
from ndf.domains.relay import account_registry as reg

FAILED_KINDS = ("locked", "denied", "not_found", "duplicate", "unavailable", "timeout", "failed", "too_long")


def _require_ok():
    """公開名へ移っても同じテストで確かめる（I-001 で `_require_ok` を `require_ok` へまとめる）。"""
    return getattr(account_register, "require_ok", None) or account_register._require_ok


def _failures():
    return [keychain.Result(k) for k in FAILED_KINDS] + [keychain.Result("failed", code=3), "refused", "not_account_local"]


def test_require_ok_passes_an_ok_result():
    assert _require_ok()(keychain.Result("ok", value="x"), "work1") is None


@pytest.mark.parametrize("got", _failures(), ids=repr)
def test_require_ok_raises_the_keychain_failure_for_every_non_ok(got):
    expected = account_register.keychain_failure(got, "work1")
    with pytest.raises(account_register.LoginError) as e:
        _require_ok()(got, "work1")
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
            _require_ok()(got, "work1")
        assert e.value.kind == kind
        assert part in str(e.value)
        assert "ndf relay account add" in str(e.value)
        assert "account remove" not in str(e.value)


def test_require_ok_uses_the_given_name_in_the_retry():
    with pytest.raises(account_register.LoginError) as e:
        _require_ok()(keychain.Result("locked"), "other9")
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
    """account_login の同じ判定: 失敗は `fallback`（予備のファイルの有無）を添えた文になる。"""
    monkeypatch.setattr(account_files, "item_read", lambda target: got)
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    if has_file:
        (config_dir / reg.CRED_FILE).write_text("{}")
    expected = account_register.keychain_failure(got, "work1", fallback=has_file)
    with pytest.raises(account_register.LoginError) as e:
        account_login._read_pending_item(tmp_path, "work1", config_dir, {})
    assert (e.value.kind, str(e.value)) == (expected.kind, str(expected))


def test_read_pending_item_returns_the_body_on_ok(tmp_path, monkeypatch):
    body = {"claudeAiOauth": {"accessToken": "t"}}
    monkeypatch.setattr(account_files, "item_read", lambda target: keychain.Result("ok", value=json.dumps(body)))
    assert account_login._read_pending_item(tmp_path, "work1", tmp_path, {}) == body
