"""子どものセッション（設定 `kids.stage`）で、見守る人が決めることを `AskUserQuestion` で子どもに聞かせない guard（#7510）。

`AskUserQuestion` は会話の相手（子ども）に出るので、子どもに出してよい区分（`ndf.domains.ask.kids`）の質問だけを通す。区分の無い質問と
承認ゲートも止める。拒否は数えず（guard の表の `deny_key` が `none`）、何度呼び直しても通さない。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from ndf.core import settings
from ndf.domains.ask import kids
from ndf.domains.hooks.verdict import Verdict, deny
from ndf.domains.relay import signals

REASON = (
    "この会話の相手は子どもなので、この質問は AskUserQuestion で出さない。作品の中で戻せること（マージする・前のバージョンに戻す・やり直す）なら、"
    f"metadata.source を {kids.OWN_WORK} にして聞く。ほかは `ndf ask open --language <言語>` で出す（材料を JSON で標準入力へ渡す。見守る人に届く）。"
    "見守る人の回答が来るまで、その操作をしない。リリースの承認は問わずに、見守る人の回答を待つ"
)


def check(ctx, svc) -> Optional[Verdict]:
    opened = settings.opened_from(Path(ctx.cwd) if ctx.cwd else None, ctx.env)
    source = signals.question_source(ctx.tool_input)
    audience = settings.read_leniently(lambda: kids.audience_of(opened, source), None)
    return deny(REASON) if audience == kids.GUARDIAN else None
