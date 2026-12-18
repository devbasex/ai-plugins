"""サブコマンド `ndf ask`: 判断の材料を持つ質問を出し、会話を止めずに回答を待つ（#5995）。

    ndf ask open [--file <JSON>]                        # 質問を標準入力かファイルの JSON で出す
    ndf ask wait <ID>                                   # 回答を待つ（会話が背景の Bash で打つ）
    ndf ask list [--all]                                # 回答を待っている質問を並べる（--all は終わったものも）
    ndf ask show <ID>                                   # 質問を 1 つ読む
    ndf ask answer <ID> [--option <名前>] [--note <文>]  # 回答する（検証リクエストは --step <番号>・--later も）
    ndf ask retract <ID> --reason <理由>                # 取り下げる

`open` は検証リクエスト（`kind` が `verification`。人にしかできない確認の手順。`verify`）も受ける。
`open` は必須の項目が欠けていれば、欠けた項目を返して質問を出さない。根拠の抜粋は参照先の実物から取る（`evidence`）。
画面を持つ受け手が無ければ（環境変数 `ask-screen` の行）質問を残さず、`AskUserQuestion` で聞くための入力を返す。
検証リクエストは画面が無くても残し、回答の仕方を結果の要約と `ndf supervisor --status` に出す。回答は人だけが記録する。
回答は承認の代わりにならない。マージとリリースの承認は `ndf run <番号> --approve`・`--reject` で行う。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

from ndf import cli, identity
from ndf.contracts import result
from ndf.core import places
from ndf.domains.ask import files, shape, store, verify
from ndf.domains.hooks import outbox

TOOL = cli.tool_of(__name__)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="判断の材料を持つ質問を出し、会話を止めずに回答を待つ")
    sub = p.add_subparsers(dest="action", required=True)
    opened = sub.add_parser("open", help="質問を JSON で受け、材料がそろっていれば出す")
    opened.add_argument("--file", metavar="JSON", help="質問の JSON のファイル（形は schemas/ask.schema.json の input）。省けば標準入力")
    listed = sub.add_parser("list", help="回答を待っている質問を、出した順に並べる")
    listed.add_argument("--all", action="store_true", help="回答済みと取り下げたものも並べる")
    sub.add_parser("show", help="質問を 1 つ読む").add_argument("id", help="質問の ID")
    answered = sub.add_parser("answer", help="質問に回答する。同じ回答を 2 回渡しても 1 回だけ効く")
    answered.add_argument("id", help="質問の ID")
    answered.add_argument("--option", metavar="名前", help="選んだ選択肢の名前")
    answered.add_argument("--note", metavar="文", help="回答の文。どの選択肢でもない回答は、これだけを渡す")
    answered.add_argument("--by", metavar="名前", help="回答した人の名前")
    answered.add_argument("--step", metavar="番号", type=int, help="検証リクエストの「期待と違う」で、違った手順の番号")
    answered.add_argument("--later", action="store_true", help="検証リクエストの「できない」の理由を「後で」にする")
    retracted = sub.add_parser("retract", help="質問を取り下げる。後から来た回答は受けない")
    retracted.add_argument("id", help="質問の ID")
    retracted.add_argument("--reason", metavar="理由", required=True, help="取り下げる理由")
    sub.add_parser("wait", help="回答が来るまで待つ。会話は背景の Bash で打ち、終わったら続きを始める").add_argument("id", help="質問の ID")
    return p


def _emit_questions(questions: list[dict[str, Any]], summary: str, *, following: Optional[dict[str, Any]] = None, **metrics: Any) -> int:
    metrics = {"ask_version": shape.shape_version(), **metrics}
    return result.emit(result.result(TOOL, result.OK, summary, items=questions, metrics=metrics, next=following))


def _emit_question(question: dict[str, Any], summary: str, **rest: Any) -> int:
    return _emit_questions([question], summary, **rest)


def _read_input(path: Optional[str]) -> Any:
    """質問の JSON。読めなければ `ValueError`。"""
    try:
        return json.loads(sys.stdin.read() if path is None else Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"質問の JSON を読めない: {exc}") from None


def _open_question(args: argparse.Namespace) -> int:
    try:
        given = _read_input(args.file)
    except ValueError as exc:
        return result.emit(result.stopped(TOOL, "invalid", str(exc)))
    if verify.is_request(given):
        return _open_request(given)
    bad = shape.problems(given)
    question = given
    if not bad:
        question, bad = shape.with_excerpts(given, Path.cwd())
    if bad:
        return _report_bad(bad)
    if not os.environ.get(identity.env_name("ask-screen")):
        why = "質問の受け手（画面）が無いので、質問を残していない。材料（items）を応答の本文に書いてから、metrics.ask_user_question を入力にして AskUserQuestion で聞く"
        return _emit_question(question, why, receiver="none", ask_user_question=shape.standard_question(question))
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    kept = store.keep_question(places.prepare("ndf-ask", Path.cwd()), question, places.main_dir(Path.cwd()), session)
    _notify_waiting(kept, session)
    why = f"質問 {kept['id']} を出した。next を Bash の run_in_background（timeout は 7200000）で打ち、回答が来たら続きを始める"
    return _emit_question(kept, why, following=_next_wait(kept["id"]), receiver="screen")


def _open_request(given: dict[str, Any]) -> int:
    """検証リクエストを出す。画面の有無にかかわらず残し、回答の仕方を要約に書く（会話が人へ伝える）。"""
    bad = shape.problems(given, shape.REQUEST)
    if bad:
        return _report_bad(bad)
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    kept = store.keep_question(places.prepare("ndf-ask", Path.cwd()), verify.stored(given), places.main_dir(Path.cwd()), session)
    _notify_waiting(kept, session)
    why = (
        f"検証リクエスト {kept['id']} を出した。人へ検証リクエストを出したことと回答の仕方を伝える: {verify.answer_guide(kept['id'])}。"
        "next を Bash の run_in_background（timeout は 7200000）で打ち、回答が来たら続きを始める"
    )
    return _emit_question(kept, why, following=_next_wait(kept["id"]), receiver="screen")


def _notify_waiting(question: dict[str, Any], session: Optional[str]) -> None:
    """AskUserQuestion の質問と同じ待ちの知らせを送信待ちへ書く。書けなくても、出した質問は取り消さない。"""
    payload = {"text": question["question"], "cwd": str(Path.cwd()), "session_id": session}
    try:
        outbox.notify(identity.load().state_dir, "question", payload, os.environ)
    except OSError:  # noqa: NDF401 ファイル: 知らせを書けなくても、質問は画面に並んでいる
        return


def _report_bad(bad: list[dict[str, str]]) -> int:
    missing = [row["name"] for row in bad if row["kind"] == shape.MISSING]
    lacks = f"欠けている必須の項目: {'・'.join(missing)}。" if missing else ""
    wrong = "。".join(f"{row['name']}: {row['reason']}" for row in bad if row["kind"] != shape.MISSING)
    metrics = {"ask_version": shape.shape_version(), "missing": missing}
    return result.emit(result.stopped(TOOL, "invalid", f"質問を出していない。{lacks}{wrong}", items=bad, metrics=metrics))


def _next_wait(ident: str) -> dict[str, Any]:
    return result.command(TOOL, "wait", ident)


def _list(folder: Path, every: bool) -> int:
    found = store.questions(folder, every)
    waiting = sum(q["state"] == store.WAITING for q in found)
    return _emit_questions(found, f"回答を待つ質問 {waiting} 件")


def _settle(folder: Path, ident: str, state: str, value: dict[str, Any]) -> int:
    particle, done = ("に", "回答した") if state == store.ANSWERED else ("を", "取り下げた")
    got = store.settle(folder, ident, state, value)
    if got.applied:
        return _emit_question(got.question, f"質問 {ident} {particle}{done}", applied=True)
    if got.same:
        return _emit_question(got.question, f"質問 {ident} は先に同じ内容で{done}。何も変えていない", applied=False)
    now = "回答済み" if got.question["state"] == store.ANSWERED else "取り下げ済み"
    return result.emit(result.stopped(TOOL, "precondition", f"質問 {ident} は{now}なので受けない", items=[got.question]))


def _answer_request(folder: Path, args: argparse.Namespace, question: dict[str, Any]) -> int:
    """検証リクエストに回答する。同じ回答を 2 回渡しても 1 回だけ効く。"""
    note = verify.LATER if args.later and args.option == verify.CANNOT and args.note is None else args.note
    if verify.ai_session(os.environ):
        return result.emit(result.stopped(TOOL, "refused", verify.HUMAN_ONLY))
    refused = verify.answer_problem(question, args.option, note, args.step)
    if refused is not None:
        return result.emit(result.stopped(TOOL, "invalid", refused))
    # 対象の Issue は、回答を記録した後に ndf supervisor がサイクルごとに変える（queue.verifications）
    return _settle(folder, args.id, store.ANSWERED, {"option": args.option, "note": note, "by": args.by, "step": args.step})


def _answer(folder: Path, args: argparse.Namespace, question: dict[str, Any]) -> int:
    if question.get("kind") == verify.KIND:
        return _answer_request(folder, args, question)
    if args.step is not None or args.later:
        return result.emit(result.stopped(TOOL, "invalid", "--step と --later は検証リクエストにだけ渡す"))
    option, note = args.option, args.note
    labels = [o["label"] for o in question["options"]]
    if option is None and (note is None or not note.strip()):
        return result.emit(result.stopped(TOOL, "invalid", "--option か --note を渡す"))
    if option is not None and option not in labels:
        return result.emit(result.stopped(TOOL, "invalid", f"選択肢に無い名前: {option}（選択肢: {'・'.join(labels)}）"))
    return _settle(folder, args.id, store.ANSWERED, {"option": option, "note": note, "by": args.by})


def _wait_reply(folder: Path, ident: str) -> int:
    question, why, delivered = store.wait_answer(folder, ident)
    metrics = {"woke_by": why, "delivered": delivered}
    if why == store.TIMEOUT:
        summary = f"質問 {ident} の回答はまだ無い。next を同じ形で打って待ち直す"
        return _emit_question(question, summary, following=_next_wait(ident), **metrics)
    if why == store.RETRACTED:
        return _emit_question(question, f"質問 {ident} は取り下げられた: {question['retracted']['reason']}", **metrics)
    answer = question["answer"]
    head = (
        "回答が来た。続きを始める"
        if delivered
        else f"この回答は {question['delivered_at']} に受け取り済み。続きを始めていれば、繰り返さない"
    )
    return _emit_question(question, f"{head}: {files.said(answer)}", **metrics)


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    if args.action == "open":
        return _open_question(args)
    folder = places.prepare("ndf-ask", Path.cwd())
    if args.action == "list":
        return _list(folder, args.all)
    question = store.question_of(folder, args.id)
    if question is None:
        return result.emit(result.stopped(TOOL, "precondition", f"質問が無い: {args.id}"))
    if args.action == "show":
        if question.get("kind") == verify.KIND:
            return _emit_question(question, f"{verify.request_text(question)}\n状態: {question['state']}。{verify.answer_guide(args.id)}")
        return _emit_question(question, f"{question['question']}（{question['state']}）")
    if args.action == "answer":
        return _answer(folder, args, question)
    if args.action == "retract":
        return _settle(folder, args.id, store.RETRACTED, {"reason": args.reason})
    return _wait_reply(folder, args.id)
