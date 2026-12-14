"""区分つきの `AskUserQuestion` を止め、`ndf ask` で出し直させる guard（#6001）。

止めるのは、会話を起動した画面（質問の受け手。環境変数のキー `ask-screen`）があり、判断の区分（`ndf-ask:`）が付いた質問だけ
である。次の質問は標準のまま通す。

- 区分の無い質問と、ほかのプラグインの質問
- 承認ゲート（`ndf-gate:`）の質問と、複数を選ぶ質問。`ndf ask` が受けない
- 起動の設定の承認の質問。回答を `launch-answer` が `AskUserQuestion` の PostToolUse で記録する
- 計画のレーンと外のオーガナイザーのレーンの質問。`ask-forward` がオーガナイザーへ写す

`ndf ask` で出せないときに質問できない状態を作らないよう、同じ質問の拒否は束ね役（`dispatch`）が数え、上限の後は通す。
"""

from __future__ import annotations

from typing import Optional

from ndf import identity
from ndf.domains.hooks.guards import ask, launch_answer
from ndf.domains.hooks.verdict import Verdict, deny
from ndf.domains.records import reading_decide
from ndf.domains.relay import signals

REASON = (
    "この会話には質問の受け手（画面）がある。区分の付いた質問は AskUserQuestion でなく `ndf ask open` で出し直す"
    "（材料を JSON で標準入力へ渡す。source は {source}。書き方は Skill decision-request の「`ndf ask` で聞く」）。"
    "`ndf ask` が失敗して出せないときだけ、同じ質問を通るまで AskUserQuestion で呼び直す。"
)


def check(ctx, svc) -> Optional[Verdict]:
    if not ctx.env.get(identity.env_name("ask-screen")) or ask.lane_kind(ctx.env) is not None:
        return None
    source, questions = signals.question_source(ctx.tool_input), ctx.tool_input.get("questions")
    if ask.kind_of(source) != ask.ASK or not isinstance(questions, list):
        return None
    if reading_decide.has_multi_select(questions) or launch_answer.request_of(svc.state_dir, questions, ctx.session_id) is not None:
        return None
    return deny(REASON.format(source=source), key=reading_decide.question_key(questions))
