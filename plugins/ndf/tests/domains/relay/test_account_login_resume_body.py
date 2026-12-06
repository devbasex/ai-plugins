"""確定の実行し直しで途中の項目を読み直す処理（`account_login._resume_body`）の今の振る舞い（I-004 の前に固定する）。

項目が無ければ (None, やり直しの理由)、読めなければ `keychain_failure` の文で止まり、中身が記録と違えば (None, 拒否)、
同じなら (中身, None) を返す。
"""

from __future__ import annotations

import json

import pytest

from ndf.adapters import keychain
from ndf.domains.relay import account_files
from ndf.domains.relay import account_login
from ndf.domains.relay import account_register

BODY = {"claudeAiOauth": {"accessToken": "tok", "refreshToken": "ref"}}
FAILED_KINDS = ("locked", "denied", "duplicate", "unavailable", "timeout", "failed", "too_long")


def _resume(tmp_path, monkeypatch, got, digest=None):
    seen = []

    def read(target):
        seen.append(target)
        return got

    monkeypatch.setattr(account_files, "item_read", read)
    rec = {"pending_digest": account_files.body_digest(BODY) if digest is None else digest}
    result = account_login._resume_body(tmp_path, "work1", {"USER": "u"}, rec)
    return result, seen


def test_resume_body_reads_the_pending_item(tmp_path, monkeypatch):
    (body, why), seen = _resume(tmp_path, monkeypatch, keychain.Result("ok", value=json.dumps(BODY)))
    assert (body, why) == (BODY, None)
    assert len(seen) == 1 and seen[0].pending is True and seen[0].name == "work1"


def test_resume_body_returns_start_over_when_the_item_is_missing(tmp_path, monkeypatch):
    (body, why), _ = _resume(tmp_path, monkeypatch, keychain.Result("not_found"))
    assert body is None
    assert isinstance(why, account_login.LoginError)
    expected = account_login._start_over("work1", "途中の資格情報が無くなっていた")
    assert (why.kind, str(why)) == (expected.kind, str(expected))


@pytest.mark.parametrize(
    "got",
    [keychain.Result(k) for k in FAILED_KINDS] + [keychain.Result("failed", code=3), "refused", "not_account_local"],
    ids=repr,
)
def test_resume_body_raises_the_keychain_failure_when_unreadable(tmp_path, monkeypatch, got):
    expected = account_register.keychain_failure(got, "work1")
    with pytest.raises(account_login.LoginError) as e:
        _resume(tmp_path, monkeypatch, got)
    assert (e.value.kind, str(e.value)) == (expected.kind, str(expected))


def test_resume_body_does_not_add_the_fallback_note_even_if_a_credential_file_exists(tmp_path, monkeypatch):
    """`_read_pending_item` と違い、予備のファイルの有無を文に添えない。"""
    got = keychain.Result("locked")
    with pytest.raises(account_login.LoginError) as e:
        _resume(tmp_path, monkeypatch, got)
    assert str(e.value) == str(account_register.keychain_failure(got, "work1", fallback=False))


@pytest.mark.parametrize("value", ["not json", "[1, 2]", '"text"'])
def test_resume_body_refuses_a_body_that_is_not_an_object(tmp_path, monkeypatch, value):
    (body, why), _ = _resume(tmp_path, monkeypatch, keychain.Result("ok", value=value))
    assert body is None
    assert why.kind == "refused" and "確かめられない" in str(why)


def test_resume_body_refuses_a_body_whose_digest_differs(tmp_path, monkeypatch):
    (body, why), _ = _resume(tmp_path, monkeypatch, keychain.Result("ok", value=json.dumps(BODY)), digest="0" * 64)
    assert body is None
    assert why.kind == "refused" and "別の名前で ndf relay account add" in str(why)
