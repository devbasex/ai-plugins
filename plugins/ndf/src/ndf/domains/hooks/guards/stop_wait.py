"""本文の待ちの guard（#2324・#4000）。

最後の応答が AskUserQuestion を使わずに本文で人の回答を待って終えたら変更を要求する。判定はルール（`reply_wait`）を
前に置き、ルールが待ちと読んだ本文はモデルを呼ばずに変更を要求する。ルールに当たらない本文だけを、呼ばない条件を
見たうえで軽いモデル（`reply_judge.ask`）へ渡す（#4000 の決定 1・5・6・10・11）。条件は詳細設計の「処理の手順」の
表の順に見て、最初に当たった 1 つを notes の `judge` に書く。本文は notes に入れない。

この会話が `ndf ask` で出した質問の回答をまだ受け取っていなければ、回答待ちの正しい終わりとして判定せずに通す（#6001）。
NDF が非対話で起動した AI の子（`NDF_AI_CHILD`）の応答は、人が回答しないので判定せずに通す（#5823）。
別の場所（ほかのセッション・レーン）の待ちを報告しただけの応答と、定型の結び（「引き続きよろしくお願いします。」）の前が
完了の報告だけの応答は、モデルを呼ばずに通す。見出しで承認・選択を明示的に求め、後に本文が続く応答（`heading_wait`）は
モデルの判定に従い、モデルを使えない Stop（Codex・休み・時間切れ・回答なしなど）ではルールの待ちとして変更を要求する。
モデルへ渡す本文が字数の上限で切られても、判定を委ねた見出しは先頭に残す。変更要求の上限の後はエントリポイントが
通して待ちの知らせを書く（確定仕様 ndf-rebuild.md の決定 92）。上限の後に変更要求を返すのは、待ちの知らせへ渡すためだけである。

並列開発計画のレーンの conductor が、最後に打った NDF のコマンドが返したターンを終える文（`core.actors.TURN_END`）
の要約を Markdown の引用で載せた応答は、ほかの判定より前に分ける（#5350 の決定 3・7）。判断の求めがあれば変更を要求し、
引用の外が報告だけなら通し、どちらとも決められなければ軽いモデルに問う。同じ待ちの 2 回目は会話を止める（`halt`）。
"""

from __future__ import annotations

import os
import time
from dataclasses import replace
from typing import Optional

from ndf.core import actors
from ndf.domains.ask import files
from ndf.domains.hooks import budget, reply_judge, reply_wait, tables
from ndf.domains.hooks.verdict import Verdict, passing, pushback

# 変更要求の文（#4000 の受け入れ条件 11・#5823）。10 系の `relay_lib/mark.py` の `WAIT_REASON` を出発点にした。質問の
# 出し方の決まりは写さず Skill `decision-request` を指す。`{matched}` はルールで止めたときだけ当たった文を入れ、軽いモデルで
# 止めたときは空にする
REASON = (
    "本文で人の回答を待って終えた{matched}。本文の質問は返事が漏れ、判断待ちのまま残る。"
    "判断を求めるなら AskUserQuestion で質問し直す（材料は本文に書いてよい。推奨を 1 番目の選択肢にする。Skill decision-request）。"
    "材料から 1 つに決まるなら問わずに決め、決めたことと理由を報告に書く。"
    "人の回答を待っていない（引用・ほかの場所の待ちの報告）なら、質問の形の文を書き換えて終える。"
)
# 同じ待ちの 2 回目の終える文つきの終わりで会話を止める理由（#5350 の決定 7）
HALT_REASON = (
    "同じ待ち（NDF の結果がターンを終える文を返した待ち）の報告で 2 回目のターンを終えた。待ちが解けると耐久ワークフローが"
    "起動し直すので、この会話を止める（stop-wait）"
)
# 計測と待ちの知らせへ渡す理由。応答の本文（当たった文）を含めない
LOGGED = "本文で人の回答を待って終えた（stop-wait）"
# 当たった文として変更要求の文に添える字数の上限（長い文は末尾を「…」で切る）
MATCHED_CHARS = 120
# 判定の子を起動するのに要る残りの秒の下限（詳細設計の「処理の手順」）
MIN_SECONDS = 0.5
# 上限の後でもモデルの wait のフラグがあれば変更要求を返す理由（待ちの知らせへ渡す。決定 5）
_AFTER_LIMIT = ("skip:no_prose", "skip:limit")
# 締め切りの時計（`svc.deadline` と同じ基準）と、休みのマーカーの時計（別のプロセスと分け合う）。テストで差し替える
monotonic = time.monotonic
wall = time.time


def reason(matched: tuple[str, ...] = ()) -> str:
    """変更要求の文。`matched`（ルールが当たった文）があれば先頭の 1 文を「当たった文」として添え、無ければ括弧ごと省く。"""
    if not matched:
        return REASON.format(matched="")
    first = " ".join(matched[0].split())
    if len(first) > MATCHED_CHARS:
        first = first[: MATCHED_CHARS - 1] + "…"
    return REASON.format(matched=f"（当たった文:「{first}」）")


def _judge_notes(judge: str, judged: Optional[reply_judge.Judged] = None, reply: Optional[str] = None) -> dict:
    """notes の組み立て。`reply` が None なら入れない。判定の結果が無ければ時間と呼び出しの数は 0。"""
    notes: dict = {"judge": judge, "judge_ms": round(judged.ms, 3) if judged else 0, "judge_calls": judged.calls if judged else 0}
    if reply is not None:
        notes = {"reply": reply, **notes}
    return notes


def _result(
    reply: Optional[str],
    judge: str,
    wait: bool,
    judged: Optional[reply_judge.Judged] = None,
    matched: tuple[str, ...] = (),
) -> Verdict:
    """判定と notes。`reply` が None（ルールを当てていない）なら notes に入れない。`matched` はルールで止めたときだけ渡す。

    当たった文は会話へ返す `reason` にだけ入れ、計測と待ちの知らせへ渡す `logged` は本文を含まない固定の文にする。
    """
    notes = _judge_notes(judge, judged, reply)
    return replace(pushback(reason(matched), notes), logged=LOGGED) if wait else passing(**notes)


def _quick_skip(ctx, svc, text: str, background: bool = True) -> Optional[str]:
    """`/proc` も時計も読まずに分かる、モデルを呼ばない理由。無ければ None。`background` が偽ならバックグラウンドの作業を見ない。"""
    if not text:
        return "skip:no_prose"
    if background and ctx.background_tasks:
        return "skip:background"
    if ctx.runtime not in reply_judge.judge_setting("runtimes"):
        return "skip:runtime"
    if not svc.counter.pushback_left():
        return "skip:limit"
    if svc.decided:
        return "skip:decided"
    if reply_judge.resting(svc.state_dir, wall()):
        return "skip:rest"
    return None


def _judge_seconds(ctx, svc) -> float:
    """判定に使える秒: 締め切りから余白を 1 回だけ引いた残りと、設定の秒の小さい方。予算が無ければ 0。"""
    found = budget.budget_for(ctx.runtime, ctx.event)
    if found is None:
        return 0.0
    return min(svc.deadline - found.margin - monotonic(), float(reply_judge.judge_setting("seconds")))


def _ask_model(svc, text: str, seconds: float) -> tuple[str, bool, Optional[reply_judge.Judged]]:
    """親の起動を確かめてからモデルへ問う。返りは（`judge`, 変更要求か, 判定の結果）。"""
    launch = reply_judge.parent_launch(os.environ, os.getpid())
    if launch is None:
        return "skip:endpoint", False, None
    if reply_judge.endpoint_resting(svc.state_dir, wall(), os.environ, launch):
        return "skip:rest", False, None
    judged = reply_judge.ask(text, seconds, os.environ, launch)
    if judged.kind == "wait":
        svc.counter.mark_model_wait()
        return "model", True, judged
    if judged.kind == "report":
        return "model", False, judged
    reply_judge.mark_rest(svc.state_dir, str(judged.failure), wall(), os.environ, launch)
    return f"fallback:{judged.failure}", False, judged


def _signal_key(ctx) -> Optional[str]:
    """終える文の分岐に入る待ちのキー（決定 3 の「終える文の対応付け」）。入らなければ None。

    レーンの会話で、最後の Tool の結果が `summary` に終える文を持つ NDF の結果で、応答の Markdown の引用がその要約を含むときの、
    その結果の `tool_use_id`。改行と空白の違いは見ない（引用の折り返しで外れないため）。"""
    if not actors.relay_plan(os.environ) or ctx.last_tool_result is None:
        return None
    key, text = ctx.last_tool_result
    lines = [line for line in text.strip().splitlines() if line.strip()]
    found = tables.json_object(lines[-1]) if lines else None
    summary = found.get("summary") if found else None
    if not isinstance(summary, str) or actors.TURN_END not in summary:
        return None
    quoted = "".join(line.strip().lstrip(">") for line in ctx.last_reply.splitlines() if line.strip().startswith(">"))
    return key if "".join(summary.split()) in "".join(quoted.split()) else None


def _lane_pass(svc, key: str, judge: str, judged: Optional[reply_judge.Judged] = None) -> Verdict:
    """レーンの待ちの報告を通す。マーカーが同じ待ちのキーなら会話を止め、違えばマーカーの候補（`lane_wait`）を添えて通す（決定 7）。

    マーカーは置かない。束ね役（`dispatch.run`）が、全 guard を束ねた最終の判定がターンを終えるときだけ置く。"""
    if svc.counter.lane_waited() == key:
        return Verdict("halt", reason=HALT_REASON, notes=_judge_notes("stop:lane_wait_again"))
    return passing(**_judge_notes(judge, judged), lane_wait=key)


def _lane_signal(ctx, svc, key: str) -> Verdict:
    """終える文つきのレーンの応答の判定（決定 3）。判断の求め → 報告だけ → 上限 → 軽いモデルの順に見る。"""
    lines = ctx.reply_prose_lines
    if reply_wait.asks_user(lines):
        return _result(None, "rule:lane_ask", True)
    if reply_wait.lane_report_only(lines):
        return _lane_pass(svc, key, "skip:lane_wait")
    if svc.counter.usable and not svc.counter.pushback_left():
        # 上限は束ね役が通して待ちの知らせを書く。モデルを呼ばない
        return _result(None, "skip:limit", True)

    def unsure(judged: Optional[reply_judge.Judged] = None) -> Verdict:
        """モデルで決められないときは止めて確かめさせる。"""
        return _result(None, "rule:lane_unsure", True, judged)

    text = reply_judge.judge_text(ctx.last_reply, ctx.reply_code_lines, int(reply_judge.judge_setting("max_chars")))
    if _quick_skip(ctx, svc, text, background=False) is not None:
        return unsure()
    seconds = _judge_seconds(ctx, svc)
    if seconds < MIN_SECONDS:
        return unsure()
    judge, wait, judged = _ask_model(svc, text, seconds)
    if judge != "model":
        return unsure(judged)
    return _result(None, judge, True, judged) if wait else _lane_pass(svc, key, judge, judged)


def check(ctx, svc) -> Verdict:
    # NDF が非対話で起動した AI の子（コントラクト domains/env.json の `NDF_AI_CHILD`）。子の応答を読むのは呼んだ側で、人は
    # 回答しない。2026-12-04〜12 の変更要求の誤検知の型（呼んだ側への「次にすること」）から足した（#5823）
    if ctx.env.get("NDF_AI_CHILD"):
        return _result(None, "skip:ai_child", False)
    key = _signal_key(ctx)
    if key is not None:
        return _lane_signal(ctx, svc, key)
    if not ctx.has_reply_prose:
        return _result("none", "skip:empty", False)
    if ctx.asked_this_turn:
        return _result(None, "skip:asked", False)
    if files.unreceived_questions(svc.state_dir, ctx.session_id):
        return _result(None, "skip:ask_open", False)
    # ルールだけで決まる判定: 本文の種類 → （`judge`, 変更要求か）
    by_rule = {
        "elsewhere_wait": ("skip:elsewhere", False),
        "closing_report": ("skip:closing", False),
        "prose_wait": ("rule", True),
    }
    kind = ctx.last_reply_kind
    reading = ctx.reply_reading
    if kind in by_rule:
        # ルールで止めたときだけ当たった文を添える
        return _result(kind, *by_rule[kind], matched=reading.matched)
    # 見出しで承認・選択を明示的に求める本文（`heading_wait`）は、モデルを使えない Stop ではルールの待ちとして変更を要求する
    rule_wait = kind == "heading_wait"
    # ルールの待ちとして止めるときだけ当たった見出しを添える（モデルの wait で止めたときは添えない）
    heading = reading.matched if rule_wait else ()
    keep = reading.delegated
    text = reply_judge.judge_text(ctx.last_reply, ctx.reply_code_lines, int(reply_judge.judge_setting("max_chars")), keep)
    skipped = _quick_skip(ctx, svc, text)
    if skipped is not None:
        waited = skipped in _AFTER_LIMIT and not svc.counter.pushback_left() and svc.counter.model_waited()
        return _result(kind, skipped, waited or rule_wait, matched=heading)
    seconds = _judge_seconds(ctx, svc)
    if seconds < MIN_SECONDS:
        return _result(kind, "skip:time", rule_wait, matched=heading)
    judge, wait, judged = _ask_model(svc, text, seconds)
    return _result(kind, judge, wait or (rule_wait and judge != "model"), judged, matched=heading if judge != "model" else ())
