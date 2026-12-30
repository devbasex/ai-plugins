"""端末の会話の `AskUserQuestion` で人が選んだ設定の値を、設定の選択の記録に残す guard（#7665。#7649 の決定 7）。

見るのは区分 `ndf-ask:setting` の質問だけで、`ndf ask open` が返した入力のまま聞いた質問の回答を、`tool_response` から読む
（`ask.conversation`）。会話が回答をそのまま受けるので、受け取ったマーカーも書く。残せなければ、人が自分の端末で回答する道を AI へ伝える。

`AskUserQuestion` の入力は、選ばれた回答を載せる欄 `answers` を持つ。AI がそこに書いた文を人の回答と取り違えないよう、聞く前に止める。
人のいない実行の回答は、起動したプログラムが返すので記録しない。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from ndf.core import settings
from ndf.domains.ask import conversation, files, window_kind
from ndf.domains.hooks.verdict import Verdict, advise, deny
from ndf.domains.relay import signals

PREFILLED = (
    "設定の値は人が選ぶので、AskUserQuestion の入力に answers を書かない。`ndf ask open` が返した metrics.ask_user_question をそのまま渡す"
)
RECORDED = "【ndf-ask】質問 {id} への人の回答を記録した。選択肢を選んだ回答なら、その値は `--choice {id}` を付けて 1 回だけ書ける"
NOT_RECORDED = (
    "【ndf-ask】設定の選択の記録を残していない。`ndf ask open` が返した metrics.ask_user_question をそのまま渡した、回答を待つ質問の"
    "回答だけを記録する。人が自分の端末（AI の会話の外）で `ndf ask answer <質問の ID> --option <選択肢の名前>` を打つよう伝える"
)


def check(ctx, svc) -> Optional[Verdict]:
    if signals.question_source(ctx.tool_input) != files.SETTING or window_kind.unattended(ctx.env):
        return None
    if ctx.event == "PreToolUse":
        return deny(PREFILLED) if "answers" in ctx.tool_input else None
    opened = settings.opened_from(Path(ctx.cwd) if ctx.cwd else None, ctx.env)
    folder = files.questions_folder(svc.state_dir)
    question = conversation.find_asked(folder, opened.main, ctx.tool_input) if opened.main is not None else None
    answer = conversation.chosen_answer(question, ctx.tool_input, ctx.payload.get("tool_response")) if question is not None else None
    if question is None or answer is None:
        return advise(NOT_RECORDED)
    if not files.publish_record(files.question_file(folder, files.SETTLED, question["id"]), {files.ANSWERED: answer}):
        return advise(NOT_RECORDED)
    files.receive(folder, question["id"])
    return advise(RECORDED.format(id=question["id"]))
