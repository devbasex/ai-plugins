"""登録簿を共有する 2 つのホスト（コンテナ）が同時に起動と token の更新をしても、登録簿が壊れない（#6029）。"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import relay_shared_store


def test_6029_two_hosts_sharing_the_registry_start_and_refresh_without_breaking_it(tmp_path):
    relay_shared_store.make(tmp_path)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "HOME": str(tmp_path)}
    script = [sys.executable, relay_shared_store.__file__, str(tmp_path), "20"]
    hosts = [subprocess.Popen([*script, host], env=env, stdout=subprocess.PIPE, text=True) for host in ("box-a", "box-b")]
    outs = [p.communicate(timeout=90)[0] for p in hosts]
    assert [p.returncode for p in hosts] == [0, 0]
    assert [(got["started"], got["refused"]) for got in map(json.loads, outs)] == [(20, []), (20, [])]
    assert relay_shared_store.check(tmp_path)["posts"] > 0
