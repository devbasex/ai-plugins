"""リレーハブのテストが共有する偽物（tmux・時計）と要求の組み立て。"""

from __future__ import annotations

import os
from pathlib import Path

from ndf.contracts import named_cap
from ndf.domains.relay import hub, registry
from ndf.domains.relay.tmux import Done, Session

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
        # 作ったセッションごとの識別（作り直すたびに変わる。`Tmux.session`）
        self.ids: dict[str, str] = {}
        # セッションの照会の回数と、照会を失敗にするか（真なら有無を確かめられない）
        self.lookups = 0
        self.unreadable = False

    def has(self, name):
        return name in self.sessions

    def session(self, name):
        self.lookups += 1
        if self.unreadable:
            return Session(False, None)
        return Session(True, self.ids.get(name) if name in self.sessions else None)

    def start(self, name, cwd, command, env):
        self.started.append((name, dict(env)))
        self.commands.append(list(command))
        if self.boots:
            d = registry.wrapper_dir(self.state_dir, name)
            fd = self.hold(d / registry.LOCK_FILE)
            registry.write_state(d, {"version": VERSION, "state": "running", "reason": "セグメント 1 を始めた"})
            self.sessions[name] = fd
            self.ids[name] = f"${len(self.started)}"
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


def hub_ctx(tmp_path, hold_lock):
    """偽の tmux と偽の時計を持つリレーハブの `Context`（テストの `ctx` の fixture が `yield from` で使う）。"""
    root = tmp_path / "plugin"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "ndf").write_text("#!/bin/sh\n", encoding="utf-8")
    clock = Clock()
    tmux = FakeTmux(tmp_path / "state", hold_lock)
    c = hub.Context(
        state_dir=tmp_path / "state",
        plugin_root=root,
        version=VERSION,
        environ={"NDF_STATE_HOME": str(tmp_path / "old"), "GIT_ASKPASS": "/vscode", "NDF_RELAY_MAX_NAMED": "2"},
        tmux=tmux,
        started=hub.Wait(1.0, 0.1),
        stop_wait=hub.Wait(1.0, 0.1),
        hub_wait=hub.Wait(5.0, 0.1),
        pending=lambda: {"runs": [{"id": "r1"}], "note": ""},
        sleep=clock.sleep,
        monotonic=clock,
    )
    yield c
    tmux.close()


def spawned(ctx, *names):
    for name in names:
        assert hub.submit(ctx, {"kind": "spawn", "name": name}).ok


def replace(name, seat="lane:x:r1", seated=False, **extra):
    return {"kind": hub.REPLACE_SEATED if seated else hub.REPLACE, "name": name, "seat": seat, **extra}


def registration(ctx, name):
    """今の登録簿の行と tmux のセッションから求めた登録の識別子（断りの応答と同じ値）。"""
    entry = registry.read_registry(hub.hub_dir(ctx.state_dir)).get(name)
    return hub.registration_id(entry, ctx.tmux.session(name).ident)


def no_seat(ctx, name):
    """`no-seat` の断りの項目（登録の識別子は今の登録と tmux のセッションの識別子）。"""
    return {"refusal": named_cap.NO_SEAT, "name": name, "registration": registration(ctx, name)}


def retry(ctx, name, **extra):
    """席なしの断りを受けてから打つ打ち直し。識別子は今の登録簿の行から取る（断りの応答と同じ値）。"""
    return {**replace(name, **extra), "kind": hub.REPLACE_UNSEATED, "seen": registration(ctx, name)}
