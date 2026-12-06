"""リレーハブ: 席が無い続きの起動の断りと、起動の直後のバージョンの確認（#4575）。

tmux は偽物に差し替え、ラッパーの代わりに錠を持つ。時計は進めるだけの偽物で、眠らない（偽物と `ctx` は
`relay_hub_fakes.py`・`conftest.py` にある）。
"""

from __future__ import annotations

import json
import os

import pytest

from ndf.contracts import limits, named_cap
from ndf.domains.relay import hub, registry
from relay_hub_fakes import VERSION, bare, replace_request, spawned


# --- #4575: 席が無い続きの起動の断りと、起動の直後のバージョンの確認 ---------------------------------------------------


def test_4575_a_wrapper_of_another_major_blocks_spawn_and_restart(ctx):
    """現状固定: メジャーバージョンの違うラッパーが動いていれば、起動も再起動も断る。"""
    spawned(ctx, "t1", "t2")
    registry.write_state(registry.wrapper_dir(ctx.state_dir, "t2"), {"version": "10.9.0", "state": "running"})
    named_cap.write(ctx.state_dir, 3)
    spawn = hub.submit(ctx, {"kind": "spawn", "name": "t3"})
    restart = hub.submit(ctx, {"kind": "restart", "name": "t1"})
    assert spawn.cause == restart.cause == "precondition" and "t2（10.9.0）" in spawn.summary
    assert ctx.tmux.has("t1") and len(ctx.tmux.started) == 2


def test_4575_a_continuing_start_on_an_empty_seat_is_refused_with_no_seat(ctx):
    """席が空の登録への続きの起動は、`no-seat` の項目を添えて断る（行が無い場合は上の別席のテストが確かめる。決定 6）。"""
    spawned(ctx, "t1")
    got = hub.submit(ctx, replace_request("t1", seated=True))
    assert (got.cause, got.items) == ("refused", [{"refusal": named_cap.NO_SEAT, "name": "t1"}])
    assert len(ctx.tmux.started) == 1


@pytest.mark.parametrize("other", [{"role": "lane", "plan": "other"}, {"role": "other", "plan": "p6"}])
def test_4575_an_empty_seat_of_another_work_is_refused_without_no_seat(ctx, other):
    """席が空でも、登録の役か計画が要求と違う行は別の作業の行なので、`no-seat` の項目なしで断る（打ち直しで置き換えさせない。決定 6）。"""
    assert hub.submit(ctx, {"kind": "spawn", "name": "t1", "role": "lane", "plan": "p6"}).ok
    got = hub.submit(ctx, replace_request("t1", seated=True, **other))
    assert (got.cause, got.items) == ("refused", []) and "ndf relay ls" in got.summary
    assert ctx.tmux.has("t1") and len(ctx.tmux.started) == 1
    got = hub.submit(ctx, replace_request("t1", seated=True, role="lane", plan="p6"))
    assert got.items == [{"refusal": named_cap.NO_SEAT, "name": "t1"}]


def test_4575_a_wrapper_that_records_its_version_late_does_not_block_spawn(ctx, hold_lock):
    """起動したばかりでバージョンが未記録の同じバージョンのラッパーがいても、記録を読み直して通す（受け入れ条件 14）。"""
    fd = bare(hold_lock, ctx, "t2")
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        registry.write_state(registry.wrapper_dir(ctx.state_dir, "t2"), {"version": VERSION, "state": "running"})

    ctx.sleep = sleep
    try:
        got = hub.submit(ctx, {"kind": "spawn", "name": "t1"})
    finally:
        os.close(fd)
    assert got.ok, got.summary
    assert slept == [limits.value(registry.VERSION_WAIT, "interval")]


def test_4575_a_wrapper_that_never_records_its_version_is_refused_at_the_deadline(ctx, hold_lock):
    """記録されないままなら、上限の秒まで読み直してから旧い NDF として断る（時計は偽物）。"""
    fd = bare(hold_lock, ctx, "t2")
    try:
        got = hub.submit(ctx, {"kind": "spawn", "name": "t1"})
    finally:
        os.close(fd)
    assert got.cause == "precondition" and "t2（旧い NDF）" in got.summary and ctx.tmux.started == []
    assert ctx.monotonic.now >= limits.seconds(registry.VERSION_WAIT)


def test_4575_the_cap_counts_a_wrapper_that_recorded_its_version_while_waiting(ctx, hold_lock):
    """記録を待つ間にバージョンを書いたラッパーは、本数の上限でも数える（待った後の一覧で上限を判定する）。"""
    named_cap.write(ctx.state_dir, 1)
    fd = bare(hold_lock, ctx, "t2")

    def sleep(seconds):
        registry.write_state(registry.wrapper_dir(ctx.state_dir, "t2"), {"version": VERSION, "state": "running"})

    ctx.sleep = sleep
    try:
        got = hub.submit(ctx, {"kind": "spawn", "name": "t1"})
    finally:
        os.close(fd)
    assert got.cause == "refused" and got.items[0]["refusal"] == named_cap.REFUSAL and ctx.tmux.started == []


def test_4575_a_recorded_wrapper_of_another_major_is_refused_without_waiting(ctx, hold_lock):
    """記録済みの別メジャーのラッパーで断ることが決まれば、未記録のラッパーがいても待たない。"""
    spawned(ctx, "t2")
    registry.write_state(registry.wrapper_dir(ctx.state_dir, "t2"), {"version": "10.9.0", "state": "running"})
    fd = bare(hold_lock, ctx, "t3")
    try:
        got = hub.submit(ctx, {"kind": "spawn", "name": "t1"})
    finally:
        os.close(fd)
    assert got.cause == "precondition" and "t2（10.9.0）" in got.summary and ctx.monotonic.now == 0


def test_4575_an_old_ndf_lock_is_refused_without_waiting(ctx, hold_lock, tmp_path):
    """旧い NDF 10.x のロックは、バージョンが未記録のラッパーが同時にいても待たずに断る。"""
    old = hold_lock(tmp_path / "old" / "relay" / "20261113T1" / registry.LOCK_FILE)
    fd = bare(hold_lock, ctx, "t3")
    try:
        got = hub.submit(ctx, {"kind": "spawn", "name": "t1"})
    finally:
        os.close(fd)
        os.close(old)
    assert got.cause == "precondition" and "旧い NDF" in got.summary and ctx.monotonic.now == 0
    # 断ることが決まっているので、記録の途中の同じ保存先のラッパーは停止の対象として案内しない
    assert "t3" not in got.summary


def test_4575_an_old_ndf_lock_that_appears_while_waiting_is_refused(ctx, hold_lock, tmp_path):
    """今のバージョンの記録を待つ間に動き出した 10.x のラッパーも、旧い保存先を読み直して判定に入れる。"""
    fd = bare(hold_lock, ctx, "t2")
    held = []

    def sleep(seconds):
        registry.write_state(registry.wrapper_dir(ctx.state_dir, "t2"), {"version": VERSION, "state": "running"})
        held.append(hold_lock(tmp_path / "old" / "relay" / "20261113T1" / registry.LOCK_FILE))

    ctx.sleep = sleep
    try:
        got = hub.submit(ctx, {"kind": "spawn", "name": "t1"})
    finally:
        os.close(fd)
        for h in held:
            os.close(h)
    assert got.cause == "precondition" and "20261113T1（旧い NDF）" in got.summary and ctx.tmux.started == []


def test_4575_a_wrapper_still_checking_the_versions_is_not_reported_as_started(ctx):
    """錠を取っても混在の判定を通っていない（状態が `starting` のまま）ラッパーは、起動したと返さない。"""
    start = ctx.tmux.start

    def checking(name, cwd, command, env):
        done = start(name, cwd, command, env)
        registry.write_state(registry.wrapper_dir(ctx.state_dir, name), {"version": VERSION, "state": registry.STARTING})
        return done

    ctx.tmux.start = checking
    got = hub.submit(ctx, {"kind": "spawn", "name": "t1"})
    assert not got.ok and got.cause == "precondition"


@pytest.mark.parametrize("held", [True, False])
def test_4575_a_wrapper_that_ended_without_starting_is_answered_without_waiting(ctx, held):
    """今回のラッパーが `stopped` を書いた（錠を持ったまま）か、状態を書いた後に錠を放したら、期限を待たずに記録された理由を返す。"""
    start = ctx.tmux.start

    def refused(name, cwd, command, env):
        done = start(name, cwd, command, env)
        d = registry.wrapper_dir(ctx.state_dir, name)
        state = "stopped" if held else registry.STARTING
        registry.write_state(d, {"version": VERSION, "state": state, "reason": "t2（10.9.0）が動いている"})
        if not held:
            os.close(ctx.tmux.sessions.pop(name))
        return done

    ctx.tmux.start = refused
    got = hub.submit(ctx, {"kind": "spawn", "name": "t1"})
    assert (got.ok, got.cause) == (False, "precondition") and "t2（10.9.0）が動いている" in got.summary
    assert ctx.monotonic.now == 0 and "t1" not in registry.read_registry(hub.hub_dir(ctx.state_dir))


def test_4575_a_restart_of_an_unrecorded_target_does_not_pass_the_cap_twice(ctx):
    """バージョンが未記録の対象は上限の集計に入らないので、差し引かない（上限 2 で他が 2 本なら断る）。"""
    named_cap.write(ctx.state_dir, 3)
    spawned(ctx, "t1", "t2", "t3")
    (registry.wrapper_dir(ctx.state_dir, "t1") / registry.STATE_FILE).unlink()
    named_cap.write(ctx.state_dir, 2)
    got = hub.submit(ctx, {"kind": "restart", "name": "t1"})
    assert got.cause == "refused" and got.items[0]["refusal"] == named_cap.REFUSAL and len(ctx.tmux.started) == 3


def test_4575_the_replaced_target_is_neither_waited_for_nor_refused(ctx, hold_lock, tmp_path):
    """置き換え対象は、今のバージョンの一覧でも旧版の一覧でも待つ対象と断りの対象に入れない。同じ名前の旧版のラッパーだけが動く
    環境では置き換えを通し、対象以外の旧版が動けば待たずに断る。"""
    spawned(ctx, "t1")
    (registry.wrapper_dir(ctx.state_dir, "t1") / registry.STATE_FILE).unlink()
    assert hub.submit(ctx, replace_request("t1")).ok and ctx.monotonic.now == 0
    same = hold_lock(tmp_path / "old" / "relay" / "t1" / registry.LOCK_FILE)
    try:
        assert hub.submit(ctx, replace_request("t1")).ok
    finally:
        os.close(same)
    other = hold_lock(tmp_path / "old" / "relay" / "x" / registry.LOCK_FILE)
    try:
        got = hub.submit(ctx, replace_request("t1"))
    finally:
        os.close(other)
    assert got.cause == "precondition" and ctx.monotonic.now == 0


def test_4575_a_restart_stops_an_unrecorded_running_target_before_launching(ctx):
    """バージョンが未記録の対象が動いていても、restart は待たずに通し、対象を止めてから起動する（除く前の一覧で稼働を確かめる）。"""
    spawned(ctx, "t1")
    (registry.wrapper_dir(ctx.state_dir, "t1") / registry.STATE_FILE).unlink()
    got = hub.submit(ctx, {"kind": "restart", "name": "t1"})
    assert got.ok, got.summary
    assert len(ctx.tmux.started) == 2 and ctx.tmux.has("t1") and ctx.monotonic.now == 0


def test_4575_the_state_file_of_the_previous_start_is_moved_before_launching(ctx):
    """同じ名前の前の起動の状態ファイルは、tmux を起動する前に `wrapper.prev.json` へ移す（起動したばかりのラッパーを前回の
    バージョンで読まず、前回の中身は残す。既にある `wrapper.prev.json` は上書きする）。"""
    d = registry.wrapper_dir(ctx.state_dir, "t3")
    registry.write_state(d, {"version": "10.9.0", "state": "stopped", "reason": "前回"})
    (d / registry.PREV_STATE_FILE).write_text('{"version": "10.8.0"}', encoding="utf-8")
    seen = []
    start = ctx.tmux.start

    def watched(name, cwd, command, env):
        seen.append(registry.read_state(registry.wrapper_dir(ctx.state_dir, name)))
        return start(name, cwd, command, env)

    ctx.tmux.start = watched
    assert hub.submit(ctx, {"kind": "spawn", "name": "t3"}).ok
    assert seen == [None] and registry.read_state(d)["version"] == VERSION
    prev = json.loads((d / registry.PREV_STATE_FILE).read_text(encoding="utf-8"))
    assert (prev["version"], prev["reason"]) == ("10.9.0", "前回")


def test_4575_launching_without_a_previous_state_file_leaves_no_prev_file(ctx):
    """前の起動の状態ファイルが無ければ、何も移さずに起動する。"""
    d = registry.wrapper_dir(ctx.state_dir, "t3")
    assert hub.submit(ctx, {"kind": "spawn", "name": "t3"}).ok
    assert not (d / registry.PREV_STATE_FILE).exists()
