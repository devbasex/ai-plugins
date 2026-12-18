"""`AskUserQuestion` を止め、`ndf ask` で出し直させる guard（#6001・#6387）。

止めるのは、会話を起動した画面（質問の受け手。環境変数のキー `ask-screen`）があるときの質問である。区分（`ndf-ask:`）の
付いた質問に加え、区分の無い質問とほかのプラグインの質問も止める。画面から回答できない質問で会話が止まるのを防ぐためである。
次の質問は標準のまま通す。

- 承認ゲート（`ndf-gate:`）の質問と、複数を選ぶ質問。`ndf ask` が受けない

`ndf ask` で出せないときに質問できない状態を作らないよう、同じ質問の拒否は束ね役（`dispatch`）が数え、上限の後は通す。
"""

from __future__ import annotations

from typing import Optional

from ndf import identity
from ndf.domains.hooks.guards import ask
from ndf.domains.hooks.verdict import Verdict, deny
from ndf.domains.records import reading_decide
from ndf.domains.relay import signals

REASON = (
    "この会話には質問の受け手（画面）がある。区分の付いた質問は AskUserQuestion でなく `ndf ask open` で出し直す"
    "（材料を JSON で標準入力へ渡す。source は {source}。書き方は Skill decision-request の「`ndf ask` で聞く」）。"
    "`ndf ask` が失敗して出せないときだけ、同じ質問を通るまで AskUserQuestion で呼び直す。"
)
UNSORTED_REASON = (
    "この会話には質問の受け手（画面）があり、AskUserQuestion の質問は画面から回答できず会話が止まる。"
    "`ndf ask open` で出し直す（材料を JSON で標準入力へ渡す。source は Skill decision-request の区分の表から"
    "`ndf-ask:<名前>` を選ぶ。書き方は同じ Skill の「`ndf ask` で聞く」）。"
    "`ndf ask` が失敗して出せないときだけ、同じ質問を通るまで AskUserQuestion で呼び直す。"
)


def check(ctx, svc) -> Optional[Verdict]:
    if not ctx.env.get(identity.env_name("ask-screen")):
        return None
    source, questions = signals.question_source(ctx.tool_input), ctx.tool_input.get("questions")
    kind = ask.kind_of(source)
    if kind == ask.GATE or not isinstance(questions, list):
        return None
    if reading_decide.has_multi_select(questions):
        return None
    reason = REASON.format(source=source) if kind == ask.ASK else UNSORTED_REASON
    return deny(reason, key=reading_decide.question_key(questions))
