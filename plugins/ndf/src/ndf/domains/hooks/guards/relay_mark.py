"""中継のマーカーの guard（#1877・#2438・#4049）。

中継の下で最後の応答が次のセグメントのブロック（囲みの名前は表の `params.fence`）を持てば、次のセグメントのマーカー
（`next.json`）を書く。`/goal` の続き（`stop_hook_active` が真）でも同じに書く。作業が残る間はマーカーを書かずに
変更要求、終わるのを待たせる（変更要求はセッションの数え手が利用者の入力ごとに数える）。監視だけが残るならマーカーを書く
（次のセグメントを始めるラッパーが、子とともに監視を止める。作業と監視の分け方は `relay_busy.row_kind`）。
一覧を観測できなかった Stop では、起動ごとの記録に作業が残る間、同じくマーカーを書かずに変更要求する（記録が無ければ書く）。

ラッパーの子でない claude（子のシェルから起動した `claude`）の Stop では、中継の環境を継いでいても何もしない（#7709）。

中継の下では、どの戻りより前に活動（バックグラウンドの作業の一覧とセッション）を `activity.json` へ書く（#4036）。入力の
`background_tasks` は正規化の前の値を渡し、明示の空のリストと観測できなかった値を分けて残す。終えた応答の
`uuid`（会話の記録の最後の `assistant`）も残し、読む側はそれで今の応答の記録かを確かめる。`uuid` は一覧がリストのときだけ
読み、観測できなかったときは `reply` を `null` にする（読む側は `tasks` が `null` の記録を使わないので、会話の記録を開かない）。

続けて、子の会話の Stop では作業と監視の件数を起動ごとの記録へ書く（#4049）。一覧が無い Stop と、開始が記録されない環境
（`relay-busy` を止めた環境）では書かない。開始の記録が無いまま 0 件を書くと、ラッパーが作業を抱えた子を止めうる。

最後の応答にブロックが無くても、今の利用者の入力の後にメインディレクトリの引継ぎ文書を書き、その文書がブロックを持ち、
文脈の量が判断開始の値以上なら、区切るつもりでブロックを写し忘れたとみなし、ブロックを出すよう利用者の入力ごとに 1 回だけ
変更要求する（#6529）。応答の文面では決めない。引継ぎ文書を書いただけ・作業の報告は、このどれかが欠けるので変更要求しない。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from ndf.domains.hooks import tables
from ndf.domains.hooks.guards import context_limit, relay_busy
from ndf.domains.hooks.transcript_tail import WRITE_TOOLS, context_tokens, written_since_prompt
from ndf.domains.relay import blocks, signals
from ndf.domains.hooks.verdict import Verdict, passing, pushback


def check(ctx, svc) -> Verdict | None:
    directory = signals.relay_dir(ctx.env)
    if directory is None:
        return None
    other, claude_pid = _moved_claude(ctx, directory)
    if other:
        return None
    tasks = ctx.payload.get("background_tasks")
    counted, notes = _write_stop(ctx, directory, tasks, claude_pid)
    block = blocks.last_block(ctx.last_reply, svc.params["fence"]) if ctx.last_reply else None
    if block is None:
        return _unsent(ctx, svc, notes)
    return _mark(ctx, directory, block, counted if counted is not None else _remaining(ctx, directory, tasks), tasks, notes)


def _moved_claude(ctx, directory: Path) -> tuple[bool, Optional[int]]:
    """起動のときと違う会話の ID の Stop が（ラッパーの子でない claude のものか, 書いた claude の pid）（#7709）。

    子のシェルから起動した `claude` も中継の環境を継ぐので、自動要約で ID が替わった子とは、親のプロセスをたどって見分ける。
    起動のときの ID のままの Stop ではたどらない。見分けられなければ、ラッパーの子の Stop として記録を書く（ラッパーは pid が自分の子と同じ記録だけを追う）。
    """
    if ctx.session_id == signals.relay_session(ctx.env):
        return False, None
    from ndf.domains.relay import procinfo  # プロセスを読む部品は、ID が違う Stop でだけ読む（ふだんの応答の終わりを遅くしない）

    found, wrapper = procinfo.first_claude(os.getpid()), signals.wrapper_pid(directory)
    if found is None:
        return False, None
    return wrapper is not None and found[1] != wrapper, found[0]


# 引継ぎ文書を書いてブロックを出さなかった応答へ変更要求した回数を数える数え手の `counts` のキー（利用者の入力ごとに 1 回）
UNSENT_KEY = "relay-marker:unsent-handoff"


def _unsent(ctx, svc, notes: dict) -> Verdict:
    """ブロックの無い応答: この応答で書いた引継ぎ文書がブロックを持ち、文脈の量が判断開始の値以上なら 1 回だけ変更要求する。"""
    doc = _handoff_with_block(ctx, svc.params["fence"])
    if doc is None or svc.counter.bump(UNSENT_KEY) != 1:
        return passing(**notes)
    fence = svc.params["fence"]
    return pushback(
        f"この応答で引継ぎ文書（{doc}）を書いたが、応答に {fence} のブロックが無いため、次の会話へ切り替わらない。"
        f"会話を区切るなら、文書の {fence} のブロックを応答に写して終える。区切らないなら、そのまま終えてよい（もう変更要求しない）",
        {**notes, "unsent_handoff": True},
    )


def _handoff_with_block(ctx, fence: str) -> Optional[str]:
    """今の利用者の入力の後に書いた、メインディレクトリの引継ぎ文書のうちブロックを持つ最後のもの。

    書いた文書が無いか、文脈の量が判断開始の値未満なら None（会話の記録を読むのは中継の下のブロックの無い応答だけ）。
    文書は書いた後の今の中身を読む（Edit では書いた差分だけでは分からない）。読めない文書はブロックを持たないとみなす。
    """
    handoff_dir = context_limit.params()["handoff_dir"]
    written = written_since_prompt(ctx.transcript_tail, WRITE_TOOLS)
    docs = [p for p in written if context_limit.in_handoff(p, ctx.cwd, handoff_dir)]
    if not docs:
        return None
    tokens = context_tokens(ctx.transcript_tail)
    if tokens is None or tokens < context_limit.thresholds_of(ctx).decide_from:
        return None
    return next((doc for doc in reversed(docs) if _has_block(Path(ctx.cwd, doc), fence)), None)


def _has_block(path: Path, fence: str) -> bool:
    """文書がブロックを持つか。読めない文書は持たないとみなす（変更要求を足さず、前のとおり通す）。"""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 消えた・読めない文書には写すブロックが無い
        return False
    return blocks.last_block(text, fence) is not None


def _write_stop(ctx, directory: Path, tasks, claude_pid: Optional[int]) -> tuple[tuple[int, int] | None, dict]:
    """活動と起動ごとの記録を書く。起動ごとの記録へ書いた（作業の件数, 監視の件数）（書かない Stop は None）と、判定へ添える記録。"""
    # 一覧を観測できない（`tasks: null`）記録は読む側が使わないので、会話の記録を開いて uuid を読まない
    reply = ctx.last_reply_id if isinstance(tasks, list) else None
    signals.write_activity(directory, tasks, ctx.payload.get("session_id"), reply, signals.relay_launch(ctx.env), claude_pid)
    if not _counts(ctx, tasks):
        return None, {}
    work, monitors = _remaining(ctx, directory, tasks)
    return (work, monitors), {"relay_busy": relay_busy.record_count(ctx.env, ctx.session_id, work, "stop", monitors)}


def _mark(ctx, directory: Path, block: str, counted: tuple[int, int], tasks, notes: dict) -> Verdict:
    """次のセグメントのマーカーを書く。作業が残る間は書かずに変更要求し、残る作業の ID と種類を添える（#6290）。"""
    work, monitors = counted
    if work:
        return pushback(
            f"バックグラウンドの作業が {work} 件残っているため、次のセグメントへ切り替えない（{_which(tasks)}。"
            f"ほかに監視 {monitors} 件。監視は残っていてもよい）。"
            "作業が終わるのを待つか、必要の無い作業を止めてから、次のセグメントのブロックをもう一度書いて応答を終える",
            notes,
        )
    wait = float(tables.policy_value("hook.counter-lock", "seconds"))
    written = signals.write_next(directory, ctx.session_id, block, ctx.stop_hook_active, wait, signals.relay_launch(ctx.env))
    return passing(relay_next=written, goal_active=ctx.stop_hook_active, **notes)


def _which(tasks) -> str:
    """変更要求に添える、残る作業の「ID（種類）」の並び。一覧を観測できなかった Stop では分からないと書く。"""
    if not isinstance(tasks, list):
        return "この応答では作業の一覧を観測できず、ID と種類は分からない"
    return "残っている作業: " + "、".join(relay_busy.work_labels(tasks, relay_busy.table_params()))


def _remaining(ctx, directory: Path, tasks) -> tuple[int, int]:
    """残る（作業の件数, 監視の件数）。一覧を観測できなければ起動ごとの記録から読む。"""
    return relay_busy.work_count(tasks, relay_busy.table_params()) if isinstance(tasks, list) else _recorded(ctx, directory)


def _recorded(ctx, directory: Path) -> tuple[int, int]:
    """起動ごとの記録の（作業の件数, 監視の件数）。記録が無い・この会話のものでないなら 0 件。"""
    launch = signals.relay_launch(ctx.env)
    found = signals.read_busy(directory, launch, ctx.session_id) if launch is not None else None
    return (found[0], found[3]) if found is not None else (0, 0)


def _counts(ctx, tasks) -> bool:
    """起動ごとの記録へ件数を書く Stop か（子の会話で、一覧があり、`relay-busy` を止めていない）。"""
    off = tables.off_names(ctx.env)
    return isinstance(tasks, list) and relay_busy.is_child(ctx.env, ctx.session_id) and not tables.is_off(relay_busy.GUARD_NAME, off)
