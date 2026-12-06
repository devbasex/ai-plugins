"""新しく作る項目が無いことの確かめ（`require_absent`）の今の振る舞い（I-006 の前に固定する）。

`item_absent` が `ok` なら通す。同じ名前の項目がある（`"refused"`）なら専用の文（`item_exists_failure`）、それ以外の失敗は
`keychain_failure` の文で `LoginError` を投げる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ndf.adapters import keychain
from ndf.domains.relay import account_files
from ndf.domains.relay import account_login
from ndf.domains.relay import account_register

FAILED_KINDS = ("locked", "denied", "not_found", "duplicate", "unavailable", "timeout", "failed", "too_long")


def _target(tmp_path: Path, name: str = "work1") -> account_files.Target:
    return account_files.Target(tmp_path, name, {})


def _absent(monkeypatch, got, seen=None):
    def fake(target):
        if seen is not None:
            seen.append(target)
        return got

    monkeypatch.setattr(account_files, "item_absent", fake)


def test_require_absent_passes_when_the_item_is_absent(tmp_path, monkeypatch):
    seen: list = []
    _absent(monkeypatch, keychain.Result("ok"), seen)
    target = _target(tmp_path)
    assert account_register.require_absent(target, "work1") is None
    assert seen == [target]


def test_require_absent_raises_the_dedicated_failure_for_an_existing_item(tmp_path, monkeypatch):
    _absent(monkeypatch, "refused")
    expected = account_register.item_exists_failure("work1")
    with pytest.raises(account_register.LoginError) as e:
        account_register.require_absent(_target(tmp_path), "work1")
    assert (e.value.kind, str(e.value)) == (expected.kind, str(expected))
    assert e.value.kind == "refused"
    assert "既にあり" in str(e.value)
    # 専用の文は keychain_failure の「専用のディレクトリでない」とは別
    assert str(e.value) != str(account_register.keychain_failure("refused", "work1"))


@pytest.mark.parametrize(
    "got",
    [keychain.Result(k) for k in FAILED_KINDS] + [keychain.Result("failed", code=3), "not_account_local"],
    ids=repr,
)
def test_require_absent_raises_the_keychain_failure_for_other_failures(tmp_path, monkeypatch, got):
    _absent(monkeypatch, got)
    expected = account_register.keychain_failure(got, "work1")
    with pytest.raises(account_register.LoginError) as e:
        account_register.require_absent(_target(tmp_path), "work1")
    assert (e.value.kind, str(e.value)) == (expected.kind, str(expected))


def test_require_absent_uses_the_given_name_in_the_retry(tmp_path, monkeypatch):
    _absent(monkeypatch, keychain.Result("locked"))
    with pytest.raises(account_register.LoginError) as e:
        account_register.require_absent(_target(tmp_path, "work1"), "other9")
    assert "ndf relay account add other9 をやり直す" in str(e.value)


def test_account_login_uses_the_same_require_absent():
    """account_login は同じ関数を import して使う（I19 の確かめを 1 か所に持つ）。"""
    assert account_login.require_absent is account_register.require_absent
