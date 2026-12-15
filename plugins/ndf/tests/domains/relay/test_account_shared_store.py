"""登録簿を共有する 2 つのホスト（コンテナ）が同時に起動と token の更新をしても、登録簿が壊れない（#6029 #6146）。"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import relay_shared_store
from ndf.domains.relay import account_dir as ad
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay import shared_lock, signals
from relay_usage_world import ACCESS, NEW_ACCESS, NEW_REFRESH, NOW, REFRESH, _Api, _auth, _Clock, _fetch, _oauth, _set_auth, _usage_world


def _two_hosts(root, *options):
    """2 つのホストが期限切れの token から同時に始めた結果の、サーバーの状態。"""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "HOME": str(root)}
    script = [sys.executable, relay_shared_store.__file__, str(root), "20"]
    hosts = [subprocess.Popen([*script, host, *options], env=env, stdout=subprocess.PIPE, text=True) for host in ("box-a", "box-b")]
    outs = [p.communicate(timeout=90)[0] for p in hosts]
    assert [p.returncode for p in hosts] == [0, 0]
    assert [(got["started"], got["refused"]) for got in map(json.loads, outs)] == [(20, []), (20, [])]
    return relay_shared_store.check(root)


def test_6029_two_hosts_sharing_the_registry_start_and_refresh_without_breaking_it(tmp_path):
    relay_shared_store.make(tmp_path)
    assert _two_hosts(tmp_path)["posts"] > 0


def test_6146_a_host_and_a_container_refresh_at_once_without_flock_between_them(tmp_path):
    relay_shared_store.make(tmp_path, in_file=True)
    assert _two_hosts(tmp_path, "no-flock")["posts"] > 0


def test_6146_a_container_whose_token_expired_at_the_same_time_waits_for_the_refresh_of_the_host(tmp_path, monkeypatch):
    w = _usage_world(tmp_path, monkeypatch)
    _set_auth(w, _oauth(ACCESS, REFRESH, NOW - 10))
    (w["acc"] / shared_lock.FILE_MARK).touch()
    monkeypatch.setattr(ad.account_files, "keeps_in_keychain", lambda: True)  # 更新を始めるのは macOS のホスト
    seen = []

    def in_container(act):
        with monkeypatch.context() as box:
            box.setattr(reg, "FileLock", reg.FileLock)  # `split_flock` の差し替えを抜けるときに戻す
            box.setattr(signals, "held", signals.held)
            box.setattr(ad.account_files, "keeps_in_keychain", lambda: False)
            relay_shared_store.split_flock("container")
            return act()

    def during_post():
        in_container(lambda: _fetch(w, api, _Clock(), force=True))
        seen.append(in_container(lambda: ad.account_files.refresh_wait(w["acc"], w["store"], "work2", None)))

    api = _Api(on_post=during_post)
    _fetch(w, api, _Clock(), force=True)
    assert [post["refresh_token"] for post in api.posts] == [REFRESH]  # 同じ更新のトークンを 2 回送らない
    assert seen == [ad.account_files.RefreshWait.WAIT]  # コンテナの claude の起動も、更新が終わるまで待つ
    assert _auth(w)["claudeAiOauth"]["refreshToken"] == NEW_REFRESH
    in_container(lambda: _fetch(w, api, _Clock(), force=True))
    assert len(api.posts) == 1 and api.gets[-1] == f"Bearer {NEW_ACCESS}"  # 終わった後は、新しい組を共有して使う
