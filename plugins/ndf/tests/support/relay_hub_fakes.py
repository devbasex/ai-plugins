"""リレーハブのテストに共通する偽物と補助（#5138）: tmux の代わりに錠を持つ `FakeTmux`、進めるだけの時計、ハブの文脈の組み立て。

test_relay_hub.py・test_relay_hub_versions.py などが共有する。時計は進めるだけの偽物で、眠らない。
"""

from __future__ import annotations

import os
from pathlib import Path

from ndf.domains.relay import hub, named_cap, registry
from ndf.domains.relay.tmux import Done

VERSION = "11.0.0-dev.4"


class FakeTmux:
    """セッションを作ると、ラッパーの代わりに錠を持ち状態を書く（`boots` が偽なら何もしない）。"""

    def __init__(self, state_dir: Path, hold, boots: bool = True):
        self.state_dir = state_dir
        self.hold = hold
        self.boots = boots
        self.sessions: dict[str, int] = {}
        self.started: list[tuple[str, dict]] = []
        self.commands: list[list[str]] = []

    def has(self, name):
        return name in self.sessions

    def start(self, name, cwd, command, env):
        self.started.append((name, dict(env)))
        self.commands.append(list(command))
        if self.boots:
            d = registry.wrapper_dir(self.state_dir, name)
            fd = self.hold(d / registry.LOCK_FILE)
            registry.write_state(d, {"version": VERSION, "state": "running", "reason": "セグメント 1 を始めた"})
            self.sessions[name] = fd
        return Done(True, "")

    def kill(self, name):
        fd = self.sessions.pop(name, None)
        if fd is not None:
            os.close(fd)
        return Done(True, "")

    def close(self):
        for name in list(self.sessions):
            self.kill(name)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def hub_context(tmp_path: Path, hold_lock) -> hub.Context:
    """偽の tmux と時計を持つハブの文脈（上限 2 本）。閉じるのは呼んだ側（`ctx.tmux.close()`）。"""
    root = tmp_path / "plugin"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "ndf").write_text("#!/bin/sh\n", encoding="utf-8")
    clock = Clock()
    environ = {"NDF_STATE_HOME": str(tmp_path / "old"), "GIT_ASKPASS": "/vscode", "XDG_CONFIG_HOME": str(tmp_path / "config")}
    named_cap.write_cap(environ, 2)
    return hub.Context(
        state_dir=tmp_path / "state",
        plugin_root=root,
        version=VERSION,
        environ=environ,
        tmux=FakeTmux(tmp_path / "state", hold_lock),
        started=hub.Wait(1.0, 0.1),
        stop_wait=hub.Wait(1.0, 0.1),
        hub_wait=hub.Wait(5.0, 0.1),
        sleep=clock.sleep,
        monotonic=clock,
    )


def spawned(ctx, *names):
    for name in names:
        assert hub.submit(ctx, {"kind": "spawn", "name": name}).ok


def replace_request(name, seat="lane:x:r1", seated=False, **extra):
    return {"kind": hub.REPLACE, "name": name, "seat": seat, "seated": seated, **extra}


def bare(hold_lock, ctx, name):
    """錠だけを持ち、バージョンをまだ書いていないラッパー（起動の途中）。閉じるのは呼んだ側。"""
    return hold_lock(registry.wrapper_dir(ctx.state_dir, name) / registry.LOCK_FILE)
