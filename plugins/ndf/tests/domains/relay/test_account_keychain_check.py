"""起動の前の確かめが保存先の関数で資格情報を読むこと・macOS のスタンプと読み直し（#5138 の Task 8。5138:9・5138:10）。"""

from __future__ import annotations

import json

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
    return ad.check_account(w["store"], reg.load(w["store"], "work1"), w["shared"], w["shared_file"], launch, _target(w))


@pytest.fixture
def mac(monkeypatch):
    """macOS へ切り替え、項目を 1 つだけ持つ偽の Keychain を使う。既定の Keychain のパスは引けておらず、引く時期でもないものとし、
    `security` を起動しない（パスを使うテストだけが上書きする）。"""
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
    monkeypatch.setattr(keychain, "default_keychain_path", lambda seconds, retry_after: None)
    monkeypatch.setattr(keychain, "known_default_keychain_path", lambda: None)
    monkeypatch.setattr(keychain, "claim_default_lookup", lambda retry_after: False)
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
    monkeypatch.setattr(ad.keychain, "known_default_keychain_path", lambda: kc)
    assert ad.credential_stamps(w["acc"]) == {str(kc): ad.stat_stamp(kc)}


def test_5138_10_credential_stamps_is_empty_when_the_default_keychain_is_unknown(tmp_path, mac):
    w = _world(tmp_path)
    assert ad.credential_stamps(w["acc"]) == {}


def _reader(w: dict) -> li.Reader:
    return li.Reader(w["store"], w["shared"] / "state", _env(w), w["cwd"], ["claude"])


def test_5138_10_probe_reads_again_after_the_recheck_interval_on_macos(tmp_path, mac, monkeypatch):
    w = _world(tmp_path)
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


def test_5138_10_unlock_during_a_timed_out_read_returns_within_the_recheck_interval(tmp_path, mac, monkeypatch):
    w = _world(tmp_path)
    clock = {"t": 1000.0}
    monkeypatch.setattr(li.time, "monotonic", lambda: clock["t"])
    fake = af.keychain.read

    def slow(config_dir, environ, seconds):
        clock["t"] += 10  # 打ち切りまで待つ
        return fake(config_dir, environ, seconds)

    monkeypatch.setattr(af.keychain, "read", slow)
    mac["fail"] = "timeout"
    reader = _reader(w)
    acc = reg.load(w["store"], "work1")
    first = reader._probe(acc, None)
    assert first.result == "keychain_unavailable"
    mac["fail"] = None  # 待ちの間にロックが解除された
    clock["t"] = 1000.0 + 60  # 読み始めから 60 秒
    assert reader._probe(acc, first).result is None


class _Lazy:
    """待たない偽の future。受け取るときに本体を打つ。"""

    def __init__(self, events: list, label: str, fn, args):
        self.events, self.label, self.fn, self.args = events, label, fn, args

    def result(self):
        self.events.append(("result", self.label))
        return self.fn(*self.args)


class _Recorder:
    """待たない偽の executor。作成・投入・終わりを記録する。"""

    def __init__(self, events: list, **kwargs):
        self.events = events
        events.append(("create", kwargs["max_workers"]))

    def submit(self, fn, *args):
        label = args[0].name if args else fn.__name__
        self.events.append(("submit", label))
        return _Lazy(self.events, label, fn, args)

    def shutdown(self, wait):
        self.events.append(("shutdown", wait))


def _recording(reader: li.Reader) -> list:
    events: list = []
    reader.executor = lambda **kwargs: _Recorder(events, **kwargs)
    return events


def _two(tmp_path) -> tuple[dict, dict]:
    w = _world(tmp_path)
    _world(tmp_path, "work2")
    return w, {n: reg.load(w["store"], n) for n in ("work1", "work2")}


def test_5138_10_candidates_on_macos_are_all_submitted_before_any_result(tmp_path, mac):
    w, accs = _two(tmp_path)
    reader = _reader(w)
    events = _recording(reader)
    collect = reader._start_probes(accs)
    assert events == [("create", 2), ("submit", "work1"), ("submit", "work2"), ("shutdown", False)]
    got = collect()
    assert set(got) == {"work1", "work2"} and events[4:] == [("result", "work1"), ("result", "work2")]


def test_5138_10_cached_candidates_create_no_executor(tmp_path, mac, monkeypatch):
    w, accs = _two(tmp_path)
    monkeypatch.setattr(li.time, "monotonic", lambda: 1000.0)
    reader = _reader(w)
    events = _recording(reader)
    reader.inputs.launch = {n: li.LaunchCache({}, None, at=1000.0) for n in accs}
    got = reader._start_probes(accs)()
    assert events == [] and mac["reads"] == 0 and got == reader.inputs.launch


def test_5138_10_default_keychain_lookup_gets_its_own_worker_first_and_is_not_awaited(tmp_path, mac, monkeypatch):
    w, accs = _two(tmp_path)
    monkeypatch.setattr(keychain, "claim_default_lookup", lambda retry_after: True)
    reader = _reader(w)
    events = _recording(reader)
    got = reader._start_probes(accs)()
    assert events[:2] == [("create", 3), ("submit", "look_up_keychain_path")]
    assert ("result", "look_up_keychain_path") not in events
    assert set(got) == {"work1", "work2"} and mac["reads"] == 2


def test_5138_10_no_candidates_means_no_default_keychain_lookup(tmp_path, mac, monkeypatch):
    def no_claim(retry_after):
        raise AssertionError("候補が無いのに既定の Keychain のパスを引こうとした")

    monkeypatch.setattr(keychain, "claim_default_lookup", no_claim)
    w = _world(tmp_path)
    reader = _reader(w)
    events = _recording(reader)
    assert reader._start_probes({})() == {} and events == []


def test_5138_10_a_judgment_made_before_the_path_was_known_is_kept_until_the_recheck_interval(tmp_path, mac, monkeypatch):
    kc = tmp_path / "login.keychain-db"
    kc.write_text("x", encoding="utf-8")
    clock = {"t": 1000.0}
    monkeypatch.setattr(li.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(keychain, "known_default_keychain_path", lambda: kc)  # 判定の後にパスが引けた
    old = li.LaunchCache({}, None, at=1000.0)
    clock["t"] += 59
    assert li._still_valid(old)  # 60 秒以内は security を打たずに使う
    clock["t"] += 1
    assert not li._still_valid(old)


def test_5138_10_probes_are_capped_and_the_lookup_has_its_own_worker(tmp_path, mac, monkeypatch):
    w = _world(tmp_path)
    accs = {"work1": reg.load(w["store"], "work1")}
    for i in range(2, li.PROBE_WORKERS + 3):
        _world(tmp_path, f"work{i}")
        accs[f"work{i}"] = reg.load(w["store"], f"work{i}")
    monkeypatch.setattr(keychain, "claim_default_lookup", lambda retry_after: True)
    reader = _reader(w)
    events = _recording(reader)
    reader._start_probes(accs)
    assert events[:2] == [("create", li.PROBE_WORKERS + 1), ("submit", "look_up_keychain_path")]


def test_5138_10_a_path_found_during_the_round_is_used_from_the_next_judgment(tmp_path, mac, monkeypatch):
    kc = tmp_path / "login.keychain-db"
    kc.write_text("x", encoding="utf-8")
    known = {"path": None}
    monkeypatch.setattr(keychain, "known_default_keychain_path", lambda: known["path"])
    monkeypatch.setattr(keychain, "claim_default_lookup", lambda retry_after: True)
    w, accs = _two(tmp_path)
    reader = _reader(w)
    _recording(reader)
    collect = reader._start_probes(accs)
    known["path"] = kc  # 見回りの途中で、候補の判定より先にパスが引けた
    got = collect()
    assert all(str(kc) not in c.stamps for c in got.values())  # どの候補もこの見回りでは使わない
    reader.inputs.launch = {}
    again = reader._start_probes(accs)()
    assert all(str(kc) in c.stamps for c in again.values())  # 次の判定から使う


def test_5138_10_default_keychain_lookup_is_claimed_once_until_it_ends(monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(keychain.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(keychain, "_run", lambda args, stdin, seconds: keychain.Result("failed", code=1))
    keychain.reset_default_keychain_path()
    try:
        assert keychain.claim_default_lookup(60)
        assert not keychain.claim_default_lookup(60)  # 引いている途中は投入し直さない
        assert keychain.default_keychain_path(10, 60) is None
        assert not keychain.claim_default_lookup(60)  # 失敗から 60 秒の間は引かない
        clock["t"] += 60
        assert keychain.claim_default_lookup(60)
    finally:
        keychain.reset_default_keychain_path()


def test_5138_10_probe_does_not_look_up_the_default_keychain(tmp_path, mac, monkeypatch):
    def no_security(seconds, retry_after):
        raise AssertionError("判定の中で既定の Keychain のパスを引いた")

    monkeypatch.setattr(keychain, "default_keychain_path", no_security)
    w = _world(tmp_path)
    assert ad.credential_stamps(w["acc"]) == {}
    assert not isinstance(_check(w), str)


def test_5138_10_relogin_expiry_is_read_again_after_the_recheck_interval_on_macos(tmp_path, mac, monkeypatch):
    """再登録の判定に使う期限も、macOS では起動の前の確かめと同じ間隔で Keychain の項目から読み直す（項目だけの更新を拾う）。"""
    w = _world(tmp_path)
    clock = {"t": 1000.0}
    monkeypatch.setattr(li.time, "monotonic", lambda: clock["t"])
    reader = _reader(w)
    reader.registered(0.0)
    reads = mac["reads"]
    clock["t"] += 59
    reader.registered(0.0)
    assert mac["reads"] == reads  # 60 秒以内は使い回す
    clock["t"] += 2
    reader.registered(0.0)
    assert mac["reads"] > reads  # 過ぎたら読み直す


def test_5138_10_relogin_expiry_is_read_again_when_the_default_keychain_changes(tmp_path, mac, monkeypatch):
    w = _world(tmp_path)
    kc = tmp_path / "login.keychain-db"
    kc.write_text("x", encoding="utf-8")
    monkeypatch.setattr(ad.keychain, "known_default_keychain_path", lambda: kc)
    monkeypatch.setattr(li.time, "monotonic", lambda: 1000.0)
    reader = _reader(w)
    reader.registered(0.0)
    reads = mac["reads"]
    kc.write_text("changed", encoding="utf-8")  # 大きさが変わり、スタンプが変わる
    reader.registered(0.0)
    assert mac["reads"] > reads


def test_5138_10_start_notes_and_candidates_share_one_relogin_judgment(tmp_path, mac, monkeypatch):
    """起動の知らせ（`Reader.registered`）の後の候補の作成は、同じ判定を使い、項目を読み直さない。"""
    w = _world(tmp_path)
    monkeypatch.setattr(li.time, "monotonic", lambda: 1000.0)
    reader = _reader(w)
    noted = reader.registered(0.0)
    reads = mac["reads"]
    got = reader.read(0.0, True)
    assert got.registered == tuple(noted) and got.candidates() == ["work1"] and mac["reads"] == reads


def test_5138_10_one_keychain_read_gives_both_the_expiry_and_the_launch_judgment(tmp_path, mac, monkeypatch):
    """macOS で両方のキャッシュが切れた見回りでも、Keychain の項目はアカウント 1 つにつき 1 回だけ読む。"""
    w = _world(tmp_path)
    clock = {"t": 1000.0}
    monkeypatch.setattr(li.time, "monotonic", lambda: clock["t"])
    reader = _reader(w)
    reader.read(0.0, True)
    clock["t"] += 61
    reads = mac["reads"]
    assert reader.read(0.0, True).candidates() == ["work1"]
    assert mac["reads"] == reads + 1


def test_5138_10_an_expired_refresh_token_in_the_item_is_judged_from_the_launch_read(tmp_path, mac, monkeypatch):
    """期限を過ぎたリフレッシュトークンの項目は、起動の確かめと同じ読み取りで再登録が必要と判定され、候補に入らない。"""
    w = _world(tmp_path)
    monkeypatch.setattr(li.time, "monotonic", lambda: 1000.0)
    mac["item"] = json.dumps({"claudeAiOauth": {"accessToken": ACCESS, "refreshToken": REFRESH, "refreshTokenExpiresAt": 5000}})
    reader = _reader(w)
    got = reader.read(10.0, True)
    assert got.candidates() == [] and reader.registered(10.0)["work1"].needs_relogin
    assert mac["reads"] == 1


def test_5138_10_a_held_account_with_a_pending_file_is_not_read_until_the_hold_ends(tmp_path, mac, monkeypatch):
    """外した間で保留のファイルがある登録は、期限も起動の先も必要が無いので項目を読まない。外した間が終われば確かめる。"""
    w = _world(tmp_path)
    (w["acc"] / reg.PENDING_FILE).write_text("{}", encoding="utf-8")
    monkeypatch.setattr(li.time, "monotonic", lambda: 1000.0)
    reader = _reader(w)
    held = {"work1": 10.0**18}
    monkeypatch.setattr(reader, "_held_until", lambda generations, now: dict(held))
    reader.registered(0.0)
    assert reader.read(0.0, True).candidates() == [] and mac["reads"] == 0
    held.clear()
    reader.read(0.0, True)
    assert mac["reads"] >= 1


def test_5138_10_one_round_uses_one_reading_of_the_hold(tmp_path, mac, monkeypatch):
    """見回りの途中で外した間が解かれても、確かめていない名前を候補に入れず、次の見回りで確かめて候補に戻す。"""
    w = _world(tmp_path)
    (w["acc"] / reg.PENDING_FILE).write_text("{}", encoding="utf-8")
    monkeypatch.setattr(li.time, "monotonic", lambda: 1000.0)
    reader = _reader(w)
    calls = []

    def held_until(generations, now):
        calls.append(now)
        return {"work1": 10.0**18} if len(calls) == 1 else {}  # 1 回目の読みの後に `account use` が解いた

    monkeypatch.setattr(reader, "_held_until", held_until)
    got = reader.read(0.0, True)
    assert got.names == () and got.candidates() == []  # 最後の読み直しは外すだけで、確かめていない名前を足さない
    assert reader.read(0.0, True).candidates() == ["work1"]


def test_5138_10_a_hold_set_by_another_wrapper_during_the_round_removes_the_candidate(tmp_path, mac, monkeypatch):
    """確かめの間に別のラッパーが外した名前は、その見回りの候補から外し、子を止める直前の確かめ（`recheck`）も通さない。"""
    w = _world(tmp_path)
    monkeypatch.setattr(li.time, "monotonic", lambda: 1000.0)
    reader = _reader(w)
    held: dict = {}
    calls = []

    def held_until(generations, now):
        calls.append(now)
        return dict(held) if len(calls) > 1 else {}

    held["work1"] = 10.0**18  # 1 回目の読みの後に、別のラッパーが認証の失敗で外した
    monkeypatch.setattr(reader, "_held_until", held_until)
    assert reader.read(0.0, True).candidates() == []
    assert reader.recheck("work1") == "unusable"


def test_5138_10_a_hold_set_while_recheck_reads_the_keychain_is_not_passed(tmp_path, mac, monkeypatch):
    """子を止める直前の確かめ（`recheck`）が Keychain を読む間に、別のラッパーが外した名前は、読み取りが成功しても通さない。"""
    w = _world(tmp_path)
    monkeypatch.setattr(li.time, "monotonic", lambda: 1000.0)
    reader = _reader(w)
    held: dict = {}
    monkeypatch.setattr(reader, "_held_until", lambda generations, now: dict(held))
    assert reader.read(0.0, True).candidates() == ["work1"]
    fake = af.keychain.read

    def read_then_held(config_dir, environ, seconds):
        held["work1"] = 10.0**18  # 読んでいる間に、別のラッパーが認証の失敗で外した
        return fake(config_dir, environ, seconds)

    monkeypatch.setattr(af.keychain, "read", read_then_held)
    assert reader.recheck("work1") == "unusable"
