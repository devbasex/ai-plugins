"""ラッパー自身の起動で、ロックの直後に状態を書き、バージョンが未記録のラッパーの記録を短く待つ（#4575 の決定 7・受け入れ条件 14）。

偽の子と偽の時計は `tests/support/relay_children.py` にある（擬似端末も壁時計も待たない。#2962）。
"""

from __future__ import annotations

import fcntl
import os

from ndf.domains.relay import registry, stop_signal, wrapper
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


def test_4575_the_wrapper_refuses_another_major_without_waiting(tmp_path, monkeypatch):
    d, fd = _other(tmp_path, "t2")
    registry.write_state(d, {"version": "10.9.0", "state": "running"})
    slept = []
    try:
        ended, spawn, _ = _run_with_sleep(tmp_path, [], slept.append, monkeypatch)
    finally:
        os.close(fd)
    assert ended.cause == "precondition" and "t2（10.9.0）" in ended.reason and spawn.calls == [] and slept == []


def test_4575_the_wrapper_refuses_an_unrecorded_wrapper_at_the_deadline(tmp_path, monkeypatch):
    _, fd = _other(tmp_path, "t2")
    slept = []
    try:
        ended, spawn, _ = _run_with_sleep(tmp_path, [], slept.append, monkeypatch)
    finally:
        os.close(fd)
    assert ended.cause == "precondition" and "t2（旧い NDF）" in ended.reason and spawn.calls == [] and slept


def test_4575_a_stop_that_arrives_while_checking_the_versions_starts_no_child(tmp_path, monkeypatch):
    """混在の判定で待つ間に届いた停止シグナルファイルは消さず、最初の子を起動する前に止まる（`ndf relay stop --all` を取り消さない）。"""
    d, fd = _other(tmp_path, "t2")
    own = registry.wrapper_dir(tmp_path / "state", "t1")

    def sleep(seconds):
        registry.write_state(d, {"version": VERSION, "state": "running"})
        stop_signal.location_stop(own)

    try:
        ended, spawn, w = _run_with_sleep(tmp_path, [], sleep, monkeypatch)
    finally:
        os.close(fd)
    assert (ended.cause, ended.reason) == ("", wrapper.STOP_REASON) and spawn.calls == []
    assert not stop_signal.has_stop(w.dir) and registry.read_state(w.dir)["state"] == "stopped"


def test_4575_a_stop_already_present_is_handled_before_running_is_published(tmp_path, monkeypatch):
    """判定の間に届いた停止は `running` を書く前に処理する（ハブに、起動しないラッパーを起動したと読ませない）。"""
    d, fd = _other(tmp_path, "t2")
    own = registry.wrapper_dir(tmp_path / "state", "t1")
    written = []
    real = registry.write_state
    monkeypatch.setattr(registry, "write_state", lambda path, data: (written.append(data["state"]), real(path, data)))

    def sleep(seconds):
        real(d, {"version": VERSION, "state": "running"})
        stop_signal.location_stop(own)

    try:
        _, spawn, _ = _run_with_sleep(tmp_path, [], sleep, monkeypatch)
    finally:
        os.close(fd)
    assert written[-1] == "stopped" and "running" not in written and spawn.calls == []
