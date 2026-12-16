"""デフォルトブランチの CI が落ちている間の `ndf supervisor`: マージを止めて直す Issue を流し、終わった直す Issue を続けて流し直さない（#5894・#6099）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import plan

from .test_queue_plan import MAIN, Fake, _close, _quick_rest, answer  # noqa: F401 フィクスチャも使う


def test_デフォルトブランチの_CI_が落ちている間はマージを止め_直す_Issue_を_1_件だけ先頭に入れ_直ったら止めを外す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3]), answer(queue=[3, 2])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])  # 1 を流している
    world.calls.clear()
    world.red = {"branch": "main", "commit": "c9", "failed": ["pytest"], "loose": []}
    world.states[1] = ("stopped", "check", "検査が落ちた")  # 判断が回り、キューを並べ替える
    state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    assert [c for c in world.calls if c[0] == "umbrella"] == [("umbrella", "デフォルトブランチ main の CI が落ちている")]
    assert ("hold_merges", 900) in world.calls  # 直す Issue のほかのマージを止める
    assert ("launch", 900) in world.calls  # 判断の並べ替えの後も直す Issue が先頭で、最初に起動する
    assert entry["base_red"]["issue"] == 900 and entry["queue"] == [3, 2]
    world.calls.clear()
    rounds = iter(range(100))
    real = world.run_states

    def states(main: str, numbers: Any) -> Any:
        if next(rounds) == 3:  # 落ちたまま 3 回休んだ後に、直す Issue がマージされて CI が通る
            world.red, world.states[900] = None, ("done", None, None)
        return real(main, numbers)

    world.run_states = states  # type: ignore[method-assign]
    state = plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "umbrella"] == []  # 落ちたままの間も起票し直さない
    assert world.calls.count(("hold_merges", 900)) == 3  # 休みの間も止め続ける
    assert ("lift_merges",) in world.calls and ("launch", 3) in world.calls  # 直ったら止めを外し、ほかを流す
    assert state["repos"][MAIN]["base_red"] is None


@pytest.mark.parametrize("ended", [("done", "close", None), ("skipped_closed", None, "閉じている"), ("partial", "merge", "実機で見る")])
def test_作業せずに終わった直す_Issue_を_同じコミットの間は続けて流し直さない(tmp_path: Path, ended: Any) -> None:
    world = Fake([answer(queue=[1, 2]), answer()], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])  # 1 がスロットを埋め、2 が待つ
    world.red = {"branch": "main", "commit": "c9", "failed": ["pytest"], "loose": []}
    plan.turn(tmp_path, world)  # 直す Issue 900 を流す
    world.calls.clear()
    world.states[900] = ended
    rounds = iter(range(100))
    real = world.run_states

    def states(main: str, numbers: Any) -> Any:
        if next(rounds) == 4:  # 4 回休む間は流し直さず、1 が終わったら 2 だけを流す
            assert not any(c[0] == "launch" for c in world.calls)
            world.states[1] = ("done", None, None)
        return real(main, numbers)

    world.run_states = states  # type: ignore[method-assign]
    state = plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 2)]
    assert ("lift_merges",) not in world.calls and state["repos"][MAIN]["base_red"]["issue"] == 900
    world.calls.clear()
    world.red = {**world.red, "commit": "c10"}  # 新しいコミットの CI が落ちたら、もう一度流す
    plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 900)]


def test_直す_Issue_はスロットが埋まっていても起動する(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])  # 1 がスロットを埋める
    world.calls.clear()
    world.red = {"branch": "main", "commit": "c9", "failed": ["pytest"], "loose": []}
    state = plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 900)]  # 流している 1 はマージで待つので、詰まらせない
    assert state["repos"][MAIN]["running"] == [1, 900] and state["repos"][MAIN]["queue"] == [2]
