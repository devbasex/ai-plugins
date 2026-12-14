"""会話を再開したとき、止まっている間に届いた `ndf ask` の回答を会話へ渡す guard（#6001）。

渡す回答には受け取ったマーカーを付けるので、次の再開では渡さず、`ndf ask wait` も受け取り済みと返す。
"""

from __future__ import annotations

from typing import Optional

from ndf.domains.ask import files
from ndf.domains.hooks.verdict import Verdict, advise

HEAD = (
    "会話が止まっている間に、`ndf ask` の質問へ回答が来ていた。回答に従って続きを始める"
    "（`ndf ask wait` は打たない。質問の全文は `ndf ask show <ID>`）。"
)


def check(ctx, svc) -> Optional[Verdict]:
    if ctx.payload.get("source") != "resume":  # 会話の ID を引き継いで起動し直したときだけ。ほかは待ちが動いている
        return None
    found = files.receive_answers(svc.state_dir, ctx.session_id)
    if not found:
        return None
    return advise("\n".join([HEAD, *(f"- 質問 {q['id']}「{q['question']}」への回答: {files.said(q['answer'])}" for q in found)]))
