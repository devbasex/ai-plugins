"""起動の前の用意・書き戻し・使用の届け・保留の更新（`account_dir.py` の U3 の範囲。#3604 #3864）。

設計書の「テスト設計」の 3604:6・3604:7（関数）・3604:12・I10 の行と、詳細設計書の「起動の前の用意」の
「単体テストの観点」の `prepare`・`settle`・`planned_links`・`ready`・登録のコマンドと使用の届けの行を縛る。
値はすべて偽の値で、実のアカウントを使わない。
"""

from __future__ import annotations

import json
import os
import socket
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from ndf import process_start
from ndf.contracts import limits
from ndf.domains.relay import account_choice, account_effective, account_lease
from ndf.domains.relay import account_dir as ad
from ndf.domains.relay import account_files
from ndf.domains.relay import account_register
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay import accounts
from relay_children import _json

ACCESS = "fake-access-value-3604-u3"
REFRESH = "fake-refresh-value-3604-u3"
NEW_ACCESS = "fake-new-access-3604-u3"
NEW_REFRESH = "fake-new-refresh-3604-u3"
# 保留に書く更新の応答（本番の `_refreshed_oauth` と同じく、送れるアクセストークン・リフレッシュトークン・ミリ秒の期限を持つ）
NEW_OAUTH = {"accessToken": NEW_ACCESS, "refreshToken": NEW_REFRESH, "expiresAt": 4_102_444_800_000}
SECRETS = (ACCESS, REFRESH, NEW_ACCESS, NEW_REFRESH, "shared-access-u3", "shared-refresh-u3")


@pytest.fixture(autouse=True)
def iso(tmp_path, monkeypatch):
    """管理の設定の保存先と HOME を一時ディレクトリへ替える（手元と CI の /etc・~ を読まない）。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    etc = tmp_path / "etc" / "claude-code"
    etc.mkdir(parents=True)
    monkeypatch.setattr(account_effective, "MANAGED_FILES", (etc / "managed-settings.json",))
    monkeypatch.setattr(account_effective, "MANAGED_DIR", etc / "managed-settings.d")


def _read(path: Path):
    return json.loads(path.read_text())


def _world(tmp_path: Path, name: str = "work1") -> dict:
    shared = tmp_path / "shared"
    shared.mkdir(exist_ok=True)
    _json(shared / ".claude.json", {"projects": {"/p": {"allowedTools": ["Read"]}}, "mcpServers": {"m": "A"}})
    _json(shared / ".credentials.json", {"claudeAiOauth": {"accessToken": "shared-access-u3", "refreshToken": "shared-refresh-u3"}})
    store = shared / "ndf" / "accounts"
    acc = store / name
    acc.mkdir(parents=True)
    _json(acc / reg.ACCOUNT_FILE, {"name": name, "email": f"{name}@example.com", "needs_relogin": False, "generation": "g1"})
    _json(acc / reg.CRED_FILE, {"claudeAiOauth": {"accessToken": ACCESS, "refreshToken": REFRESH}, "other": 1})
    _json(acc / reg.CONFIG_FILE, {"oauthAccount": {"emailAddress": f"{name}@example.com"}, "userID": "u1"})
    cwd = tmp_path / "work"
    cwd.mkdir(exist_ok=True)
    environ = {"CLAUDE_CONFIG_DIR": str(shared)}
    return {"shared": shared, "store": store, "acc": acc, "cwd": cwd, "environ": environ, "shared_file": shared / ".claude.json"}


def _launch(w: dict) -> ad.Launch:
    return ad.Launch({"CLAUDE_CONFIG_DIR": str(w["acc"])}, w["cwd"], ["claude"])


def _prepare(w: dict, name: str = "work1") -> ad.Prepared:
    return ad.prepare(w["store"], name, w["environ"], _launch(w))


def _leases(w: dict, name: str = "work1") -> dict[str, dict]:
    d = reg.lease_dir(w["store"], name)
    return {p.stem: _read(p) for p in d.glob("*.json")} if d.is_dir() else {}


def _stamp(path: Path) -> tuple:
    return path.read_bytes(), path.stat().st_mtime_ns


def _local(w: dict) -> ad.Local:
    got = ad.check_local(w["store"], w["acc"], w["shared_file"])
    assert not isinstance(got, str), got
    return got


def _target(w: dict) -> ad.account_files.Target:
    return ad.account_files.Target(w["store"], "work1", w["environ"])


def _no_secret(text: str) -> None:
    for s in SECRETS:
        assert s not in text


# ---------------------------------------------------------------- prepare（3604:6・3604:12）


def test_3604_6_prepare_links_syncs_and_writes_a_starting_lease(tmp_path):
    w = _world(tmp_path)
    got = _prepare(w)
    assert got.ok and got.reason is None and got.config_dir == Path(os.path.abspath(w["store"] / "work1"))
    assert got.config_dir.is_absolute() and got.generation == "g1" and got.resolved is not None
    cfg = _read(w["acc"] / reg.CONFIG_FILE)
    assert cfg["projects"] == {"/p": {"allowedTools": ["Read"]}} and cfg["mcpServers"] == {"m": "A"}
    assert cfg["oauthAccount"] == {"emailAddress": "work1@example.com"}
    assert (w["acc"] / "projects").is_symlink() and got.links.projects_shared
    leases = _leases(w)
    assert list(leases) == [got.lease]
    assert leases[got.lease]["state"] == "starting" and leases[got.lease]["generation"] == "g1"
    assert leases[got.lease]["owner"]["pid"] == os.getpid() and leases[got.lease]["child"] is None
    assert ad.in_use(w["store"], "work1")
    # 2 回続けて打っても同じ形（届けは起動ごとに別）
    again = _prepare(w)
    assert again.ok and again.links.added == 0 and again.lease != got.lease and len(_leases(w)) == 2


@pytest.mark.parametrize(
    "reason, relogin",
    [
        ("no_refresh", True),
        ("identity_mismatch", True),
        ("old_config", True),
        ("no_credentials", False),
        ("account_unreadable", False),
    ],
)
def test_prepare_refuses_by_reason_and_marks_only_the_relogin_reasons(tmp_path, reason, relogin):
    w = _world(tmp_path)
    acc = w["acc"]
    if reason == "no_refresh":
        _json(acc / reg.CRED_FILE, {"claudeAiOauth": {"accessToken": ACCESS, "refreshToken": ""}})
    elif reason == "identity_mismatch":
        _json(acc / reg.CONFIG_FILE, {"oauthAccount": {"emailAddress": "someone@example.com"}})
    elif reason == "old_config":
        _json(acc / ".config.json", {"oauthAccount": {"emailAddress": "work1@example.com"}})
    elif reason == "no_credentials":
        (acc / reg.CRED_FILE).unlink()
    else:
        (acc / reg.CONFIG_FILE).write_text("{")
    shared_cred = _stamp(w["shared"] / ".credentials.json")
    got = _prepare(w)
    assert not got.ok and got.reason == reason and got.lease is None and _leases(w) == {}
    assert reg.load(w["store"], "work1").needs_relogin is relogin
    assert _stamp(w["shared"] / ".credentials.json") == shared_cred
    _no_secret(ad.REASONS[reason] + repr(got))


def test_r2_1_prepare_refuses_a_fixed_target_left_by_an_interrupted_relogin(tmp_path, monkeypatch):
    """認証を置き換えた直後に登録し直しが止まると、旧い .claude.json が本人確認を通っても固定先の用意は起動を拒む。"""
    w = _world(tmp_path)
    staging = tmp_path / "staging"
    staging.mkdir()
    _json(staging / reg.CRED_FILE, {"claudeAiOauth": {"accessToken": NEW_ACCESS, "refreshToken": NEW_REFRESH}})
    _json(staging / reg.CONFIG_FILE, {"oauthAccount": {"emailAddress": "other@example.com"}})
    real = os.replace

    def stop_after_credentials(src, dst):
        real(src, dst)
        if Path(dst).name == reg.CRED_FILE:
            raise OSError("中断")

    monkeypatch.setattr(account_register.os, "replace", stop_after_credentials)
    with pytest.raises(OSError):
        account_register.register(w["store"], "work1", staging, reg.Identity("other@example.com", "", ""), 1.0)
    monkeypatch.setattr(account_register.os, "replace", real)
    assert _read(w["acc"] / reg.CRED_FILE)["claudeAiOauth"]["accessToken"] == NEW_ACCESS
    assert _read(w["acc"] / reg.CONFIG_FILE)["oauthAccount"]["emailAddress"] == "work1@example.com"
    got = _prepare(w)
    assert not got.ok and got.reason == "needs_relogin" and got.lease is None and _leases(w) == {}
    _no_secret(ad.REASONS["needs_relogin"] + repr(got))


def test_prepare_with_a_shared_dir_not_made_yet_makes_it_and_syncs(tmp_path):
    """共有の設定ディレクトリがまだ無い親の環境から起動しても、外さずに作ってから同期する。"""
    w = _world(tmp_path)
    fresh = tmp_path / "fresh-shared"
    w["environ"] = {"CLAUDE_CONFIG_DIR": str(fresh)}
    got = _prepare(w)
    assert got.ok and got.reason is None and got.sync is None, got
    assert (fresh / "projects").is_dir() and got.links.projects_shared
    _json(w["acc"] / reg.CONFIG_FILE, {**_read(w["acc"] / reg.CONFIG_FILE), "mcpServers": {"m": "mine"}})
    assert ad.settle(w["store"], "work1", w["environ"], got.generation, got.lease) is None
    assert _read(fresh / ".claude.json")["mcpServers"] == {"m": "mine"}


def test_prepare_refuses_a_real_projects_dir_and_keeps_it(tmp_path):
    w = _world(tmp_path)
    (w["acc"] / "projects").mkdir()
    (w["acc"] / "projects" / "keep.jsonl").write_text("x")
    got = _prepare(w)
    assert not got.ok and got.reason == "projects_not_shared" and _leases(w) == {}
    assert (w["acc"] / "projects" / "keep.jsonl").read_text() == "x"


def test_prepare_of_an_unregistered_name_is_refused(tmp_path):
    w = _world(tmp_path)
    got = _prepare(w, "work9")
    assert not got.ok and got.reason == "not_registered"


def test_3604_12_prepare_and_settle_never_touch_the_shared_credentials_or_show_values(tmp_path):
    w = _world(tmp_path)
    shared_cred = _stamp(w["shared"] / ".credentials.json")
    got = _prepare(w)
    _json(w["acc"] / reg.CONFIG_FILE, {**_read(w["acc"] / reg.CONFIG_FILE), "mcpServers": {"m": "A", "n": "B"}})
    assert ad.settle(w["store"], "work1", w["environ"], got.generation, got.lease) is None
    assert _stamp(w["shared"] / ".credentials.json") == shared_cred
    assert not (w["acc"] / reg.CRED_FILE).is_symlink()
    _no_secret(repr(got))
    for path in (w["acc"] / reg.BASE_FILE, w["shared_file"], w["acc"] / reg.CONFIG_FILE):
        _no_secret(path.read_text())
    for text in ad.REASONS.values():
        _no_secret(text)


# ---------------------------------------------------------------- 保留の更新・認証ファイルの書き込み


def test_prepare_applies_a_pending_refresh_before_checking(tmp_path):
    w = _world(tmp_path)
    ad.write_pending(_local(w), "g1", {"accessToken": ACCESS, "refreshToken": REFRESH}, NEW_OAUTH)
    assert (w["acc"] / reg.PENDING_FILE).is_file()
    got = _prepare(w)
    assert got.ok
    cred = _read(w["acc"] / reg.CRED_FILE)
    assert cred["claudeAiOauth"] == NEW_OAUTH and cred["other"] == 1
    assert not (w["acc"] / reg.PENDING_FILE).exists()


@pytest.mark.parametrize("change", ["generation", "base"])
def test_a_pending_refresh_of_another_generation_or_pair_is_discarded(tmp_path, change):
    w = _world(tmp_path)
    gen, base = (
        ("g0", {"accessToken": ACCESS, "refreshToken": REFRESH})
        if change == "generation"
        else ("g1", {"accessToken": "other-a", "refreshToken": "other-r"})
    )
    ad.write_pending(_local(w), gen, base, NEW_OAUTH)
    before = _stamp(w["acc"] / reg.CRED_FILE)
    assert ad.apply_pending("g1", _local(w), _target(w)) == "none"
    assert _stamp(w["acc"] / reg.CRED_FILE) == before and not (w["acc"] / reg.PENDING_FILE).exists()


@pytest.mark.parametrize(
    "broken",
    [
        {"generation": "../g1"},  # 登録の世代の形でない
        {"base": "not-a-sha256"},  # 検証用の値の形でない
        {"claudeAiOauth": {"accessToken": " ", "refreshToken": NEW_REFRESH, "expiresAt": 1}},  # 送れないアクセストークン
        {"claudeAiOauth": {"accessToken": NEW_ACCESS, "refreshToken": NEW_REFRESH}},  # 期限が無い
        {"claudeAiOauth": {"accessToken": NEW_ACCESS, "expiresAt": 1}},  # リフレッシュトークンが無い
        {"claudeAiOauth": {"accessToken": NEW_ACCESS, "refreshToken": NEW_REFRESH, "expiresAt": 10**400}},  # 期限が浮動小数へ直せない
    ],
)
def test_an_unverifiable_pending_refresh_is_left_and_the_credentials_are_not_used(tmp_path, broken):
    """中身を確かめられない保留は、書き戻しも削除もせずに残し、`stuck` で返す（呼び手は今の認証ファイルで更新しない）。"""
    w = _world(tmp_path)
    body = {"generation": "g1", "base": account_files.pair_hash(ACCESS, REFRESH), "claudeAiOauth": NEW_OAUTH} | broken
    _json(w["acc"] / reg.PENDING_FILE, body)
    before = _stamp(w["acc"] / reg.CRED_FILE)
    assert ad.apply_pending("g1", _local(w), _target(w)) == "stuck"
    assert _stamp(w["acc"] / reg.CRED_FILE) == before and (w["acc"] / reg.PENDING_FILE).is_file()


def test_a_pending_refresh_is_kept_when_the_credentials_have_no_token_pair(tmp_path):
    """認証ファイルにトークンのキーが無ければ検証できないので、保留を残して `stuck` で返す。"""
    w = _world(tmp_path)
    ad.write_pending(_local(w), "g1", {"accessToken": ACCESS, "refreshToken": REFRESH}, NEW_OAUTH)
    _json(w["acc"] / reg.CRED_FILE, {"claudeAiOauth": {"accessToken": ACCESS}, "other": 1})
    assert ad.apply_pending("g1", _local(w), _target(w)) == "stuck"
    assert (w["acc"] / reg.PENDING_FILE).is_file()


def test_a_pending_refresh_is_stuck_when_the_checked_credentials_cannot_be_read(tmp_path):
    """確かめた実体の認証ファイルの中身が読めなければ、待っても検証できないので保留を残して `stuck` で返す。"""
    w = _world(tmp_path)
    ad.write_pending(_local(w), "g1", {"accessToken": ACCESS, "refreshToken": REFRESH}, NEW_OAUTH)
    (w["acc"] / reg.CRED_FILE).write_text("not json", encoding="utf-8")
    assert ad.apply_pending("g1", _local(w), _target(w)) == "stuck"
    assert (w["acc"] / reg.PENDING_FILE).is_file()


def test_a_pending_refresh_is_stuck_when_the_checked_directory_has_no_credentials(tmp_path):
    """確かめた時点で認証ファイルが無ければ、実体の変化と分けて `stuck` で返す（保留は残す）。"""
    w = _world(tmp_path)
    ad.write_pending(_local(w), "g1", {"accessToken": ACCESS, "refreshToken": REFRESH}, NEW_OAUTH)
    (w["acc"] / reg.CRED_FILE).unlink()
    assert ad.apply_pending("g1", _local(w), _target(w)) == "stuck"
    assert (w["acc"] / reg.PENDING_FILE).is_file()


@pytest.mark.skipif(os.geteuid() == 0, reason="root は読めない権限のファイルも読める")
def test_a_pending_refresh_is_stuck_when_the_checked_credentials_cannot_be_opened(tmp_path):
    """確かめた実体の認証ファイルを開けない（読む権限が無い）なら、実体の変化と分けて `stuck` で返す。"""
    w = _world(tmp_path)
    ad.write_pending(_local(w), "g1", {"accessToken": ACCESS, "refreshToken": REFRESH}, NEW_OAUTH)
    (w["acc"] / reg.CRED_FILE).chmod(0)
    try:
        assert ad.apply_pending("g1", _local(w), _target(w)) == "stuck"
    finally:
        (w["acc"] / reg.CRED_FILE).chmod(0o600)


def test_a_pending_refresh_is_kept_when_the_credentials_appear_after_the_check(tmp_path):
    """確かめた時点で無かった認証ファイルが後から現れたら、実体が変わったので今は当てない（`kept`）。"""
    w = _world(tmp_path)
    ad.write_pending(_local(w), "g1", {"accessToken": ACCESS, "refreshToken": REFRESH}, NEW_OAUTH)
    cred = (w["acc"] / reg.CRED_FILE).read_text()
    (w["acc"] / reg.CRED_FILE).unlink()
    local = _local(w)
    (w["acc"] / reg.CRED_FILE).write_text(cred)
    assert ad.apply_pending("g1", local, _target(w)) == "kept"


def test_an_unverifiable_pending_refresh_under_a_replaced_directory_is_kept(tmp_path, monkeypatch):
    """`stuck` のどの経路でも、確かめた後にディレクトリが差し替わっていれば `kept` にする（古い記述子の下の読めなさを根拠にしない）。"""
    w = _world(tmp_path)
    _json(w["acc"] / reg.PENDING_FILE, {"generation": "../g1"})  # 確かめられない保留
    local = _local(w)
    real = account_files._apply

    def swapped(d, generation, fixed, target):
        w["acc"].rename(tmp_path / "moved")
        w["acc"].mkdir()
        return real(d, generation, fixed, target)

    monkeypatch.setattr(account_files, "_apply", swapped)
    assert ad.apply_pending("g1", local, _target(w)) == "kept"


def test_the_refresh_lock_is_released_in_the_directory_it_was_taken_in(tmp_path):
    """更新の排他は取った実体の下で放す。持つ間にパスが差し替わっても、差し替え先で Claude Code が持つ排他を外さない。"""
    w = _world(tmp_path)
    with ad.refresh_lock(w["acc"]) as got:
        assert got
        w["acc"].rename(tmp_path / "moved")
        (w["acc"] / ad.REFRESH_LOCK).mkdir(parents=True)  # 差し替え先で別の更新が持つ排他
    assert (w["acc"] / ad.REFRESH_LOCK).is_dir() and not (tmp_path / "moved" / ad.REFRESH_LOCK).exists()


def test_a_pending_refresh_is_kept_while_the_refresh_lock_is_held(tmp_path):
    w = _world(tmp_path)
    ad.write_pending(_local(w), "g1", {"accessToken": ACCESS, "refreshToken": REFRESH}, NEW_OAUTH)
    local = _local(w)
    with ad.refresh_lock(w["acc"]) as got:
        assert got
        assert ad.apply_pending("g1", local, _target(w)) == "kept"
    assert (w["acc"] / reg.PENDING_FILE).is_file()
    assert _read(w["acc"] / reg.CRED_FILE)["claudeAiOauth"]["accessToken"] == ACCESS
    assert ad.apply_pending("g1", local, _target(w)) == "written"


def test_apply_pending_without_a_pending_file_is_none(tmp_path):
    w = _world(tmp_path)
    assert ad.apply_pending("g1", _local(w), _target(w)) == "none"


def test_refresh_lock_is_taken_without_waiting_and_not_stolen(tmp_path):
    w = _world(tmp_path)
    with ad.refresh_lock(w["acc"]) as first:
        with ad.refresh_lock(w["acc"]) as second:
            assert first and not second
        assert (w["acc"] / ad.REFRESH_LOCK).is_dir()  # 取れなかった側は消さない
    assert not (w["acc"] / ad.REFRESH_LOCK).exists()


def test_prepare_waits_for_a_refresh_lock_only_while_it_may_have_an_owner(tmp_path):
    # オーナーのいない残骸は初回から待たない。マーカーを持つ NDF の更新はマーカーを持つ期間の最長まで待って見送る。マーカーの無い更新でありうる間
    # （取得の排他か生きている届け）は refresh_hold まで待つ
    w = _world(tmp_path)
    store, name, acc = w["store"], "work1", w["acc"]
    go, wait, give_up = account_files.RefreshWait.GO, account_files.RefreshWait.WAIT, account_files.RefreshWait.GIVE_UP
    now = time.monotonic()
    soon = now - 1  # 見つけてから 1 秒
    held = now - account_files.refresh_hold() - 1  # refresh_hold を過ぎた
    assert account_files.refresh_wait(acc, store, name, None) is go  # 更新の排他が無い
    (acc / ad.REFRESH_LOCK).mkdir()
    assert account_files.refresh_wait(acc, store, name, None) is go  # マーカーも取得も届けも無い残骸は、見つけた初回から待たない
    with account_files.ndf_refreshing(store, name) as got:  # NDF の更新が送る前の準備か POST か保存の途中
        assert got and account_files.refresh_wait(acc, store, name, None) is wait
        assert account_files.refresh_wait(acc, store, name, soon) is wait
        assert account_files.refresh_wait(acc, store, name, held) is give_up  # マーカーを持つ期間を過ぎたら、読まずに見送る
    with accounts.fetch_lock(store, name, 0) as got:  # マーカーを持たない取得（マーカーを足す前のバージョンの更新か GET だけ）
        assert got and account_files.refresh_wait(acc, store, name, soon) is wait
        assert account_files.refresh_wait(acc, store, name, held) is go
    with reg.locked(store, name):
        lease = ad.new_lease(store, name, "g1")  # このプロセスがオーナーの生きている届け（claude が更新しうる）
        assert account_files.refresh_wait(acc, store, name, soon) is wait
        assert account_files.refresh_wait(acc, store, name, held) is go
    ad.drop_lease(store, name, lease)
    with reg.locked(store, name):
        assert account_files.refresh_wait(acc, store, name, soon) is go


def test_prepare_skips_the_candidate_without_reading_auth_when_an_ndf_refresh_is_stuck(tmp_path, monkeypatch):
    w = _world(tmp_path)
    (w["acc"] / ad.REFRESH_LOCK).mkdir()
    monkeypatch.setattr(account_files, "refresh_wait", lambda *a: account_files.RefreshWait.GIVE_UP)
    monkeypatch.setattr(ad, "_prepare_locked", lambda *a: pytest.fail("認証ファイルを読んではいけない"))
    got = _prepare(w)
    assert not got.ok and got.reason == "refresh_busy" and _leases(w) == {}


def test_prepare_bounds_the_registry_lock_wait_by_the_refresh_deadline(tmp_path, monkeypatch):
    # 更新を待ち始めた後は、登録の排他の待ちを期限までの残りにし、取れなければ読まずに見送る
    w = _world(tmp_path)
    waits = []
    real = reg.locked
    states = iter([account_files.RefreshWait.WAIT])

    @contextmanager
    def locked(store, name, wait=None):
        waits.append(wait)
        if len(waits) > 1:
            raise reg.AccountLockTimeout("取れない")
        with real(store, name, wait) as x:
            yield x

    monkeypatch.setattr(reg, "locked", locked)
    monkeypatch.setattr(account_files, "refresh_wait", lambda *a: next(states))
    monkeypatch.setattr(ad.time, "sleep", lambda s: None)
    monkeypatch.setattr(ad, "_prepare_locked", lambda *a: pytest.fail("認証ファイルを読んではいけない"))
    got = _prepare(w)
    assert not got.ok and got.reason == "refresh_busy"
    assert waits[0] is None and 0 < waits[1] <= account_files.refresh_hold()


def test_any_live_lease_stops_at_the_first_live_one_and_keeps_leftovers(tmp_path):
    # 待つかの判定は最初の生きている届けで打ち切り、残骸を消さない（消すのは起動の前の用意の live_leases）
    w = _world(tmp_path)
    store, name = w["store"], "work1"
    d = reg.lease_dir(store, name)
    d.mkdir(parents=True, exist_ok=True)
    _json(d / "dead.json", {"generation": "g1", "state": "running", "owner": {"pid": 1, "start": 0.0}, "child": None})
    with reg.locked(store, name):
        assert not reg.any_live_lease(store, name)
        assert (d / "dead.json").exists()
        ad.new_lease(store, name, "g1")
        assert reg.any_live_lease(store, name)


def test_replace_auth_keeps_a_file_written_after_the_read(tmp_path):
    w = _world(tmp_path)
    local = _local(w)
    body, seen = ad.read_auth(local, _target(w))
    assert body["claudeAiOauth"]["accessToken"] == ACCESS
    assert ad.replace_auth(local, _target(w), seen, NEW_OAUTH, body)
    assert _read(w["acc"] / reg.CRED_FILE) == {"claudeAiOauth": NEW_OAUTH, "other": 1}
    local = _local(w)
    body, seen = ad.read_auth(local, _target(w))
    with open(w["acc"] / reg.CRED_FILE, "w") as f:  # 読んだ後に利用者が書いた
        f.write(json.dumps({"claudeAiOauth": {"accessToken": "fake-user", "refreshToken": "fake-user-r"}}))
    assert not ad.replace_auth(local, _target(w), seen, {"accessToken": "x", "refreshToken": "y"}, body)
    assert _read(w["acc"] / reg.CRED_FILE)["claudeAiOauth"]["accessToken"] == "fake-user"
    assert sorted(p.name for p in w["acc"].iterdir() if p.name.endswith(".tmp")) == []


def test_a_replaced_account_dir_is_not_read_or_written(tmp_path):
    w = _world(tmp_path)
    local = _local(w)
    os.rename(w["acc"], tmp_path / "moved")
    other = tmp_path / "other"
    other.mkdir()
    w["acc"].symlink_to(other)
    assert ad.pin_dir(local) == "not_account_local" and ad.read_auth(local, _target(w)) == "not_account_local"
    ad.write_pending(local, "g1", {"accessToken": ACCESS, "refreshToken": REFRESH}, NEW_OAUTH)
    assert list(other.iterdir()) == [] and not (tmp_path / "moved" / reg.PENDING_FILE).exists()


# ---------------------------------------------------------------- ready


def test_ready_passes_a_first_account_without_projects_and_writes_nothing(tmp_path):
    w = _world(tmp_path)
    before = sorted((p.name, p.stat().st_mtime_ns) for p in w["acc"].iterdir())
    got = ad.ready(w["store"], "work1", w["environ"], _launch(w))
    assert got.name == "work1" and got.reason is None
    assert sorted((p.name, p.stat().st_mtime_ns) for p in w["acc"].iterdir()) == before
    for item in (reg.ACCOUNT_FILE, reg.CRED_FILE, reg.CONFIG_FILE, "projects", "settings.json"):
        assert any(k.startswith(str(w["acc"] / item)) for k in got.stamps), item


def test_ready_refuses_a_real_projects_dir_and_an_api_key_helper_in_the_account_settings(tmp_path):
    w = _world(tmp_path)
    (w["acc"] / "projects").mkdir()
    assert ad.ready(w["store"], "work1", w["environ"], _launch(w)).reason == "projects_not_shared"
    (w["acc"] / "projects").rmdir()
    _json(w["acc"] / "settings.json", {"apiKeyHelper": "echo fake-helper"})
    got = ad.ready(w["store"], "work1", w["environ"], _launch(w))
    assert got.reason == "auth_overridden" and str(w["acc"] / "settings.json") in got.stamps
    _no_secret(repr(got))
    assert "fake-helper" not in repr(got)


def test_ready_keeps_the_stamps_of_a_failed_check(tmp_path):
    w = _world(tmp_path)
    (w["acc"] / reg.CRED_FILE).unlink()
    got = ad.ready(w["store"], "work1", w["environ"], _launch(w))
    assert got.reason == "no_credentials" and got.stamps[str(w["acc"] / reg.CRED_FILE)] is None


# ---------------------------------------------------------------- settle（3604:7）


def test_3604_7_settle_moves_account_changes_to_the_shared_side_and_drops_the_lease(tmp_path):
    w = _world(tmp_path)
    got = _prepare(w)
    cfg = w["acc"] / reg.CONFIG_FILE
    _json(cfg, {**_read(cfg), "mcpServers": {"m": "A", "added": "by-child"}})
    assert ad.settle(w["store"], "work1", w["environ"], got.generation, got.lease) is None
    assert _read(w["shared_file"])["mcpServers"] == {"m": "A", "added": "by-child"}
    assert _leases(w) == {} and not ad.in_use(w["store"], "work1")


def test_settle_without_changes_does_not_write(tmp_path):
    w = _world(tmp_path)
    got = _prepare(w)
    before = _stamp(w["shared_file"])
    assert ad.settle(w["store"], "work1", w["environ"], got.generation, got.lease) is None
    assert _stamp(w["shared_file"]) == before


def test_settle_of_an_old_generation_does_not_write_back(tmp_path):
    w = _world(tmp_path)
    got = _prepare(w)
    _json(w["acc"] / reg.ACCOUNT_FILE, {**_read(w["acc"] / reg.ACCOUNT_FILE), "generation": "g2"})
    cfg = w["acc"] / reg.CONFIG_FILE
    _json(cfg, {**_read(cfg), "mcpServers": {"m": "changed"}})
    before = _stamp(w["shared_file"])
    assert ad.settle(w["store"], "work1", w["environ"], got.generation, got.lease) == "reregistered"
    assert _stamp(w["shared_file"]) == before and _leases(w) == {}


def _swap_after_prepare(kind: str, w: dict, tmp_path: Path) -> None:
    cfg = w["acc"] / reg.CONFIG_FILE
    if kind == "account-to-shared":
        cfg.unlink()
        cfg.symlink_to(w["shared_file"])
    elif kind == "account-hardlink":
        other = _json(tmp_path / "work2-config.json", _read(cfg))
        cfg.unlink()
        os.link(other, cfg)
    elif kind == "shared-hardlink":
        w["shared_file"].unlink()
        os.link(cfg, w["shared_file"])
    elif kind == "legacy":
        _json(w["acc"] / ".config.json", _read(cfg))
    else:
        _json(w["acc"] / "x.json", {"oauthAccount": {"emailAddress": "someone@example.com"}, "mcpServers": {"m": "z"}})
        os.rename(w["acc"] / "x.json", cfg)


@pytest.mark.parametrize(
    "kind, reason",
    [
        ("account-to-shared", "not_account_local"),
        ("account-hardlink", "not_account_local"),
        ("shared-hardlink", "not_account_local"),
        ("legacy", "old_config"),
        ("identity", "identity_mismatch"),
    ],
)
def test_settle_after_a_swap_does_not_write_back_and_drops_the_lease(tmp_path, kind, reason):
    w = _world(tmp_path)
    got = _prepare(w)
    _swap_after_prepare(kind, w, tmp_path)
    watched = [w["shared_file"], w["acc"] / reg.CONFIG_FILE]
    before = [_stamp(p) for p in watched]
    environ = {"NDF_SHARED_CONFIG_DIR": str(w["shared"])}
    assert ad.settle(w["store"], "work1", environ, got.generation, got.lease) == reason
    assert [_stamp(p) for p in watched] == before and _leases(w) == {}


# ---------------------------------------------------------------- 使用の届け（I10）


def _put_lease(w: dict, owner: dict, child, state: str = "running", lease: str = "l1") -> Path:
    d = reg.lease_dir(w["store"], "work1")
    d.mkdir(parents=True, exist_ok=True)
    return _json(d / f"{lease}.json", {"generation": "g1", "state": state, "owner": owner, "child": child})


def _me() -> dict:
    return {"pid": os.getpid(), "start": process_start.recorded_start(os.getpid())}


def _dead() -> dict:
    return {"pid": os.getpid(), "start": 1.0}  # pid は生きているが開始時刻が違う（使い回された pid）


def test_i10_a_lease_is_alive_while_its_owner_or_child_runs(tmp_path):
    w = _world(tmp_path)
    p = _put_lease(w, _me(), None, state="starting")
    assert ad.in_use(w["store"], "work1")
    _put_lease(w, _dead(), _me())  # ラッパーだけが終わり、claude が残っている
    assert ad.in_use(w["store"], "work1")
    _put_lease(w, _dead(), _dead())
    assert not ad.in_use(w["store"], "work1") and not p.exists()  # 残骸は消して進む
    _put_lease(w, _dead(), None, state="starting")
    assert not ad.in_use(w["store"], "work1")


def test_i10_registering_or_removing_stops_while_a_lease_lives(tmp_path):
    w = _world(tmp_path)
    _put_lease(w, _me(), None, state="starting")
    staging = tmp_path / "staging"
    _json(staging / reg.CRED_FILE, {})
    before = sorted((p.name, p.read_bytes()) for p in w["acc"].iterdir() if p.is_file())
    with pytest.raises(reg.AccountInUse, match="動いているレーン"):
        account_register.register(w["store"], "work1", staging, reg.Identity("work1@example.com", "", ""), 1.0)
    with pytest.raises(reg.AccountInUse):
        reg.remove_account(w["store"], "work1", lambda: True)
    assert sorted((p.name, p.read_bytes()) for p in w["acc"].iterdir() if p.is_file()) == before
    _put_lease(w, _dead(), _me())
    with pytest.raises(reg.AccountInUse, match=f"pid {os.getpid()}"):
        reg.remove_account(w["store"], "work1", lambda: True)


def test_i10_a_lease_without_a_start_time_is_not_alive(tmp_path):
    w = _world(tmp_path)
    _put_lease(w, {"pid": os.getpid(), "start": None}, {"pid": os.getpid(), "start": None})
    assert not ad.in_use(w["store"], "work1")


def test_attach_refuses_a_child_whose_start_time_is_unknown(tmp_path, monkeypatch):
    w = _world(tmp_path)
    got = _prepare(w)
    monkeypatch.setattr(process_start, "recorded_start", lambda pid: None)
    assert ad.attach(w["store"], "work1", got.lease, os.getpid()) == "child_unknown"
    assert _leases(w)[got.lease]["child"] is None


def _busy_lock(monkeypatch) -> None:
    """登録の排他を待ちきれないようにする。"""

    def busy(*a, **kw):
        raise reg.AccountLockTimeout("待ちきれない")

    monkeypatch.setattr(reg, "locked", busy)


def test_settle_and_release_drop_the_lease_even_when_the_lock_times_out(tmp_path, monkeypatch):
    w = _world(tmp_path)
    first, second = _prepare(w), _prepare(w)
    with monkeypatch.context() as m:
        _busy_lock(m)
        assert ad.settle(w["store"], "work1", w["environ"], first.generation, first.lease) == "lock_timeout"
        ad.release(w["store"], "work1", second.lease)
    assert _leases(w) == {}


def test_prepare_without_a_pending_file_checks_the_entity_once(tmp_path, monkeypatch):
    w = _world(tmp_path)
    calls: list[int] = []
    real = ad.check_local
    monkeypatch.setattr(ad, "check_local", lambda *a: calls.append(1) or real(*a))
    assert _prepare(w).ok and len(calls) == 1


def test_attach_marks_the_lease_running_and_release_drops_it(tmp_path):
    w = _world(tmp_path)
    got = _prepare(w)
    assert ad.attach(w["store"], "work1", got.lease, os.getpid()) is None
    row = _leases(w)[got.lease]
    assert row["state"] == "running" and row["child"]["pid"] == os.getpid()
    ad.release(w["store"], "work1", got.lease)
    assert _leases(w) == {}
    assert ad.attach(w["store"], "work1", got.lease, os.getpid()) == "lease_lost"


def test_acquire_checks_the_config_dir_and_the_generation(tmp_path):
    w = _world(tmp_path)
    lease = ad.acquire(w["store"], "work1", w["acc"], "g1")
    assert _leases(w)[lease]["state"] == "starting"
    with pytest.raises(reg.AccountError, match="config_mismatch"):
        ad.acquire(w["store"], "work1", w["shared"], "g1")
    with pytest.raises(reg.AccountError, match="reregistered"):
        ad.acquire(w["store"], "work1", w["acc"], "g0")
    with pytest.raises(reg.AccountError):
        ad.acquire(w["store"], "work9", w["store"] / "work9", "g1")
    assert list(_leases(w)) == [lease]


def test_r3_1_acquire_refuses_an_old_generation_left_by_an_interrupted_relogin(tmp_path):
    """登録し直しが認証の置き換えの直後に止まり世代が旧いままでも、`needs_relogin` が立っていれば届けを作らずに拒む。"""
    w = _world(tmp_path)
    reg.mark_relogin(w["store"], "work1")
    with pytest.raises(reg.AccountError, match="needs_relogin"):
        ad.acquire(w["store"], "work1", w["acc"], "g1")
    assert _leases(w) == {}


def test_5933_busy_counts_the_live_leases_by_their_launch_kind(tmp_path):
    # #5933: 同時に動いている起動（生きている使用の届け）を種類ごとの見込みの量で数え、選ぶときに残りから先に引く
    store = tmp_path / "store"
    ad.new_lease(store, "work1", "g1")  # 中継の会話（種類を省けば会話）
    ad.new_lease(store, "work1", "g1", account_lease.CALL)  # ndf run の呼び出し
    got = account_choice.busy(store, ["work1", "work2"])
    talk, call = account_choice.need(account_lease.TALK), account_choice.need(account_lease.CALL)
    assert sorted(got["work1"]) == sorted([talk, call]) and got["work2"] == []
    assert call.five < talk.five and call.seven < talk.seven  # 呼び出しは会話より小さい見込み


# ---------------------------------------------------------------- 登録簿を共有する別のホスト（コンテナ）の届け（#6029）


def _put_remote(w: dict, who: dict, age: float, lease: str = "l1") -> Path:
    """別のホストの、最後の更新から `age` 秒たった届け。"""
    d = reg.lease_dir(w["store"], "work1")
    d.mkdir(parents=True, exist_ok=True)
    p = _json(d / f"{lease}.json", {"generation": "g1", "state": "running", "host": "other-host", "owner": who, "child": None})
    at = time.time() - age
    os.utime(p, (at, at))
    return p


def test_6029_a_lease_of_another_host_is_alive_until_its_limit(tmp_path):
    w = _world(tmp_path)
    limit = limits.seconds("relay.lease")
    p = _put_remote(w, _dead(), limit - 60)  # ここから見える PID は別のプロセスに当たる
    assert ad.in_use(w["store"], "work1") and p.exists()
    with pytest.raises(reg.AccountInUse, match="other-host"):
        reg.remove_account(w["store"], "work1", lambda: True)
    _put_remote(w, _dead(), limit + 60)  # 落ちたコンテナの届け
    assert not ad.in_use(w["store"], "work1") and not p.exists()


def test_6029_the_same_pid_on_another_host_is_not_taken_as_ours(tmp_path):
    w = _world(tmp_path)
    p = _put_remote(w, _me(), limits.seconds("relay.lease") + 60)  # PID も開始時刻もこのプロセスと同じ
    assert not ad.in_use(w["store"], "work1") and not p.exists()


def test_6029_the_owner_records_its_host_and_renews_the_lease_until_it_is_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr(account_lease.limits, "value", lambda name, key: 0.01)
    store = tmp_path / "store"
    lease = ad.new_lease(store, "work1", "g1")
    p = reg.lease_dir(store, "work1") / f"{lease}.json"
    assert _read(p)["host"] == socket.gethostname()
    os.utime(p, (1.0, 1.0))
    end = time.monotonic() + 10
    while p.stat().st_mtime < 2 and time.monotonic() < end:
        time.sleep(0.01)
    assert p.stat().st_mtime > 2
    ad.drop_lease(store, "work1", lease)
    time.sleep(0.05)
    assert not p.exists()  # 更新は消した届けを作り直さない
