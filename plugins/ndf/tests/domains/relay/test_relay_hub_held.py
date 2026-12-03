"""リレーハブ: 通常の起動と再起動も、要求の held（実行中の行を持つレーンの名前）を数える（#4044 の決定 1）。

上限 2 本で、ラッパーが止まったレーンを held で数え、別の名前の起動と再起動を断る。続きの起動の後も上限を超えない。
"""

from __future__ import annotations

import pytest

from ndf.contracts import named_cap
from ndf.domains.relay import hub, registry
from relay_hub_fakes import hub_context


@pytest.fixture
def ctx(tmp_path, hold_lock):
    c = hub_context(tmp_path, hold_lock)
    yield c
    c.tmux.close()


def _spawned(ctx, *names):
    for name in names:
        assert hub.submit(ctx, {"kind": "spawn", "name": name}).ok


def _replace(name, seat="lane:x:r1", seated=False):
    return {"kind": hub.REPLACE, "name": name, "seat": seat, "seated": seated}


def test_4044_a_restart_counts_the_held_lanes_without_its_own_target(ctx):
    """restart も要求の held を数える。対象が held にあれば除いて数えるので、対象を含めて上限まで動いていても通る（#4044 の決定 1）。"""
    _spawned(ctx, "t1", "t2")
    assert hub.submit(ctx, {"kind": "restart", "name": "t1", "held": ["t1", "t2"]}).ok
    got = hub.submit(ctx, {"kind": "restart", "name": "t1", "held": ["t1", "stopped-lane"]})
    assert got.cause == "refused" and got.items == [{"refusal": "max-named", "running": 2, "cap": 2}] and ctx.tmux.has("t1")


def _lanes_with_one_stopped(ctx):
    """上限 2 で、実行中の行を持つレーン lane-a・lane-b の席を書き、lane-a のラッパーだけを止める。別の名前の other は登録簿にあり止まっている。"""
    named_cap.write(ctx.state_dir, 3)
    _spawned(ctx, "other")
    assert hub.submit(ctx, _replace("lane-a", seat="lane:x:a")).ok
    assert hub.submit(ctx, _replace("lane-b", seat="lane:x:b")).ok
    assert hub.submit(ctx, {"kind": "stop", "name": "other"}).ok
    assert hub.submit(ctx, {"kind": "stop", "name": "lane-a"}).ok
    named_cap.write(ctx.state_dir, 2)
    return ["lane-a", "lane-b"]


def _live(ctx):
    return sorted(r.name for r in registry.running(ctx.state_dir))


def test_4044_a_plain_spawn_counts_the_stopped_lane_and_the_continuation_stays_within_the_cap(ctx):
    """受け入れ条件 1・3: 止まったレーンを held で数え、別の名前の通常の起動を断る。続きの起動の後も動くのは上限の 2 本まで。"""
    held = _lanes_with_one_stopped(ctx)
    got = hub.submit(ctx, {"kind": "spawn", "name": "new", "held": held})
    assert got.cause == "refused" and got.items == [{"refusal": "max-named", "running": 2, "cap": 2}]
    assert not ctx.tmux.has("new")
    assert hub.submit(ctx, _replace("lane-a", seat="lane:x:a", seated=True)).ok
    assert _live(ctx) == ["lane-a", "lane-b"]


def test_4044_a_plain_spawn_with_room_left_goes_through(ctx):
    """held に無い名前の通常の起動は、held と動いているラッパーを合わせても空きがあれば通る。"""
    named_cap.write(ctx.state_dir, 3)
    _spawned(ctx, "t1")
    assert hub.submit(ctx, {"kind": "spawn", "name": "t2", "held": ["t1", "stopped-lane"]}).ok


def test_4044_a_restart_of_another_stopped_name_is_refused_and_the_lanes_own_restart_goes_through(ctx):
    """受け入れ条件 2: 止まっている別の名前の restart は断り、止まったレーン自身の restart は自分を数えずに通る。"""
    held = _lanes_with_one_stopped(ctx)
    got = hub.submit(ctx, {"kind": "restart", "name": "other", "held": held})
    assert got.cause == "refused" and got.items == [{"refusal": "max-named", "running": 2, "cap": 2}]
    assert not ctx.tmux.has("other")
    assert hub.submit(ctx, {"kind": "restart", "name": "lane-a", "held": held}).ok
    assert _live(ctx) == ["lane-a", "lane-b"]


def test_4044_a_plain_spawn_of_a_held_name_is_refused_and_keeps_the_seat(ctx):
    """held の名前の通常の起動は、空きがあっても断り、登録簿の席を変えない。その後の同じ席の続きの起動は通る（#4044 の決定 1）。"""
    held = _lanes_with_one_stopped(ctx)
    named_cap.write(ctx.state_dir, 5)
    got = hub.submit(ctx, {"kind": "spawn", "name": "lane-a", "held": held})
    assert (got.ok, got.cause, got.items) == (False, "refused", [])
    assert "ndf relay restart lane-a" in got.summary and not ctx.tmux.has("lane-a")
    assert registry.read_registry(hub.hub_dir(ctx.state_dir))["lane-a"]["seat"] == "lane:x:a"
    assert hub.submit(ctx, _replace("lane-a", seat="lane:x:a", seated=True)).ok


def test_4044_a_plain_spawn_of_a_registered_name_is_refused_when_the_names_are_unread(ctx):
    """頼む側が名前を読めなかった（held_unknown）通常の起動は、登録簿にある名前なら空きがあっても断り、席と起動引数を残す。
    別の名前は今の本数の判定で通る（PR 5137 の r1-1）。"""
    _lanes_with_one_stopped(ctx)
    named_cap.write(ctx.state_dir, 5)
    before = registry.read_registry(hub.hub_dir(ctx.state_dir))["lane-a"]
    got = hub.submit(ctx, {"kind": "spawn", "name": "lane-a", "args": ["--other"], "held_unknown": True})
    assert (got.ok, got.cause, got.items) == (False, "refused", [])
    assert "ndf relay restart lane-a" in got.summary and not ctx.tmux.has("lane-a")
    assert registry.read_registry(hub.hub_dir(ctx.state_dir))["lane-a"] == before
    assert hub.submit(ctx, {"kind": "spawn", "name": "fresh", "held_unknown": True}).ok
