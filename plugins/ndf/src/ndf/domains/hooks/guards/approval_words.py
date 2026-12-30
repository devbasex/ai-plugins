"""人が会話で「承認する」「マージして」と書いたとき、会話の文では承認にならないことと、承認できる所を会話の AI へ届ける guard（#7655。#7649 の決定 6）。

AI が「会話で送れば進む」と案内して、人が進まない操作を繰り返すのを防ぐ。見分ける語と例の文は `contracts/hooks/approval-phrases.json` が持ち、
文の分け方と、フロントの知らせの包みの外し方は guard `transfer` と同じ関数を使う。承認できる所は、メインディレクトリにある設定だけから
決める（通信をしない）。同じ会話で同じ文は 1 回だけ出す。
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.core import approval_wait, settings, upgrades
from ndf.domains.ask import window_kind
from ndf.domains.hooks import organizer, tables
from ndf.domains.hooks.guards import butler, transfer
from ndf.domains.hooks.verdict import Verdict, advise

PHRASES = "hooks/approval-phrases.json"
NAME = "approval-words"
TEXT = (
    "【ndf-approval】会話の文だけでは承認にならない。「会話で送れば進む」と案内しない。今の設定で承認できる所: {place}。"
    f"別の所で受けたい・承認を減らしたいと人が言ったら Skill {approval_wait.APPROVAL_SKILL} を使う"
)
UNREAD = "設定を読めないので `ndf project approval` で確かめる"
_VIA = "project.branch_strategy.approval.via"
_GATE_AT = {window_kind.CLI: "AI が材料を見せて出す質問への回答", window_kind.SCREEN: "フロントの承認待ちの行"}


def means_approval(text: str, phrases: Mapping[str, Any]) -> bool:
    """承認かマージの意思を書いた文があるか。"""
    return any(
        any(re.search(p, s) for p in phrases["says"]) and not any(re.search(p, s) for p in phrases["excludes"])
        for s in transfer.sentences_of(text)
    )


def approval_place(project: Mapping[str, Any], window: str) -> str:
    """設定 `project` で、窓口 `window` の会話の人が承認できる所。形の壊れた設定なら、確かめるコマンド。"""
    try:
        wait = approval_wait.wait_of(project)
    except (LookupError, TypeError, AttributeError):
        return UNREAD  # 壊れた設定は確かめるコマンドを示す
    places = {
        None: "設定では承認を待たない。止まっているなら `ndf supervisor --status` で理由を読む",
        approval_wait.GATE: _GATE_AT[window],
        approval_wait.REVIEW: f"GitHub の PR の Approve（{settings.choices_of(_VIA)[approval_wait.REVIEW]}）",
        approval_wait.MERGE: "GitHub の PR のマージ（人のマージが承認を兼ねる）",
    }
    return places[wait] if wait in places else UNREAD


def _place_now(cwd: Optional[Path]) -> str:
    """メインディレクトリの設定で、この会話の人が承認できる所。"""
    main = settings.opened_from(cwd, os.environ).main
    assert main is not None  # 呼び手が `uses_ndf` で確かめている
    try:
        project = upgrades.folder_repo(main).project()
    except (upgrades.UpgradeError, OSError, ValueError):
        return UNREAD  # 読めない設定は確かめるコマンドを示す
    return approval_place(project, window_kind.kind_of(os.environ))


def check(ctx, svc) -> Optional[Verdict]:
    prompt = ctx.payload.get("prompt")
    if not isinstance(prompt, str) or butler.is_ndf_ai(ctx, svc):
        return None
    phrases = tables.load(PHRASES)
    if not any(means_approval(text, phrases) for text in transfer.said_texts(prompt)):
        return None
    cwd = Path(ctx.cwd) if ctx.cwd else None
    if not organizer.uses_ndf(cwd, os.environ):
        return None
    text = TEXT.format(place=_place_now(cwd))
    return advise(text) if svc.counter.first_time(NAME, text) else None
