"""端末の会話の `AskUserQuestion` で人が選んだ設定の値を、設定の選択の記録に残す guard（#7665。#7649 の決定 7）。

見るのは区分 `ndf-ask:setting` の質問だけで、`ndf ask open` が返した入力のまま聞いた質問の回答を、`tool_response` から読む
（`ask.conversation`）。会話が回答をそのまま受けるので、受け取ったマーカーも書く。残せなければ、人が自分の端末で回答する道を AI へ伝える。

`AskUserQuestion` の入力は、選ばれた回答を載せる欄 `answers` を持つ。AI がそこに書いた文を人の回答と取り違えないよう、聞く前に止める。
人のいない実行の回答は、起動したプログラムが返すので記録しない。

提案を選ぶ質問（区分 `ndf-ask:proposal`。`ask.proposal_ask`。#7895）の回答も、同じ決まりで記録する。`ndf ask show` が返した入力と同じ質問だけを
読み、1 件でも足りないか読み取れなければ記録しない。1 件ずつ聞く利用者では、全部そろったときに質問の回答にする。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from ndf.core import settings
from ndf.domains.ask import beginner_stage, conversation, files, proposal_ask, window_kind
from ndf.domains.hooks.verdict import Verdict, advise, deny
from ndf.domains.relay import signals

PREFILLED = "回答は人が選ぶので、AskUserQuestion の入力に answers を書かない。`ndf ask` が返した metrics.ask_user_question をそのまま渡す"
RECORDED = "【ndf-ask】質問 {id} への人の回答を記録した。選択肢を選んだ回答なら、その値は `--choice {id}` を付けて 1 回だけ書ける"
NOT_RECORDED = (
    "【ndf-ask】設定の選択の記録を残していない。`ndf ask open` が返した metrics.ask_user_question をそのまま渡した、回答を待つ質問の"
    "回答だけを記録する。人が自分の端末（AI の会話の外）で `ndf ask answer <質問の ID> --option <選択肢の名前>` を打つよう伝える"
)

PROPOSAL_RECORDED = "【ndf-ask】提案を選ぶ質問 {id} への人の回答を記録した: {said}"
PROPOSAL_NEXT = "【ndf-ask】提案 {number} への人の回答を記録した。残りの提案は、`ndf ask show {id}` が返す metrics.ask_user_question をそのまま渡して聞く"
PROPOSAL_NOT_RECORDED = (
    "【ndf-ask】提案への回答を記録していない: {why}。質問は回答を待っている。`ndf ask show <質問の ID>` が返す metrics.ask_user_question を"
    "そのまま渡して聞き直すか、人が自分の端末（AI の会話の外）で `ndf ask answer` を打つよう伝える"
)


def check(ctx, svc) -> Optional[Verdict]:
    source = signals.question_source(ctx.tool_input)
    if source not in (files.SETTING, proposal_ask.SOURCE) or window_kind.unattended(ctx.env):
        return None
    if ctx.event == "PreToolUse":
        return deny(PREFILLED) if "answers" in ctx.tool_input else None
    opened = settings.opened_from(Path(ctx.cwd) if ctx.cwd else None, ctx.env)
    return (_record_setting if source == files.SETTING else _record_proposal)(ctx, svc, opened)


def _record_setting(ctx, svc, opened) -> Verdict:
    folder = files.questions_folder(svc.state_dir)
    question = conversation.find_asked(folder, opened.main, ctx.tool_input) if opened.main is not None else None
    answer = conversation.chosen_answer(question, ctx.tool_input, ctx.payload.get("tool_response")) if question is not None else None
    if question is None or answer is None:
        return advise(NOT_RECORDED)
    if not files.publish_record(files.question_file(folder, files.SETTLED, question["id"]), {files.ANSWERED: answer}):
        return advise(NOT_RECORDED)
    files.receive(folder, question["id"])
    return advise(RECORDED.format(id=question["id"]))


def _record_proposal(ctx, svc, opened) -> Verdict:
    folder = files.questions_folder(svc.state_dir)
    row = settings.read_leniently(lambda: beginner_stage.stage_row(opened, in_hook=True), None)
    by_step = beginner_stage.is_choose_one(row)
    waiting = files.waiting_questions(svc.state_dir, opened.main) if opened.main is not None else []
    for question in filter(proposal_ask.is_proposal, waiting):
        step = proposal_ask.next_number(folder, question) if by_step else None
        plain = question.get(files.PLAIN)
        shown = question if plain is None else {**question, **plain}
        if proposal_ask.asking_input(shown, step)["questions"] == ctx.tool_input.get("questions"):
            return _keep_proposal(folder, question, shown, step, ctx.payload.get("tool_response"))
    return advise(PROPOSAL_NOT_RECORDED.format(why="回答を待つ質問の入力と違う"))


def _keep_proposal(folder, question, shown, step, tool_response) -> Verdict:
    by = conversation.BY
    try:
        found = proposal_ask.read_conversation(shown, step, tool_response)
        answer = proposal_ask.whole_answer(question, found) if step is None else proposal_ask.keep_step(folder, question, found, by)
    except ValueError as exc:
        return advise(PROPOSAL_NOT_RECORDED.format(why=exc))
    if answer is None:
        return advise(PROPOSAL_NEXT.format(id=question["id"], number=step))
    settled = files.question_file(folder, files.SETTLED, question["id"])
    if not files.publish_record(settled, {files.ANSWERED: {**answer, "by": by, "at": files.now()}}):
        return advise(PROPOSAL_NOT_RECORDED.format(why="質問は先に終わっている"))
    if question["session"] is not None:  # 会話の外が出した質問の回答は、出した側（計画）が受け取る
        files.receive(folder, question["id"])
    return advise(PROPOSAL_RECORDED.format(id=question["id"], said=files.said(answer)))
