"""起動の前の確かめが保存先の関数で資格情報を読むこと・macOS のスタンプと読み直し（#5138 の Task 8。5138:9・5138:10）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf.adapters import keychain
from ndf.domains.relay import account_dir as ad
from ndf.domains.relay import account_files as af
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay import launch_inputs as li
from relay_account_world import ACCESS, REFRESH, _world


def _env(w: dict) -> dict[str, str]:
    return {"CLAUDE_CONFIG_DIR": str(w["shared"]), "USER": "alice"}


def _target(w: dict) -> af.Target:
    return af.Target(w["store"], "work1", _env(w))


def _check(w: dict):
    launch = ad.Launch({}, w["cwd"], ["claude"])
    return ad.check_account(w["store"], w["acc"], reg.load(w["store"], "work1"), w["shared"], w["shared_file"], launch, _target(w))


@pytest.fixture
def mac(monkeypatch):
    """macOS へ切り替え、項目を 1 つだけ持つ偽の Keychain を使う。"""
    state = {"item": json.dumps({"claudeAiOauth": {"accessToken": ACCESS, "refreshToken": REFRESH}}), "fail": None, "reads": 0}

    def read(config_dir, environ, seconds):
        state["reads"] += 1
        if state["fail"]:
            return keychain.Result(state["fail"])
        if state["item"] is None:
            return keychain.Result("not_found", code=44)
        return keychain.Result("ok", value=state["item"])

    monkeypatch.setattr(af, "keeps_in_keychain", lambda: True)
    monkeypatch.setattr(af.keychain, "read", read)
    return state


def test_5138_9_check_account_on_linux_reads_the_credentials_file(tmp_path, monkeypatch):
    monkeypatch.setattr(af, "keeps_in_keychain", lambda: False)
    w = _world(tmp_path)
    assert not isinstance(_check(w), str)
    (w["acc"] / reg.CRED_FILE).write_text("{}", encoding="utf-8")
    assert _check(w) == "no_credentials"


def test_5138_9_check_account_on_macos_reads_the_keychain_item_not_the_file(tmp_path, mac):
    w = _world(tmp_path)
    (w["acc"] / reg.CRED_FILE).unlink()  # ファイルは見ない
    assert not isinstance(_check(w), str)
    mac["item"] = json.dumps({"claudeAiOauth": {"accessToken": ACCESS}})
    assert _check(w) == "no_refresh"
    mac["item"] = None
    assert _check(w) == "no_credentials"
    mac["fail"] = "timeout"
    assert _check(w) == "keychain_unavailable"


def test_5138_10_credential_stamps_is_the_credentials_file_on_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(af, "keeps_in_keychain", lambda: False)
    w = _world(tmp_path)
    cred = w["acc"] / reg.CRED_FILE
    assert ad.credential_stamps(w["acc"]) == {str(cred): ad.stat_stamp(cred)}


def test_5138_10_credential_stamps_is_the_default_keychain_file_on_macos(tmp_path, mac, monkeypatch):
    w = _world(tmp_path)
    kc = tmp_path / "login.keychain-db"
    kc.write_text("x", encoding="utf-8")
    monkeypatch.setattr(ad.keychain, "default_keychain_path", lambda seconds, retry_after: kc)
    assert ad.credential_stamps(w["acc"]) == {str(kc): ad.stat_stamp(kc)}


def test_5138_10_credential_stamps_is_empty_when_the_default_keychain_is_unknown(tmp_path, mac, monkeypatch):
    w = _world(tmp_path)
    monkeypatch.setattr(ad.keychain, "default_keychain_path", lambda seconds, retry_after: None)
    assert ad.credential_stamps(w["acc"]) == {}


def _reader(w: dict) -> li.Reader:
    return li.Reader(w["store"], w["shared"] / "state", _env(w), w["cwd"], ["claude"])


def test_5138_10_probe_reads_again_after_the_recheck_interval_on_macos(tmp_path, mac, monkeypatch):
    w = _world(tmp_path)
    monkeypatch.setattr(ad.keychain, "default_keychain_path", lambda seconds, retry_after: None)
    clock = {"t": 1000.0}
    monkeypatch.setattr(li.time, "monotonic", lambda: clock["t"])
    reader = _reader(w)
    acc = reg.load(w["store"], "work1")
    first = reader._probe(acc, None)
    reads = mac["reads"]
    clock["t"] += 59
    assert reader._probe(acc, first) is first and mac["reads"] == reads  # 60 秒以内は使い回す
    clock["t"] += 2
    again = reader._probe(acc, first)
    assert again is not first and mac["reads"] > reads  # 過ぎたら読み直す


def test_5138_10_recheck_never_due_on_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(af, "keeps_in_keychain", lambda: False)
    old = li.LaunchCache({}, None, at=0.0)
    assert not li._recheck_due(old)
