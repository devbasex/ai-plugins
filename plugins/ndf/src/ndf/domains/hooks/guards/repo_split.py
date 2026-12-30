"""実装済みの機能を別のリポジトリへ移し始めた会話へ、Skill `repository-split` を 1 回だけ示す guard（#7704 の決定 4）。

人の文と、リポジトリの作成か追加のコマンドの両方を見る。コマンドだけでは機能を移すのかが分からないので、止めずに案内し、
当たらない場合の扱いも同じ文に書く。どちらで出しても同じキーで数え、同じ会話では二度と出さない。見分ける語・コマンド・例は
`contracts/hooks/repo-split-phrases.json` が持つ。
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.domains.hooks import organizer, tables
from ndf.domains.hooks.guards import butler, transfer
from ndf.domains.hooks.verdict import Verdict, advise

PHRASES = "hooks/repo-split-phrases.json"
SKILL = "repository-split"
TEXT = (
    f"【ndf-repo-split】実装済みの機能を別のリポジトリへ移す作業なら、Skill {SKILL} の手順で進める。"
    "今は無い機能を作る・リポジトリを足すだけなら使わず、このまま続ける"
)


def _leading_words(argv: Sequence[str], valued: Sequence[str]) -> list[str]:
    """コマンドの名前と、その直後のオプションを飛ばした残りの語。"""
    at = 1
    while at < len(argv) and argv[at].startswith("-"):
        at += 2 if argv[at] in valued else 1
    return [os.path.basename(argv[0]), *argv[at:]]


def _plans_repository(argv: Sequence[str], ctx, plans: Mapping[str, Any]) -> bool:
    """設定の案に、リポジトリの作成か追加があるか。案は同じコマンドの文か、先に書いたファイルにある。"""
    text = ctx.command
    if plans["file"] in argv[:-1]:
        path = Path(ctx.cwd or ".") / argv[argv.index(plans["file"]) + 1]
        text += path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    return any(kind in text for kind in plans["kinds"])


def starts_repository(ctx, phrases: Mapping[str, Any]) -> bool:
    """Bash の呼び出しが、リポジトリの作成・追加か、履歴の切り出しを始めるか。"""

    def begins(words: list[str], command: str) -> bool:
        head = command.split()
        return words[: len(head)] == head

    for cmd in ctx.shell.waits:
        if not cmd.body_argv:
            continue
        words = _leading_words(cmd.body_argv, phrases["options_with_value"])
        if any(begins(words, command) for command in phrases["starts"]):
            return True
        if begins(words, phrases["plans"]["command"]) and _plans_repository(cmd.body_argv, ctx, phrases["plans"]):
            return True
    return False


def _begins_split(ctx, svc) -> bool:
    if ctx.event == "UserPromptSubmit":
        return transfer.person_says(ctx, svc, PHRASES, transfer.asks_move)
    return (
        ctx.tool == "Bash"
        and not butler.is_ndf_ai(ctx, svc)
        and starts_repository(ctx, tables.load(PHRASES))
        and organizer.uses_ndf(Path(ctx.cwd) if ctx.cwd else None, os.environ)
    )


def check(ctx, svc) -> Optional[Verdict]:
    # 前の guard が止めた呼び出しでは案内が会話へ届かないので、1 回を使わない
    if svc.decided or not _begins_split(ctx, svc):
        return None
    return advise(TEXT) if svc.counter.first_time(SKILL, TEXT) else None
