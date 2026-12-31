"""本物の tmux: 名前つきのラッパーは、tmux のサーバーを先に立てた別のラッパーの値を継がない（#6937）。

tmux の `new-session` は `-e` で渡した名前だけを上書きし、残りはサーバーのグローバル環境（最初に立てた起動の環境）を読む。
先に上限を下げたバトラーを起動し、上限を渡さずに後から起動したラッパーの中で `ndf relay context resolve` を打つ。
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from ndf.domains.relay import hub, tmux

pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux が無い")

PLUGIN_ROOT = Path(__file__).resolve().parents[3]
SOCKET = "ndf-hub-env-test"
LOWERED = "100000"
# テストを流した会話（中継の子かもしれない）の値を起動へ持ち込まない
DROPPED = ("TMUX", "NDF_", "CLAUDECODE", "CLAUDE_CODE_")


@pytest.fixture
def lanes(tmp_path):
    # tmux のソケットのパスは 108 バイトまでなので、長さが `TMPDIR` で変わらない `/tmp` の直下に置く
    sockets = Path(tempfile.mkdtemp(prefix="ndf-tmux-", dir="/tmp"))
    env = {k: v for k, v in os.environ.items() if not k.startswith(DROPPED)}
    env.update({"TMUX_TMPDIR": str(sockets), "PYTHONPATH": str(PLUGIN_ROOT / "src")})
    lanes = tmux.Tmux(env, 30.0, socket=SOCKET)
    try:
        yield env, lanes
    finally:
        subprocess.run(["tmux", "-L", SOCKET, "kill-server"], env=env, capture_output=True, check=False)
        shutil.rmtree(sockets, ignore_errors=True)


def _tmux(env, *args: str) -> str:
    return subprocess.run(["tmux", "-L", SOCKET, *args], env=env, capture_output=True, text=True, timeout=30, check=False).stdout


def _resolve_in_lane(env, lanes, tmp_path, name: str) -> dict:
    """上限を渡さずに起動した名前つきのセッションの中で `ndf relay context resolve` を打ち、その結果と役割を返す。"""
    out, role = tmp_path / f"{name}.json", tmp_path / f"{name}.role"
    # 子の環境は NDF の `src` を PYTHONPATH から外すので、打つコマンドにだけ付ける
    ndf = f"PYTHONPATH={shlex.quote(str(PLUGIN_ROOT / 'src'))} {shlex.quote(sys.executable)} -m ndf"
    line = f'{ndf} relay context resolve > {out}; printf %s "$NDF_RELAY_ROLE" > {role}; tmux wait-for -S {name}'
    started = lanes.start(name, tmp_path, ["sh", "-c", line], hub.spawn_env(env, tmp_path / "state", name, {}))
    assert started.ok, started.detail
    subprocess.run(["tmux", "-L", SOCKET, "wait-for", name], env=env, timeout=60, check=True)
    return {**json.loads(out.read_text()), "role": role.read_text()}


def test_a_spawned_wrapper_does_not_read_the_limit_left_on_the_tmux_server(lanes, tmp_path):
    env, lanes = lanes
    expected = json.loads(
        subprocess.run(
            [sys.executable, "-m", "ndf", "relay", "context", "resolve"], env=env, cwd=tmp_path, capture_output=True, text=True, check=True
        ).stdout
    )["metrics"]["limit"]
    assert str(expected) != LOWERED
    # 上限を下げたバトラーが tmux のサーバーを立てる（サーバーのグローバル環境に上限と役割が残る）
    butler = hub.spawn_env({**env, "NDF_CONTEXT_LIMIT": LOWERED}, tmp_path / "state", "butler", {"role": "butler"})
    assert lanes.start("butler", tmp_path, ["sleep", "60"], butler).ok
    assert _tmux(env, "show-environment", "-g", "NDF_CONTEXT_LIMIT").strip() == f"NDF_CONTEXT_LIMIT={LOWERED}"
    assert _tmux(env, "show-environment", "-g", "NDF_RELAY_ROLE").strip() == "NDF_RELAY_ROLE=butler"

    got = _resolve_in_lane(env, lanes, tmp_path, "organizer")
    assert got["metrics"]["limit"] == expected and got["items"][0]["sources"]["limit"] != "env"
    assert got["role"] == ""
