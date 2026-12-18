"""まだ受け取っていない `ndf ask` の回答を会話へ渡す guard（#6001・#6451）。

会話を再開した SessionStart と、次の Stop・UserPromptSubmit で渡す。`ndf ask wait` を張らずに回答が来ても、会話が回答を
知らないまま進まないようにする（#6451）。Stop は変更要求で続けさせて回答を渡す。変更要求の上限の後は会話へ渡せないので
受け取らず、次の機会に残す。渡す回答には受け取ったマーカーを付けるので、2 回は渡さず、`ndf ask wait` も受け取り済みと返す。
"""

from __future__ import annotations

from typing import Optional

from ndf.domains.ask import files
from ndf.domains.hooks.verdict import Verdict, advise, pushback

HEAD = (
    "会話が止まっている間に、`ndf ask` の質問へ回答が来ていた。回答に従って続きを始める"
    "（`ndf ask wait` は打たない。質問の全文は `ndf ask show <ID>`）。"
)
# Stop と UserPromptSubmit で渡すときの頭の文（会話は止まっていない）
LATE_HEAD = (
    "`ndf ask` の質問へ回答が来ていたが、まだ受け取っていなかった。回答に従って続ける"
    "（`ndf ask wait` は打たない。質問の全文は `ndf ask show <ID>`）。"
)


def check(ctx, svc) -> Optional[Verdict]:
    source = ctx.payload.get("source")  # SessionStart だけが持つ。再開のほかの起動は待ちが動いている
    if source is not None and source != "resume":
        return None
    stopping = ctx.event == "Stop"
    if stopping and not svc.counter.pushback_left():
        return None
    found = files.receive_answers(svc.state_dir, ctx.session_id)
    if not found:
        return None
    text = "\n".join(
        [HEAD if source else LATE_HEAD, *(f"- 質問 {q['id']}「{q['question']}」への回答: {files.said(q['answer'])}" for q in found)]
    )
    return pushback(text, {"received": [q["id"] for q in found]}) if stopping else advise(text)
