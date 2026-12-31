"""ミッションのセッション（`NDF_MISSION_SESSION`）で止める guard と、今のまま働く guard（#7163）。"""

from __future__ import annotations

import pytest

from ndf.domains.hooks import dispatch, tables
from ndf.domains.hooks.context import HookContext

from ._hooks import bash, call_entry, sample, stop

# 設計書（nd-factory の mission-freedom.md の「ai-plugins で要る変更」）の 11 個のうち、表で外す 10 個と、残り。
# beginner-outbound は、子どもの会話で働かせるために呼び、ほかの利用者は guard の中で通す（#7510）
STOPPED = {
    "context-limit", "heredoc", "rm-variable", "env-dump", "sleep", "process-wait",
    "human-action", "ask-redirect", "stop-wait", "unattended",
}  # fmt: skip
KEPT = {
    "turn", "session", "training", "phase-setup", "upgrades", "settings-missing", "login", "transfer", "approval-words", "repo-split", "relay-hold", "ask-unread", "ask-waiting", "organizer", "butler",
    "ask-forward", "relay-busy", "setting-answer", "ask-answered", "ask-closed", "relay-marker", "kids",
    "kids-ask", "beginner-outbound",
}  # fmt: skip
QUESTION = {"questions": [{"question": "どれにしますか", "header": "案", "options": [{"label": "甲"}, {"label": "乙"}]}]}


def _called(env: dict[str, str]) -> set[str]:
    """この環境で、どれかの事象と Tool で呼ばれる guard の名前。"""
    specs = dispatch.load_specs()
    contexts = [HookContext("claude", e, {"tool_name": t}) for s in specs for e in s.events for t in s.tools or ("Read",)]
    return {s.name for ctx in contexts for s in dispatch.select(specs, ctx, tables.off_names(env))}


def test_ミッションのセッションでは_10_個だけを呼ばず_ほかの環境では全部を呼ぶ() -> None:
    assert _called({}) == _called({"NDF_MISSION_SESSION": ""}) == STOPPED | KEPT
    assert _called({"NDF_MISSION_SESSION": "1"}) == KEPT
    assert _called({"NDF_MISSION_SESSION": "1", "NDF_HOOK_OFF": "training"}) == KEPT - {"training"}


@pytest.mark.parametrize(
    "command",
    [
        "sleep 999",
        "while pgrep -f server; do :; done",
        "cat <<EOF\n$(date)\nEOF",
        'rm -rf "$DIR"',
        "printenv",
        "gh auth login",
    ],
    ids=["sleep", "process-wait", "heredoc", "rm-variable", "env-dump", "human-action"],
)
def test_止められていたコマンドが_ミッションのセッションでは通る(tmp_path, monkeypatch, command) -> None:
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    assert call_entry("claude", "PreToolUse", bash(tmp_path, command))["hookSpecificOutput"]["permissionDecision"] == "deny"
    monkeypatch.setenv("NDF_MISSION_SESSION", "1")
    assert call_entry("claude", "PreToolUse", bash(tmp_path, command)) is None


def test_質問と本文での回答待ちが_ミッションのセッションでは通る(tmp_path, monkeypatch) -> None:
    asked = sample("claude", "PreToolUse", tmp_path, tool_name="AskUserQuestion", tool_input=QUESTION)
    waiting = stop(tmp_path, "A 案と B 案のどちらにしますか？回答をお待ちしています。")
    assert call_entry("claude", "Stop", waiting)["decision"] == "block"
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    assert call_entry("claude", "PreToolUse", asked)["hookSpecificOutput"]["permissionDecision"] == "deny"
    monkeypatch.setenv("NDF_MISSION_SESSION", "1")
    assert call_entry("claude", "PreToolUse", asked) is None
    assert call_entry("claude", "Stop", waiting) is None
