"""引継ぎの後に人の入力を待っていた会話へ、人の最初の文と一緒に引継ぎ文書を渡す guard（`relay-hold`。#6850）。

`ndf relay handoff --switch --hold` で切り替えた会話は、最初の入力なしで始まり、引継ぎを知らない。人の文はそのまま会話へ入り、
この guard は続ける引継ぎ文書を添えて、待っているしるし（`signals.HOLD_FILE`）を消す。会話が応答して止まれば、計画の見張りは
ふつうの会話と同じく Stop の起床の hook が張る。
"""

from __future__ import annotations

from typing import Optional

from ndf.domains.hooks.verdict import Verdict, advise
from ndf.domains.relay import signals

TEXT = (
    "この会話は、前の会話から引き継いで人の入力を待っていた。前の会話の引継ぎ文書は {doc} にある。"
    "先に読んで状態を戻し、その続きとして今の利用者の文に応える。計画の窓口の会話なら、ndf supervisor --status で今の状態も読む。"
    "計画の見張りは会話が止まったときに hook が張るので、自分では張らない（--status が見張りは付かないと言うときだけ、"
    "ndf supervisor --wait を自分で背景で打つ）"
)


def check(ctx, svc) -> Optional[Verdict]:
    directory, launch = signals.relay_dir(ctx.env), signals.relay_launch(ctx.env)
    if directory is None or launch is None:
        return None
    doc = signals.held_doc(directory)
    if doc is None or signals.current_launch(directory) != launch:
        return None
    signals.drop(directory, signals.HOLD_FILE)
    return advise(TEXT.format(doc=doc))
