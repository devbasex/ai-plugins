"""`AskUserQuestion` を止め、`ndf ask` で出し直させる guard（#6001・#6387）。

止めるのは、会話を起動したフロント（質問の受け手。人との窓口の判定 `window_kind` が `screen` を選ぶ）があるときの質問である。区分（`ndf-ask:`）の
付いた質問に加え、区分の無い質問とほかのプラグインの質問も止める。フロントから回答できない質問で会話が止まるのを防ぐためである。
承認ゲート（`ndf-gate:`）の質問も止め、`ndf run` の承認待ちとしてフロントに出す道（`ndf supervisor --status` の承認の行と、
`ndf supervisor --approve`・`--reject`）を案内する（#6475）。複数を選ぶ質問は `ndf ask` が受けないので、標準のまま通す。

フロントが無い会話では、質問の形が「選ぶだけ」の段階（ビギナーモード）の利用者への質問だけを見て、1 回に 2 つ以上の質問・選択肢が 2〜3 でない
質問・複数を選ぶ質問を止める（#6701。設計は docs/ndf/detail/beginner-mode.md の「質問の形」）。

`ndf ask` で出せないときに質問できない状態を作らないよう、同じ質問の拒否は束ね役（`dispatch`）が数え、上限の後は通す。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ndf.core import settings
from ndf.domains.ask import beginner_stage, window_kind
from ndf.domains.hooks.guards import ask
from ndf.domains.hooks.verdict import Verdict, deny
from ndf.domains.records import reading_decide
from ndf.domains.relay import signals

REASON = (
    "この会話には質問の受け手（フロント）がある。区分の付いた質問は AskUserQuestion でなく `ndf ask open --language <言語>` で出し直す"
    "（材料を JSON で標準入力へ渡す。source は {source}。書き方は Skill decision-request の「`ndf ask` で聞く」）。"
    "`ndf ask` が失敗して出せないときだけ、同じ質問を通るまで AskUserQuestion で呼び直す。"
)
UNSORTED_REASON = (
    "この会話には質問の受け手（フロント）があり、AskUserQuestion の質問はフロントから回答できず会話が止まる。"
    "`ndf ask open --language <言語>` で出し直す（材料を JSON で標準入力へ渡す。source は Skill decision-request の区分の表から"
    "`ndf-ask:<名前>` を選ぶ。書き方は同じ Skill の「`ndf ask` で聞く」）。"
    "`ndf ask` が失敗して出せないときだけ、同じ質問を通るまで AskUserQuestion で呼び直す。"
)

GATE_REASON = (
    "この会話には質問の受け手（フロント）があり、承認ゲート（{source}）を AskUserQuestion で問わない。"
    "承認は `ndf run` の承認待ちとしてフロントに出る（`ndf supervisor --status` の asking の行の approval）。"
    "問わずに応答を終え、フロントの回答が `ndf supervisor --approve`・`--reject` で届くのを待つ"
    "（道は Skill development-workflow の references/asking.md の「フロントがある会話」）。"
)
CHOOSE_ONE_REASON = (
    "この利用者の段階では、質問は 1 回に 1 つ、選択肢は {least}〜{most} 個で、1 つを選ぶ形にする。"
    "質問が複数なら一番先に決めるものだけを聞き、選択肢を減らして出し直す。"
)


def _is_choosable(questions: list[Any]) -> bool:
    """1 回に 1 つで、選択肢が決まった数の、1 つを選ぶ質問か。"""
    if len(questions) != 1 or reading_decide.has_multi_select(questions):
        return False
    options = questions[0].get("options") if isinstance(questions[0], dict) else None
    return isinstance(options, list) and beginner_stage.LEAST_OPTIONS <= len(options) <= beginner_stage.MOST_OPTIONS


def _in_conversation(ctx) -> Optional[Verdict]:
    """フロントが無い会話の質問。質問の形が「選ぶだけ」の段階の利用者へ、読み切れない形の質問を出さない。"""
    questions = ctx.tool_input.get("questions")
    if not isinstance(questions, list) or _is_choosable(questions):
        return None
    cwd = Path(ctx.cwd) if ctx.cwd else None
    row = settings.read_leniently(lambda: beginner_stage.stage_row(settings.opened_from(cwd, ctx.env), in_hook=True), None)
    if not beginner_stage.is_choose_one(row):
        return None
    reason = CHOOSE_ONE_REASON.format(least=beginner_stage.LEAST_OPTIONS, most=beginner_stage.MOST_OPTIONS)
    return deny(reason, key=reading_decide.question_key(questions))


def check(ctx, svc) -> Optional[Verdict]:
    if svc.decided:  # 前の guard（子どもの会話の kids-ask）が止めた質問に、別の出し方を重ねて返さない
        return None
    if window_kind.asks_in_conversation(ctx.env):
        return _in_conversation(ctx)
    source, questions = (signals.question_source(ctx.tool_input), ctx.tool_input.get("questions"))
    kind = ask.kind_of(source)
    if not isinstance(questions, list) or reading_decide.has_multi_select(questions):
        return None
    reasons = {ask.GATE: GATE_REASON, ask.ASK: REASON}
    reason = reasons[kind].format(source=source) if kind in reasons else UNSORTED_REASON
    return deny(reason, key=reading_decide.question_key(questions))
