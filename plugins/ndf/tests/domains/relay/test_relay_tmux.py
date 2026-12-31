"""本物の tmux の中の中継: 子の kill の後の起動し直し・ラッパーの開き直しの後の再開・次のセグメントへの切り替え（#6329）。

子の claude は既定で偽物（`tests/support/fake_claude.py`）で、CI で毎回流す。`NDF_RELAY_TEST_CLAUDE=real` を付けると、
同じテストを本物の claude で流す（手元だけ。世界の作り方は `tests/support/relay_tmux_world.py`）。
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import sys
from pathlib import Path

import pytest
from ndf.domains.relay import again, wrapper_again
from ndf.domains.relay.tmux import Tmux
from relay_tmux_world import RelayWorld, wait_for

pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux が無い")

NEXT = "ok とだけ返す"
# 本物の claude にも通じる、次のセグメントのブロックを返させる入力（偽物は囲みを見つけてそのまま返す）
ASK_NEXT = f"次の 3 行だけを、そのまま返す。\n```ndf-next\n{NEXT}\n```"
HELLO = "ok とだけ返す"
FAKE_PROMPT = Path(__file__).parents[2] / "support/fake_prompt.py"


@pytest.fixture
def world(tmp_path):
    w = RelayWorld(tmp_path)
    try:
        yield w
    finally:
        w.close()


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGKILL], ids=["kill", "kill-9"])
def test_killed_child_is_restarted_in_the_same_conversation(world, sig):
    world.start("t1", ["--name", "t1", HELLO])
    first = world.running("t1")
    wait_for(lambda: HELLO in world.prompts(first))  # 会話が記録に残ってから落とす（残る前だと本物は続ける会話が無い）
    os.kill(first["child_pid"], sig)
    second = wait_for(lambda: (s := world.running("t1"))["child_pid"] != first["child_pid"] and s)
    assert second["session_id"] == first["session_id"]
    assert world.sections("t1", 2) == [(first["session_id"], False), (first["session_id"], True)]


def test_reopened_wrapper_resumes_the_conversation_without_human_input(world):
    world.start("t1", ["--name", "t1", HELLO])
    first = world.running("t1")
    wait_for(lambda: HELLO in world.prompts(first))
    world.kill_session("t1")  # ラッパーを端末ごと落とす（止まった中継）
    world.start("again", [], {again.NAME: again.format("resume", first["session_id"])})
    name = wait_for(lambda: [n for n in world.names() if n != "t1"])[0]
    reopened = world.running(name, session_id=first["session_id"])
    assert world.sections(name, 1) == [(first["session_id"], True)]
    # tmux へは何も送らずに、続きの 1 文が会話へ入る
    wait_for(lambda: wrapper_again.CONTINUE_PROMPT in world.prompts(reopened))


def test_next_block_switches_to_a_new_conversation(world):
    world.start("t1", ["--name", "t1", ASK_NEXT])
    first = world.running("t1")
    second = world.running("t1", section=2)
    assert second["session_id"] != first["session_id"]
    assert world.sections("t1", 2) == [(first["session_id"], False), (second["session_id"], False)]
    wait_for(lambda: NEXT in world.prompts(second))


def test_issue_7810_text_and_keys_reach_the_named_session_and_its_screen_is_readable(tmp_path):
    seat = Tmux(os.environ, 30.0, socket=f"ndf-7810-{os.getpid()}")
    try:
        assert seat.start("t1", tmp_path, ["cat"], os.environ).ok
        for done in (seat.send("t1", HELLO), seat.press("t1", "Escape"), seat.screen("t1")):
            assert done.ok, done.detail
        assert not seat.send("t", HELLO).ok  # 名前は前方一致で当てない
    finally:
        seat._run(["kill-server"])


def test_issue_7893_text_sent_right_after_start_is_submitted_once_and_not_left_in_the_box(tmp_path):
    seat = Tmux(os.environ, 30.0, socket=f"ndf-7893-{os.getpid()}")
    started, seen = tmp_path / "started", tmp_path / "seen.json"
    line = "指示 run:o/r:7:1: /w/requests/run_o_r_7_1.md を読んで従う。"
    try:
        assert seat.start("t1", tmp_path, [sys.executable, str(FAKE_PROMPT), str(started), str(seen)], os.environ).ok
        wait_for(started.exists)
        assert seat.send("t1", line).ok
        wait_for(seen.exists)
        assert json.loads(seen.read_text(encoding="utf-8")) == {"submitted": [line], "box": ""}
    finally:
        seat._run(["kill-server"])
