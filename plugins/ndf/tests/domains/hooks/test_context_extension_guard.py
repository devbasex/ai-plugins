"""文脈の量の guard と上限の延長（#7141）。待つ間は止めず、延ばした会話だけ 2 つの値が 10 万ずつ増える。"""

from __future__ import annotations

import time

import pytest

from ndf.domains.relay import context_extension, signals

from ._hooks import advise_text, call_entry, deny_reason, relay, sample, usage_transcript  # noqa: F401 relay は fixture


def _put(directory, status, session=None, until=None):
    """延長の状態を置く（会話は見本の入力のもの）。"""
    ident = session or sample("claude", "PreToolUse", directory)["session_id"]
    row = {"session_id": ident, "status": status, "reason": None, "since": None, "until": until, "tokens": None}
    signals.replace_json(directory / context_extension.FILE, {**row, "decide_from": 400_000, "limit": 450_000, "step": 100_000})


def _tool(cwd, event="PreToolUse"):
    return call_entry("claude", event, sample("claude", event, cwd, tool_name="Bash", tool_input={"command": "ls"}))


@pytest.mark.parametrize(
    ("status", "left", "tokens", "stopped"),
    [
        ("ready", 0, 460_000, False),  # ラッパーが次の見回りで待ちを始めるまで
        ("waiting", 100, 460_000, False),
        ("waiting", 100, 550_000, True),  # 自動要約の手前
        ("waiting", -1, 460_000, True),  # 期限の後
        ("extended", 0, 549_999, False),
        ("extended", 0, 550_000, True),
        ("declined", 0, 450_000, True),
        ("expired", 0, 450_000, True),
        ("withheld", 0, 450_000, True),
    ],
)
def test_the_guard_stops_by_the_state_of_the_extension(tmp_path, relay, status, left, tokens, stopped):  # noqa: F811
    usage_transcript(tmp_path, tokens)
    _put(relay, status, until=time.time() + left)
    assert (deny_reason(_tool(tmp_path)) is not None) is stopped


def test_another_conversation_keeps_the_usual_limit(tmp_path, relay):  # noqa: F811
    usage_transcript(tmp_path, 460_000)
    _put(relay, "extended", session="another")
    assert deny_reason(_tool(tmp_path)) is not None


def test_an_extended_conversation_is_told_again_at_the_extended_value(tmp_path, relay):  # noqa: F811
    _put(relay, "ready")
    usage_transcript(tmp_path, 400_000)
    assert "400000" in advise_text(_tool(tmp_path, "PostToolUse"))
    _put(relay, "extended")
    usage_transcript(tmp_path, 499_999)
    assert _tool(tmp_path, "PostToolUse") is None
    usage_transcript(tmp_path, 500_000)
    assert "500000" in advise_text(_tool(tmp_path, "PostToolUse"))
    assert _tool(tmp_path, "PostToolUse") is None
