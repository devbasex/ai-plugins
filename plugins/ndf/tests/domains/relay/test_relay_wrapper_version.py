"""ラッパー自身の起動で、ロックの直後に状態を書き、バージョンが未記録のラッパーの記録を短く待つ（#4575 の決定 7・受け入れ条件 14）。

偽の子と偽の時計は `tests/support/relay_children.py` にある（擬似端末も壁時計も待たない。#2962）。
"""

from __future__ import annotations

import fcntl
import os

import pytest
from ndf.domains.relay import registry, wrapper
from relay_children import VERSION, FakeChild, Spawner, clock_ticks, make_settings


def _other(tmp_path, name):
    """錠だけを持つ別のラッパー（起動の途中で、バージョンをまだ書いていない）の保存先と fd。閉じるのは呼んだ側。"""
    d = registry.wrapper_dir(tmp_path / "state", name)
    d.mkdir(parents=True)
    fd = os.open(d / registry.LOCK_FILE, os.O_RDWR | os.O_CREAT)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return d, fd


def _run_with_sleep(tmp_path, children, sleep, monkeypatch):
    """眠りを `sleep` に差し替えて走らせる（混在の判定の待ちは `time.sleep` で眠る）。"""
    monkeypatch.setattr(wrapper.time, "sleep", sleep)
    spawn = Spawner(children)
    w = wrapper.Wrapper(make_settings(tmp_path), spawn=spawn, clock=clock_ticks())
    try:
        return w.run("最初の 1 行"), spawn, w
    finally:
        for c in spawn.made + spawn.children:
            c.close()


def test_4575_the_wrapper_writes_its_version_before_checking_the_others(tmp_path, monkeypatch):
    """ロックを取った直後にバージョンを書いてから混在を判定する。バージョンが未記録の同じバージョンのラッパーは、記録を読み直して通す。"""
    d, fd = _other(tmp_path, "t2")
    own = registry.wrapper_dir(tmp_path / "state", "t1")
    seen = []

    def sleep(seconds):
        seen.append(registry.read_state(own)["version"])
        registry.write_state(d, {"version": VERSION, "state": "running"})

    try:
        ended, spawn, _ = _run_with_sleep(tmp_path, [FakeChild([], 0)], sleep, monkeypatch)
    finally:
        os.close(fd)
    assert seen == [VERSION] and len(spawn.calls) == 1 and ended.cause != "precondition"


def test_4575_the_wrapper_refuses_another_major_and_leaves_its_state_stopped(tmp_path, monkeypatch):
    d, fd = _other(tmp_path, "t2")
    registry.write_state(d, {"version": "10.9.0", "state": "running"})
    slept = []
    try:
        ended, spawn, w = _run_with_sleep(tmp_path, [], slept.append, monkeypatch)
    finally:
        os.close(fd)
    assert ended.cause == "precondition" and "t2（10.9.0）" in ended.reason and spawn.calls == [] and slept == []
    assert registry.read_state(w.dir)["state"] == "stopped"


def test_4575_the_wrapper_refuses_an_old_ndf_without_reading_the_current_wrappers(tmp_path, monkeypatch):
    """10.x のラッパーが動いていれば、今のバージョンの保存先を読まずに断る（本数を数えないラッパー自身の経路）。"""
    old = tmp_path / "old" / "relay" / "20261113T1"
    old.mkdir(parents=True)
    fd = os.open(old / registry.LOCK_FILE, os.O_RDWR | os.O_CREAT)
    fcntl.flock(fd, fcntl.LOCK_EX)
    read = []
    monkeypatch.setattr(registry, "running", lambda state_dir: read.append(state_dir) or [])
    try:
        ended, spawn, _ = _run_with_sleep(tmp_path, [], lambda _s: None, monkeypatch)
    finally:
        os.close(fd)
    assert ended.cause == "precondition" and "20261113T1" in ended.reason and spawn.calls == [] and read == []


def test_4575_the_wrapper_refuses_an_unrecorded_wrapper_at_the_deadline(tmp_path, monkeypatch):
    _, fd = _other(tmp_path, "t2")
    slept = []
    try:
        ended, spawn, _ = _run_with_sleep(tmp_path, [], slept.append, monkeypatch)
    finally:
        os.close(fd)
    assert ended.cause == "precondition" and "t2（旧い NDF）" in ended.reason and spawn.calls == [] and slept


def test_4575_a_replacement_from_an_old_version_does_not_refuse_a_parallel_start(tmp_path, monkeypatch):
    """旧いバージョンの t2 を今のバージョンで置き換える途中に t1 が起動しても、t1 は旧いバージョンとの混在として断らない（r3-1）。

    旧いバージョンの t2 は錠を放す前に `stopped` を書き、終了処理の途中で pid（ここではテスト自身）がまだ残っている。ハブが t2 の錠を
    取って前回の状態を消すまでの間に t1 が読んでも、`stopped` の状態のバージョンは使わずに読み直して待つ。待つ間にハブが状態を消し、
    今のバージョンの t2 が自分のバージョンを書く。"""
    d, fd = _other(tmp_path, "t2")  # 錠はハブが置き換えのために持っている
    registry.write_state(d, {"version": "10.9.0", "state": "stopped", "pid": os.getpid()})

    def sleep(_seconds):
        (d / registry.STATE_FILE).unlink(missing_ok=True)
        registry.write_state(d, {"version": VERSION, "state": "running", "pid": os.getpid()})

    try:
        ended, spawn, _ = _run_with_sleep(tmp_path, [FakeChild([], 0)], sleep, monkeypatch)
    finally:
        os.close(fd)
    assert ended.cause != "precondition" and len(spawn.calls) == 1


def test_4575_the_wrapper_leaves_its_state_stopped_when_it_ends_by_an_exception(tmp_path, monkeypatch):
    """例外で抜けても、錠を放す前に状態を `stopped` にそろえる（混在の判定が終わった起動のバージョンを拾わない）。"""
    w = wrapper.Wrapper(make_settings(tmp_path), spawn=Spawner([]), clock=clock_ticks())

    def broken(_prompt):
        raise RuntimeError("壊れた")

    monkeypatch.setattr(w, "_loop", broken)
    with pytest.raises(RuntimeError):
        w.run("最初の 1 行")
    assert registry.read_state(w.dir)["state"] == "stopped"
