"""人との窓口の判定（#6487）: 会話を起動したフロント（環境変数のキー `ask-screen`）があれば `screen`、無ければ `cli`。

窓口のアダプター（`window`）と hook（guard `ask-redirect`・`human-action`）が共有するただ 1 つの判定である。
コマンドが AI の中で動いているか（`ai_session`）の判定も、ここだけが持つ。
hook の経路から読むので、標準ライブラリと `identity` だけを使う。
"""

from __future__ import annotations

from collections.abc import Mapping

from ndf import identity

CLI, SCREEN = "cli", "screen"


def kind_of(env: Mapping[str, str]) -> str:
    """会話の窓口の種類。"""
    return SCREEN if env.get(identity.env_name("ask-screen")) else CLI


def asks_in_conversation(env: Mapping[str, str]) -> bool:
    """会話が `AskUserQuestion` で人に問う窓口か（`cli`）。フロント（`screen`）では問わず、フロントの一覧に置く。"""
    return kind_of(env) == CLI


def ai_session(env: Mapping[str, str]) -> bool:
    """AI のランタイム（Claude Code か Codex）の中で動いているか。人だけが行う操作を断るときに見る。"""
    return bool(env.get(identity.env_name("claude-code")) or env.get(identity.env_name("codex-thread")))
