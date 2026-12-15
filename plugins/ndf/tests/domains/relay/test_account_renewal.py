"""ファイルに置くアカウントのトークンを、claude が自分で更新するより前に NDF が更新する（#6146）。"""

from __future__ import annotations

import stat
import time
from pathlib import Path

import httpx
import pytest
import relay_shared_store
from ndf.adapters import claude_usage
from ndf.domains.relay import account_choice, account_renewal, accounts, plan_claude, shared_lock, signals
from ndf.domains.relay import account_dir as ad
from ndf.domains.relay import account_registry as reg
from relay_usage_world import (
    ACCESS,
    NEW_ACCESS,
    NEW_REFRESH,
    NOW,
    OTHER_ACCESS,
    OTHER_REFRESH,
    REFRESH,
    _Api,
    _auth,
    _Clock,
    _fetch,
    _oauth,
    _set_auth,
    _usage_world,
)

EARLY, LATE = 1500, 300  # claude が自分で更新を始めるより前の残りと、始めうる残り（秒）
LONG = {"access_token": NEW_ACCESS, "expires_in": 28800, "refresh_token": NEW_REFRESH}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """macOS のホストで、ファイルへ移したアカウントを使って claude が動いている。"""
    w = _usage_world(tmp_path, monkeypatch)
    (w["acc"] / shared_lock.FILE_MARK).touch()
    monkeypatch.setattr(ad.account_files, "keeps_in_keychain", lambda: True)
    with reg.locked(w["store"], "work2"):
        ad.new_lease(w["store"], "work2", "g2")
    return w


def _keep(w, api):
    options = accounts.FetchOptions(httpx.MockTransport(api), _Clock())
    return account_renewal.keep_fresh(accounts.FetchTarget(w["store"], "work2", "g2"), accounts.FetchGate(), options)


def test_6146_the_token_is_renewed_in_the_file_before_the_running_claude_would_do_it(world):
    _set_auth(world, _oauth(ACCESS, REFRESH, NOW + EARLY))
    api = _Api(token=[(200, LONG)])
    assert _keep(world, api) is None
    assert _auth(world)["claudeAiOauth"]["refreshToken"] == NEW_REFRESH
    assert _auth(world)["mcpOAuth"] == {"server": {"kept": True}}  # ほかの欄を失わない
    assert stat.S_IMODE(world["auth"].stat().st_mode) == 0o600
    assert _keep(world, api) is None and len(api.posts) == 1  # 期限が延びた後は更新しない


def test_6146_the_usage_fetch_also_renews_a_moved_account_early(world):
    _set_auth(world, _oauth(ACCESS, REFRESH, NOW + EARLY))
    api = _Api(token=[(200, LONG)])
    _fetch(world, api, _Clock(), force=True)
    assert len(api.posts) == 1 and api.gets == [f"Bearer {NEW_ACCESS}"]


def test_6146_an_account_that_was_not_moved_is_left_to_the_running_claude(world, monkeypatch):
    (world["acc"] / shared_lock.FILE_MARK).unlink()
    monkeypatch.setattr(ad.account_files, "keeps_in_keychain", lambda: False)
    _set_auth(world, _oauth(ACCESS, REFRESH, NOW - 10))
    api = _Api()
    assert _keep(world, api) is None
    _fetch(world, api, _Clock(), force=True)
    assert api.posts == [] and _auth(world)["claudeAiOauth"]["refreshToken"] == REFRESH


def test_6146_the_container_does_not_renew_again_while_the_host_is_renewing(world, monkeypatch):
    _set_auth(world, _oauth(ACCESS, REFRESH, NOW + EARLY))
    seen = []

    def in_container():
        with monkeypatch.context() as box:
            box.setattr(reg, "FileLock", reg.FileLock)  # `split_flock` の差し替えを抜けるときに戻す
            box.setattr(signals, "held", signals.held)
            box.setattr(ad.account_files, "keeps_in_keychain", lambda: False)
            relay_shared_store.split_flock("container")
            return _keep(world, api)

    api = _Api(token=[(200, LONG)], on_post=lambda: seen.append(in_container()))
    assert _keep(world, api) is None
    assert seen == [None]  # 余裕のあるうちに譲るのは失敗でない
    assert [post["refresh_token"] for post in api.posts] == [REFRESH]
    assert in_container() is None and len(api.posts) == 1
    assert _auth(world)["claudeAiOauth"]["refreshToken"] == NEW_REFRESH


@pytest.mark.parametrize("answer", [(200, LONG), (400, {"error": "invalid_grant"})])
def test_6146_a_login_written_during_the_renewal_is_not_overwritten(world, answer):
    _set_auth(world, _oauth(ACCESS, REFRESH, NOW + EARLY))
    newer = _oauth(OTHER_ACCESS, OTHER_REFRESH, NOW + 28800)
    assert _keep(world, _Api(token=[answer], on_post=lambda: _set_auth(world, newer))) is None
    assert _auth(world)["claudeAiOauth"] == newer
    assert not reg.load(world["store"], "work2").needs_relogin


@pytest.mark.parametrize(
    "answer, code", [((500, {}), "refresh_error"), ((200, {}), "refresh_error"), ((400, {"error": "invalid_grant"}), "refresh_rejected")]
)
def test_6146_a_failed_renewal_keeps_the_file_and_gives_the_reason(world, answer, code):
    _set_auth(world, _oauth(ACCESS, REFRESH, NOW + EARLY))
    before = world["auth"].read_bytes()
    trouble = _keep(world, _Api(token=[answer]))
    assert world["auth"].read_bytes() == before
    assert trouble == account_renewal.Trouble(code, False)  # まだ期限に余裕があるので起動は止めない
    assert trouble.why("work2") == ad.REASONS[code].format(name="work2")
    assert not (world["acc"] / ad.REFRESH_LOCK).exists()


def test_6146_a_renewal_held_by_another_host_is_reported_only_when_the_end_is_near(world):
    (world["acc"] / ad.REFRESH_LOCK).mkdir()
    _set_auth(world, _oauth(ACCESS, REFRESH, NOW + EARLY))
    assert _keep(world, _Api()) is None
    _set_auth(world, _oauth(ACCESS, REFRESH, NOW + LATE))
    assert _keep(world, _Api()) == account_renewal.Trouble("refresh_stale", True)


def test_6146_a_file_taken_back_to_the_keychain_is_reported_with_the_way_back(world):
    world["auth"].unlink()
    trouble = _keep(world, _Api())
    assert trouble == account_renewal.Trouble("file_gone", True) and "to-file work2" in trouble.why("work2")


def _launch(w):
    args = account_choice.LaunchArgs(Path(w["shared"]), ["claude"])
    return account_choice.target_env({"CLAUDE_CONFIG_DIR": str(w["shared"])}, "work2", w["store"], w["state"], args)


@pytest.mark.parametrize("mac, left, refused", [(True, LATE, True), (True, EARLY, False), (False, LATE, False)])
def test_6146_claude_is_not_started_on_macos_when_it_would_renew_the_token_itself(world, monkeypatch, mac, left, refused):
    monkeypatch.setattr(ad.account_files, "keeps_in_keychain", lambda: mac)
    monkeypatch.setattr(claude_usage, "refresh_oauth", lambda *args: ("error", None))
    _set_auth(world, _oauth(ACCESS, REFRESH, time.time() + left))
    got = _launch(world)
    assert got == "refresh_error" if refused else got.prepared.ok


def test_6146_the_token_is_renewed_before_claude_starts(world, monkeypatch):
    new = _oauth(NEW_ACCESS, NEW_REFRESH, time.time() + 28800)
    monkeypatch.setattr(claude_usage, "refresh_oauth", lambda *args: ("ok", new))
    _set_auth(world, _oauth(ACCESS, REFRESH, time.time() - 10))
    assert _launch(world).prepared.ok
    assert _auth(world)["claudeAiOauth"] == new


def test_6146_a_claude_run_by_ndf_is_refused_with_the_reason(world, monkeypatch):
    monkeypatch.setattr(claude_usage, "refresh_oauth", lambda *args: ("error", None))
    _set_auth(world, _oauth(ACCESS, REFRESH, time.time() + LATE))
    env = {
        "NDF_CLAUDE_ACCOUNT": "work2",
        "NDF_ACCOUNT_GENERATION": "g2",
        "NDF_ACCOUNTS_DIR": str(world["store"]),
        "NDF_SHARED_CONFIG_DIR": str(world["shared"]),
        "CLAUDE_CONFIG_DIR": str(world["acc"]),
    }
    got = plan_claude.begin(["claude", "-p"], env, Path(world["shared"]), False)
    assert ad.REASONS["refresh_error"] in got.detail
