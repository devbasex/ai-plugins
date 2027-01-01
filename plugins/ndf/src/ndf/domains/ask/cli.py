"""サブコマンド `ndf ask`: 判断の材料を持つ質問を出し、会話を止めずに回答を待つ（#5995）。

    ndf ask open --language <言語> [--file <JSON>]      # 質問を標準入力かファイルの JSON で出す
    ndf ask wait <ID>                                   # 回答を待つ（会話が背景の Bash で打つ）
    ndf ask list [--all | --intake] [--short] [--kind learn]  # 回答を待っている質問を並べる（--all は終わったものも、--intake は受け付けの質問、--short は記録の項目だけ、--kind learn は学ぶ問いだけ）
    ndf ask forward <ID> --file <JSON> --language <言語>  # 受け付けの質問の形を直して人へ出す（オーガナイザー）
    ndf ask revise <ID> --reason <理由> --language <言語> [--file <JSON>]  # 人へ出した質問の中身を、同じ ID のまま直す
    ndf ask show <ID>                                   # 質問を 1 つ読む
    ndf ask answer <ID> [--option <名前>] [--note <文>] [--revision <番号>]  # 回答する（検証リクエストは --step <番号>・--later・--substitution <文> も）
    ndf ask retract <ID> --reason <理由>                # 取り下げる

`<ID>` は、ID の始めの 8 文字以上でよい（`short_id`）。2 つ以上に当たれば、何も変えずに候補を返す（#7572）。
人へ見せる結果は、依頼の 4 項目と短い ID を今の項目へ写して返す。`show` は全文を要約に書く（`brief`）。
`open` は検証リクエスト（`kind` が `verification`。人にしかできない確認の手順。`verify`）も受ける。
`open` は必須の項目が欠けていれば、欠けた項目を返して質問を出さない。根拠の抜粋は参照先の実物から取る（`evidence`）。
`open` と `forward` は、対象・資料・根拠のファイルが開けるかと、見せる量が収まるかを確かめ、確かめた結果を残す（`prepare`。#7587）。
`open` と `forward` は、指す先の分からない言い方・説明の無い番号・利用者の言語でない文も見つけ、止めるか `metrics.notices` で知らせる（`wording`。#7586）。
問う・回答を待つ・知らせるは、人との窓口のアダプター（`window`）の口を通す。窓口が `cli`（フロントが無い）なら質問を残さず、
`AskUserQuestion` で聞くための入力と全文を返す。対象と資料の URL は、`cli` では本文に書く行、`screen` では質問の `links` で見せる。
`revise` は変える項目だけの JSON を受け、`open` と同じ検査を通ったものだけを追記する。どこまで直せるかは質問の種類で決まる（`revise`。#7578）。
`list` は、直した質問に、直した経緯を `revisions` で付ける（`--short` と受け付けの質問を除く。#7907）。
検証リクエストに回答すると、計画が動いていなければその場で対象の Issue に反映する（`reflect`。#7247）。
検証リクエストはフロントが無くても残し、回答の仕方を結果の要約と `ndf supervisor --status` に出す。回答は人だけが記録する。
窓口がフロントのとき `ndf supervisor` が出す質問は、オーガナイザーの受け付けに置き、`forward` で人へ出すか、捌かれずに時間を過ぎるまで
`list` に並べない（`intake`。#6518）。オーガナイザーが回答すると回答した人はオーガナイザーになり、人だけが回答する承認（設計・リリース・取り返しのつかない操作）には回答できない。
nd-factory のミッションのセッションでは、設計の承認と取り返しのつかない操作の質問への回答を、本人の回答の証拠と照らす（`approval_proof`。#7162）。
守りの質問（`ndf-ask:guard`。guard が止めた操作を通してよいか。`permit`）の回答も、人だけが記録する。
守りに関わる設定の値を選ぶ質問（`ndf-ask:setting`。`setting_choice`）も同じで、フロントが無くても残し、書き込むコマンドが回答と照らす（#7649）。
Vision への提案を選ぶ質問（`ndf-ask:proposal`。`proposal_ask`）も、人だけが回答する。1 つの質問で提案を 3 つまで選び、`show` は会話で聞く入力も返す（#7895）。
質問の形が「選ぶだけ」の利用者では、選択肢が多い質問を断り、`list` は 1 つだけを返し、検証リクエストの理由は次の質問で選んでもらう（`choose`。#6701）。
学ぶ問い（`ndf-ask:learn`。`learn`）は、ビギナーモードの利用者にだけ残す。待ちも知らせも出さず、`list --kind learn` でだけ返す（#6736）。
`open`・`forward`・`revise` は、ほかの検査を通った文を、人へ出すか直しを残す前に初見の AI に 1 回読ませ、通じなければ直す所を返す（`first_read_gate`。学ぶ問いは除く。#7827）。
回答は承認の代わりにならない。マージとリリースの承認は `ndf run <番号> --approve`・`--reject` で行う。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

from ndf import cli
from ndf.contracts import result
from ndf.core import places
from ndf.domains.ask import (
    approval_proof,
    beginner_exit,
    brief,
    choose,
    files,
    first_read,
    first_read_gate,
    forwarding,
    intake,
    issue_ask,
    kids,
    learn,
    materials,
    other_target,
    permit,
    play,
    prepare,
    proposal_ask,
    reflect,
    revise,
    setting_choice,
    shape,
    store,
    verify,
    window,
    window_kind,
    wording,
)
from ndf.domains.ask.summary import TARGET

TOOL = cli.tool_of(__name__)
# AI の中からの回答を断る質問の区分 → 断る理由（検証リクエストは `verify` が持つ）
_HUMAN_ONLY = {
    permit.SOURCE: permit.HUMAN_ONLY,
    play.SOURCE: play.HUMAN_ONLY,
    choose.REASON_SOURCE: verify.HUMAN_ONLY,
    learn.SOURCE: learn.HUMAN_ONLY,
    issue_ask.SOURCE: issue_ask.HUMAN_ONLY,
    setting_choice.SOURCE: setting_choice.HUMAN_ONLY,
    proposal_ask.SOURCE: proposal_ask.HUMAN_ONLY,
}
# `ndf ask open` で受けない、NDF だけが組む質問の区分 → 断る理由
_NDF_ONLY = {issue_ask.SOURCE: issue_ask.NDF_ONLY, proposal_ask.SOURCE: proposal_ask.NDF_ONLY}

_NOT_ASKED = "質問を出していない"
_ID_HELP = f"質問の ID か、その始めの {files.SHORT} 文字以上"
_LANGUAGE_HELP = "人へ出す文の言語（利用者の言語。ja など）"


def _add_list_options(sub: Any) -> None:
    """質問を並べる `list` の引数。"""
    listed = sub.add_parser("list", help="回答を待っている質問を、出した順に並べる")
    shown = listed.add_mutually_exclusive_group()
    shown.add_argument("--all", action="store_true", help="回答済みと取り下げたものも並べる")
    shown.add_argument(
        "--intake", action="store_true", help="オーガナイザーの受け付けで、捌くのを待つ質問を並べる（フロントには出ていない）"
    )
    listed.add_argument(
        "--guardian",
        action="store_true",
        help="子どものセッションの見守る人宛ての質問だけを並べる。省けば並べず、待っている数を metrics.guardian に出す（#7510）",
    )
    listed.add_argument("--kind", choices=[learn.KIND], help="この種類だけを並べる。learn は学ぶ問い（省けば学ぶ問いは並べない）")
    listed.add_argument(
        "--short", action="store_true", help="質問ごとに、Issue・区分・推す案・出した時刻・結果だけを並べる。全文は show で読む（#7658）"
    )


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="判断の材料を持つ質問を出し、会話を止めずに回答を待つ")
    sub = p.add_subparsers(dest="action", required=True)
    opened = sub.add_parser("open", help="質問を JSON で受け、材料がそろっていれば出す")
    opened.add_argument("--file", metavar="JSON", help="質問の JSON のファイル（形は schemas/ask.schema.json の input）。省けば標準入力")
    opened.add_argument(intake.LANGUAGE_OPTION, metavar="言語", required=True, help=_LANGUAGE_HELP)
    _add_list_options(sub)
    forwarded = sub.add_parser("forward", help="受け付けの質問の形を直して人へ出す。出した質問だけがフロントに出る")
    forwarded.add_argument("id", help=_ID_HELP)
    forwarded.add_argument(
        "--file",
        metavar="JSON",
        help="形を直した質問の JSON（形は ask.schema.json の input。source と選択肢の名前は変えない）。省けば標準入力",
    )
    forwarded.add_argument(intake.LANGUAGE_OPTION, metavar="言語", required=True, help=_LANGUAGE_HELP)
    revised = sub.add_parser("revise", help="人へ出した質問の中身を、同じ ID のまま直す。直した経緯は show で読める")
    revised.add_argument("id", help=_ID_HELP)
    revised.add_argument("--reason", metavar="理由", required=True, help="直す理由（直した経緯に残す）")
    revised.add_argument(intake.LANGUAGE_OPTION, metavar="言語", required=True, help=_LANGUAGE_HELP)
    revised.add_argument(
        "--file", metavar="JSON", help="変える項目だけの JSON（形は ask.schema.json の input か verification_input の項目）。省けば標準入力"
    )
    sub.add_parser("show", help="質問を 1 つ読む").add_argument("id", help=_ID_HELP)
    answered = sub.add_parser("answer", help="質問に回答する。同じ回答を 2 回渡しても 1 回だけ効く")
    answered.add_argument("id", help=_ID_HELP)
    answered.add_argument("--option", metavar="名前", help="選んだ選択肢の名前")
    answered.add_argument("--note", metavar="文", help="回答の文。どの選択肢でもない回答は、これだけを渡す")
    answered.add_argument("--by", metavar="名前", help="回答した人の名前")
    answered.add_argument(
        "--guardian", action="store_true", help="見守る人の回答として渡す。見守る人宛ての質問は、これが無い回答を受けない（#7510）"
    )
    answered.add_argument("--step", metavar="番号", type=int, help="検証リクエストの「期待と違う」で、違った手順の番号")
    answered.add_argument("--later", action="store_true", help="検証リクエストの「できない」の理由を「後で」にする")
    answered.add_argument(
        "--substitution",
        metavar="文",
        help="検証リクエストで、必要な環境の代わりに別の環境で確かめたことを 1 文で添える（Issue の結果に残す）",
    )
    answered.add_argument(
        "--revision",
        metavar="番号",
        type=int,
        help="読んだ中身が何回目の直しの後か（質問の revision の値。直す前は 0）。省けば、直した質問では不明と残る",
    )
    retracted = sub.add_parser("retract", help="質問を取り下げる。後から来た回答は受けない")
    retracted.add_argument("id", help=_ID_HELP)
    retracted.add_argument("--reason", metavar="理由", required=True, help="取り下げる理由")
    sub.add_parser("wait", help="回答が来るまで待つ。会話は背景の Bash で打ち、終わったら続きを始める").add_argument("id", help=_ID_HELP)
    return p


def _shown_item(question: dict[str, Any]) -> dict[str, Any]:
    """人へ見せる質問: ビギナーモードの段階に合わせて直した項目があれば直した文にし（#6700）、依頼の 4 項目を今の項目へ写す（#7572）。
    提案を 1 件ずつ聞く利用者には、次に選ぶ提案だけの質問にする（#7895）。"""
    shown, step = beginner_exit.shown_question(question), _proposal_step(question)
    shown = shown if step is None else proposal_ask.step_view(shown, step)
    if question.get(beginner_exit.PLAIN) is None:
        return brief.projected(shown)
    words = beginner_exit.Exit("ask", Path.cwd(), os.environ, ruby=window.of(os.environ).name == window.SCREEN)
    return brief.projected(shown, words.text)


def _proposal_step(question: dict[str, Any]) -> Optional[int]:
    """提案を選ぶ質問を 1 件ずつ聞く利用者なら、次に聞く番号。"""
    if not proposal_ask.is_proposal(question) or not _only_choices():
        return None
    return proposal_ask.next_number(places.resolve("ndf-ask", Path.cwd()), question)


def _emit_questions(questions: list[dict[str, Any]], summary: str, *, following: Optional[dict[str, Any]] = None, **metrics: Any) -> int:
    """質問を、人へ見せる形で結果に出す。"""
    return _emit_items([_shown_item(q) for q in questions], summary, following=following, **metrics)


def _emit_items(questions: list[dict[str, Any]], summary: str, *, following: Optional[dict[str, Any]] = None, **metrics: Any) -> int:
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


def _only_choices() -> bool:
    return choose.only_choices(Path.cwd(), os.environ)


def _open_question(args: argparse.Namespace) -> int:
    try:
        given = _read_input(args.file)
    except ValueError as exc:
        return result.emit(result.stopped(TOOL, "invalid", str(exc)))
    source = given.get("source") if isinstance(given, dict) else None
    if source == learn.SOURCE:
        return _open_learn(given, args.language)
    if isinstance(source, str) and source in _NDF_ONLY:
        return result.emit(result.stopped(TOOL, "invalid", f"質問を出していない: {_NDF_ONLY[source]}"))
    request = verify.is_request(given)
    question, bad = _checked_question(given, request)
    said = wording.check(given, args.language, Path.cwd())
    if bad or said.stops:
        return _report_bad([*bad, *said.stops])
    if request:
        if (refused := verify.together_problem(given, _questions_here(False))) is not None:
            return result.emit(result.stopped(TOOL, "precondition", f"検証リクエストを出していない: {refused}"))
        return _read_and_ask(question, [*said.notices, *other_target.notices(question, Path.cwd())], args.language)
    if setting_choice.is_choice(question):
        question = setting_choice.with_writes_shown(question)
    return _read_and_ask(question, said.notices, args.language)


def _checked_question(given: Any, request: bool) -> tuple[Any, list[dict[str, str]]]:
    """NDF が項目を補った質問か検証リクエスト（`request` が真）と、直す所。形が合わなければ、補わずに直す所だけを返す。"""
    if bad := shape.problems(given, shape.REQUEST) if request else shape.problems(given):
        return given, bad
    question, bad = prepare.prepared(given, Path.cwd(), {})
    if request:
        return question, bad
    unfit = choose.options_problem(given) if _only_choices() else []
    return question, [*bad, *unfit, *setting_choice.setting_problems(given)]


def _questions_here(every: bool) -> list[dict[str, Any]]:
    """打った所と同じリポジトリから出した質問。`every` が偽なら、回答を待っているものだけ。"""
    home = str(places.main_dir(Path.cwd()))
    return [q for q in store.questions(places.prepare("ndf-ask", Path.cwd()), every) if q["repo"] == home]


def _read_and_ask(question: dict[str, Any], notices: list[dict[str, str]], language: str) -> int:
    """検査を通った質問か検証リクエストを初見の AI に読ませ、通じなければ直す所を返し、ほかは出す（#7827）。"""
    main, target = places.main_dir(Path.cwd()), question[TARGET]
    whole = {**verify.stored(question), "repo": str(main)} if verify.is_request(question) else question
    place = target["place"] if "place" in target else (target[verify.OTHER] if verify.OTHER in target else target)["ref"]
    key = first_read.open_key(main, window.asking_session(os.environ), whole["source"], str(place))
    request = first_read_gate.request_of(places.prepare("ndf-ask", Path.cwd()), main, key, whole, language)
    outcome = first_read_gate.read(request)
    if outcome.result == first_read.REFUSED:
        return _report_unread(outcome)
    asked = window.of(os.environ).ask({**question, files.FIRST_READ: outcome.kept()})
    first_read.forget_request(request)
    return _emit_read(asked.item, asked.summary, notices, outcome, following=asked.next, **asked.metrics)


def _emit_asked(question: dict[str, Any], notices: list[dict[str, str]]) -> int:
    asked = window.of(os.environ).ask(question)
    return _emit_noticed(asked.item, asked.summary, notices, following=asked.next, **asked.metrics)


def _emit_read(question: dict[str, Any], summary: str, notices: list[dict[str, str]], outcome: first_read.Outcome, **rest: Any) -> int:
    """人へ出したか直した質問と、初見の確かめの結果。確かめていなければ、要約にも書く。"""
    return _emit_noticed(question, f"{summary}{outcome.not_read_note()}", notices, first_read=outcome.counts(), **rest)


def _report_unread(outcome: first_read.Outcome, undone: str = _NOT_ASKED) -> int:
    """初見の AI が読んで通じなかったので断る。"""
    counts = outcome.counts()
    found = f"初めて読む人に通じない所が {len(outcome.items)} 件ある（{counts['refused']} 回目。{counts['limit']} 回断られた後は、確かめずに通す）"
    metrics = {"ask_version": shape.shape_version(), "first_read": counts}
    return result.emit(
        result.stopped(TOOL, "invalid", f"{undone}。{found}", items=materials.redacted(list(outcome.items)), metrics=metrics)
    )


def _emit_noticed(question: dict[str, Any], summary: str, notices: list[dict[str, str]], **rest: Any) -> int:
    """止めずに通した質問。直すとよい所があれば、止めていないことと一緒に知らせる。"""
    if not notices:
        return _emit_question(question, summary, **rest)
    return _emit_question(
        question,
        f"{summary}。質問は止めていない。直すとよい所が {len(notices)} 件ある（metrics.notices）",
        notices=materials.redacted(notices),
        **rest,
    )


def _open_learn(given: dict[str, Any], language: str) -> int:
    """学ぶ問いを残す（#6736）。ビギナーモードでない利用者と、同じ Issue の同じ場面の 2 つ目は断る。"""
    said = wording.check(given, language, Path.cwd())
    if bad := [*shape.problems(given, shape.LEARN), *said.stops]:
        return _report_bad(bad)
    if (refused := learn.open_problem(given, _questions_here(True), Path.cwd(), os.environ)) is not None:
        return result.emit(result.stopped(TOOL, "precondition", f"学ぶ問いを出していない: {refused}"))
    return _emit_asked(given, said.notices)


def _report_bad(found: list[dict[str, str]], undone: str = _NOT_ASKED) -> int:
    bad = materials.redacted(found)
    missing = [row["name"] for row in bad if row["kind"] == shape.MISSING]
    lacks = f"欠けている必須の項目: {'・'.join(missing)}。" if missing else ""
    wrong = "。".join(f"{row['name']}: {_reason_of(row)}" for row in bad if row["kind"] != shape.MISSING)
    metrics = {"ask_version": shape.shape_version(), "missing": missing}
    return result.emit(result.stopped(TOOL, "invalid", f"{undone}。{lacks}{wrong}", items=bad, metrics=metrics))


def _reason_of(row: dict[str, str]) -> str:
    """誤りの理由。言い方と言語の誤りは、当たった文と書き直し方も書く。"""
    return f"「{row['found']}」 {row['reason']}（{row['rewrite']}）" if "rewrite" in row else row["reason"]


def _list_short(folder: Path, every: bool, held: bool) -> int:
    """捌きの記録: 質問ごとの決まった項目だけ（出した順）。会話が前の捌きを読むのに、全文を読ませない（#7658）。"""
    found = [q for q in store.questions(folder, every) if not files.is_learn(q) and (not held or intake.triage(q) is not None)]
    how = " ".join(f"{q['id']}: {intake.triage(q)}" for q in found) if held else ""
    return _emit_items([intake.triage_record(q) for q in found], f"質問 {len(found)} 件の記録。全文は `ndf ask show <ID>`。{how}")


def _list(folder: Path, every: bool, held: bool, kind: Optional[str], guardian: bool) -> int:
    """フロントに出す質問（`held` なら、オーガナイザーの受け付けで捌くのを待つ質問。`kind` が学ぶ問いなら、それだけ。
    `guardian` なら見守る人宛てだけ、偽なら見守る人宛てを除く）。"""
    asked = store.questions(folder, every or held)
    found = [q for q in asked if files.is_learn(q) == (kind == learn.KIND)]
    if held:
        return _list_intake(found)
    if kind == learn.KIND:
        return _emit_questions(found, f"学ぶ問い {len(found)} 件（回答は任意）")
    return _list_shown([revise.with_revisions(folder, q) for q in found if every or intake.shown(q)], guardian)


def _list_intake(questions: list[dict[str, Any]]) -> int:
    """オーガナイザーの受け付けで捌くのを待つ質問。形を直す材料なので、4 項目を写さず、元の文のまま並べる。"""
    found = [{**beginner_exit.original_question(q), "short_id": files.short_id(q["id"])} for q in questions if intake.triage(q) is not None]
    how = " ".join(f"{q['id']}: {intake.triage(q)}" for q in found)
    return _emit_items(found, f"受け付けで捌くのを待つ質問 {len(found)} 件。{how}")


def _list_shown(shown: list[dict[str, Any]], guardian: bool) -> int:
    """フロントに出す質問 `shown` のうち、見守る人宛て（`guardian`）か、それ以外。"""
    found = [q for q in shown if kids.is_for_guardian(q) == guardian]
    waiting = sum(q["state"] == store.WAITING for q in found)
    if guardian:
        return _emit_questions(found, f"見守る人の回答を待つ質問 {waiting} 件")
    hidden = sum(q["state"] == store.WAITING for q in shown) - waiting
    others = {kids.GUARDIAN: hidden} if hidden else {}
    if _only_choices():
        found, rest = choose.one_at_a_time(found)
        return _emit_questions(found, f"回答を待つ質問 {waiting} 件。一番古い 1 件だけを出し、残りは回答の後に出す", held=rest, **others)
    return _emit_questions(found, f"回答を待つ質問 {waiting} 件", **others)


def _forward(folder: Path, args: argparse.Namespace, question: dict[str, Any]) -> int:
    """受け付けの質問の形を直して人へ出す（#6518）。同じ質問を 2 回出しても 1 回だけ効く。"""
    try:
        given = _read_input(args.file)
    except ValueError as exc:
        return result.emit(result.stopped(TOOL, "invalid", str(exc)))
    found = forwarding.ready_for_person(question, given, args.language, Path.cwd())
    if found.problems:
        return _report_bad(found.problems)
    if found.refused is not None:
        return result.emit(result.stopped(TOOL, "invalid", f"人へ出していない: {found.refused}"))
    request, outcome = _read_revised(folder, question, {**question, **found.question}, args.language)
    if outcome.result == first_read.REFUSED:
        return _report_unread(outcome, "人へ出していない")
    ready = {**found.question, files.FIRST_READ: outcome.kept()}
    applied = forwarding.send_forward(folder, question, ready, args.language, Path.cwd())
    now = store.question_of(folder, args.id)
    if not applied:
        return _emit_question(now, f"質問 {args.id} は先に人へ出している。何も変えていない", applied=False)
    first_read.forget_request(request)
    return _emit_read(now, f"質問 {args.id} を人へ出した。フロントの一覧に並ぶ", found.notices, outcome, applied=True)


def _read_revised(
    folder: Path, question: dict[str, Any], whole: dict[str, Any], language: str
) -> tuple[first_read.Request, first_read.Outcome]:
    """残してある質問 `question` を直した後の全体 `whole` を、初見の AI に読ませる。確かめたリクエストと結果を返す。"""
    key = first_read.kept_question_key(question["id"])
    request = first_read_gate.request_of(folder, places.main_dir(Path.cwd()), key, whole, language)
    return request, first_read_gate.read(request)


def _revise(folder: Path, args: argparse.Namespace, question: dict[str, Any]) -> int:
    """人へ出した質問を、同じ ID のまま直す（#7578）。断ったときは何も書かない。"""
    undone = "質問を直していない"
    if (refused := revise.unrevisable(question)) is not None:
        return result.emit(result.stopped(TOOL, "precondition", f"{undone}: {refused}"))
    if not args.reason.strip():
        return result.emit(result.stopped(TOOL, "invalid", f"{undone}: --reason に直す理由を書く"))
    try:
        given = _read_input(args.file)
    except ValueError as exc:
        return result.emit(result.stopped(TOOL, "invalid", str(exc)))
    why = revise.Why(args.reason, args.language)
    fields, bad, notices = revise.checked(question, given, why, Path.cwd())
    if bad:
        return _report_bad(bad, undone)
    request, outcome = _read_revised(folder, question, revise.with_fields(question, fields), args.language)
    if outcome.result == first_read.REFUSED:
        return _report_unread(outcome, undone)
    if not revise.append(folder, question, fields, why, outcome.kept(), os.environ):
        return result.emit(
            result.stopped(TOOL, "precondition", f"{undone}: ほかの直しが先に入った。`ndf ask show {args.id}` で読み直してからやり直す")
        )
    now, number = store.present_question(folder, args.id), question[files.REVISION] + 1
    if now[files.REVISION] < number:
        return result.emit(result.stopped(TOOL, "precondition", f"{undone}: 直す間に回答か取り下げがあった", items=[_shown_item(now)]))
    first_read.forget_request(request)
    return _emit_read(now, f"質問 {args.id} を直した（直し {number} 回目。{'・'.join(fields)}）", notices, outcome, applied=True)


def _settle(folder: Path, ident: str, state: str, value: dict[str, Any]) -> int:
    return _emit_settled(ident, state, store.settle(folder, ident, state, value))


def _drop_reasons(folder: Path, ident: str) -> None:
    """終わった検証リクエスト `ident` の理由を選ぶ質問が、まだ回答を待っていれば取り下げる。"""
    for q in store.questions(folder, False):
        if choose.REASON_OF in q and q[choose.REASON_OF]["id"] == ident:
            store.settle(folder, q["id"], store.RETRACTED, {"reason": "元の検証リクエストが先に終わった"})


def _emit_settled(ident: str, state: str, got: store.Settled, follow: str = "") -> int:
    """回答か取り下げの結果を出す。`follow` は、効いた回答の後処理の 1 文。"""
    particle, done = ("に", "回答した") if state == store.ANSWERED else ("を", "取り下げた")
    if got.applied:
        return _emit_question(got.question, f"質問 {ident} {particle}{done}{follow}", applied=True)
    if got.same:
        return _emit_question(got.question, f"質問 {ident} は先に同じ内容で{done}。何も変えていない{follow}", applied=False)
    now = "回答済み" if got.question["state"] == store.ANSWERED else "取り下げ済み"
    return result.emit(result.stopped(TOOL, "precondition", f"質問 {ident} は{now}なので受けない", items=[_shown_item(got.question)]))


def _option_in_note(labels: list[str], note: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """選択肢の無い回答の文を、選択肢と添えた文に読み替える（#6562）。

    文の全体か 1 行目が（前後の空白を除いて）選択肢の名前なら、その選択肢と 2 行目からの文にする。
    どの選択肢でもなければ、選択肢は無いまま文を返す。
    """
    if note is None:
        return None, None
    head, _, rest = note.strip().partition("\n")
    if head.strip() not in labels:
        return None, note
    if not rest.strip():
        return head.strip(), None
    return head.strip(), rest.strip()


def _answer_value(args: argparse.Namespace, option: Optional[str], note: Optional[str]) -> dict[str, Any]:
    """残す回答。読んだ版は、渡されたときだけ残す（#7578）。AI の中から記録したかは、人の承認と見分けるために残す（#7711）。"""
    read = {} if args.revision is None else {files.REVISION: args.revision}
    return {"option": option, "note": note, "by": args.by, files.BY_AI: window_kind.ai_session(os.environ), **read}


def _answer_request(folder: Path, args: argparse.Namespace, question: dict[str, Any]) -> int:
    """検証リクエストに回答する。同じ回答を 2 回渡しても 1 回だけ効く。"""
    note = verify.later_note(args.note) if args.later and args.option == verify.CANNOT else args.note
    if window_kind.ai_session(os.environ):
        return result.emit(result.stopped(TOOL, "refused", verify.HUMAN_ONLY))
    if args.substitution is None and choose.needs_reason(question, args.option, note, args.step) and _only_choices():
        return _ask_reason(folder, question, args.option, args.step, args.revision)
    refused = verify.answer_problem(question, args.option, note, args.step)
    if refused is not None:
        return result.emit(result.stopped(TOOL, "invalid", refused))
    if args.substitution is not None and not args.substitution.strip():
        return result.emit(result.stopped(TOOL, "invalid", "--substitution には、何の代わりにどの環境で確かめたかを書く"))
    replaced = {} if args.substitution is None else {verify.SUBSTITUTION: " ".join(args.substitution.split())}
    return _settle_request(folder, args.id, {**_answer_value(args, args.option, note), "step": args.step, **replaced})


def _ask_reason(folder: Path, request: dict[str, Any], option: str, step: Optional[int], revision: Optional[int]) -> int:
    """文を書かせずに、検証リクエストへの回答の理由を選ぶ質問を続けて出す（#6701）。検証リクエストは、理由の回答が来るまで待ちのままにする。"""
    if request["state"] != store.WAITING:
        return result.emit(result.stopped(TOOL, "precondition", f"質問 {request['id']} は終わっているので受けない"))
    _drop_reasons(folder, request["id"])  # 選び直したら、前に出した理由の質問と入れ替える
    asked = choose.reason_question(request, option, step, revision)
    kept = window.put_question(asked, Path.cwd(), Path(request["repo"]), request["session"], env=os.environ)
    return _emit_question(
        kept, f"理由を選ぶ質問 {kept['id']} を出した。回答が来たら、検証リクエスト {request['id']} の回答を記録する", applied=False
    )


def _answer_reason(folder: Path, args: argparse.Namespace, question: dict[str, Any]) -> int:
    """理由を選ぶ質問の回答で、元の検証リクエストに回答する。"""
    labels = [o["label"] for o in question["options"]]
    if args.option not in labels:
        return result.emit(result.stopped(TOOL, "invalid", f"--option に回答を 1 つ渡す（{'・'.join(labels)}）"))
    got = store.settle(folder, args.id, store.ANSWERED, _answer_value(args, args.option, args.note))
    if not got.applied and not got.same:
        return _emit_settled(args.id, store.ANSWERED, got)
    of = question[choose.REASON_OF]
    note = args.option if args.note is None else f"{args.option}: {args.note}"
    read = {files.REVISION: of[files.REVISION]} if files.REVISION in of else {}
    return _settle_request(folder, of["id"], {"option": of["option"], "note": note, "by": args.by, "step": of["step"], **read})


def _settle_request(folder: Path, ident: str, value: dict[str, Any]) -> int:
    """検証リクエストの回答を残し、対象の Issue に反映する。"""
    got = store.settle(folder, ident, store.ANSWERED, value)
    _drop_reasons(folder, ident)
    if not got.applied and not got.same:
        return _emit_settled(ident, store.ANSWERED, got)
    # 前の反映に失敗していれば、同じ回答をもう一度渡したときにやり直す
    reflected, follow = reflect.reflect_answer(folder, got.question)
    return _emit_settled(ident, store.ANSWERED, got._replace(question=reflected), follow)


def _answer_learn(folder: Path, args: argparse.Namespace, question: dict[str, Any]) -> int:
    """学ぶ問いに回答する。`learn.REPLIES` は質問を終わらせずに残す。"""
    option, note = args.option, args.note
    if (problem := learn.wrong_answer(question, option, note)) is not None:
        return result.emit(result.stopped(TOOL, "invalid", problem))
    value = {"option": option, "note": note, "by": args.by}
    if option not in learn.REPLIES or question["state"] != store.WAITING:
        return _settle(folder, args.id, store.ANSWERED, value)
    learn.keep_reply(folder, args.id, value)
    return _emit_question(files.viewed(folder, question), f"学ぶ問い {args.id} に「{option}」を残した。後から回答できる", applied=True)


def _answer_problem(question: dict[str, Any], option: Optional[str], note: Optional[str]) -> Optional[tuple[str, str]]:
    """検証リクエストでない質問への回答を断る（原因の種類, 理由）。受けるなら None。"""
    labels = [o["label"] for o in question["options"]]
    if option is None and (note is None or not note.strip()):
        return "invalid", "--option か --note を渡す"
    if option is None and question["source"] in (play.SOURCE, issue_ask.SOURCE):  # 選択肢で次の工程を選ぶので、文だけの回答では進めない
        return "invalid", f"--option に回答を 1 つ渡す（{'・'.join(labels)}）"
    if option is not None and option not in labels:
        return "invalid", f"選択肢に無い名前: {option}（選択肢: {'・'.join(labels)}）"
    if option is not None and (unread := issue_ask.unread_numbers(question, option, note)) is not None:
        return "invalid", unread
    refused = intake.organizer_refusal(question, os.environ) or approval_proof.question_refusal(question, option)
    return None if refused is None else ("refused", refused)


def _guardian_refusal(question: dict[str, Any], guardian: bool) -> Optional[str]:
    """見守る人宛ての質問への、見守る人のものでない回答を断る理由。受けるなら None（#7510）。
    受け付けにある質問も同じで、オーガナイザーは人へ出すか取り下げるだけにする。"""
    if not kids.is_for_guardian(question):
        return None
    return None if guardian and not window_kind.ai_session(os.environ) else kids.GUARDIAN_ONLY


def _refused_before_reading(args: argparse.Namespace, question: dict[str, Any]) -> Optional[tuple[str, str]]:
    """回答の中身を読む前に断る、停止の種類と理由（回答する人と、読んだ直しの番号）。受けるなら None。"""
    if question["source"] in _HUMAN_ONLY and window_kind.ai_session(os.environ):
        return "refused", _HUMAN_ONLY[question["source"]]
    if (refused := _guardian_refusal(question, args.guardian)) is not None:
        return "refused", refused
    latest = files.times_revised(question)
    if args.revision is not None and not 0 <= args.revision <= latest:
        return "invalid", f"まだ無い直しの番号: {args.revision}（0〜{latest} で渡す）"
    return None


def _answer(folder: Path, args: argparse.Namespace, question: dict[str, Any]) -> int:
    if (refused := _refused_before_reading(args, question)) is not None:
        return result.emit(result.stopped(TOOL, *refused))
    if args.option is None:
        names = learn.answer_names(question) if files.is_learn(question) else [o["label"] for o in question["options"]]
        args.option, args.note = _option_in_note(names, args.note)
    if question.get("kind") == verify.KIND:
        return _answer_request(folder, args, question)
    if args.step is not None or args.later or args.substitution is not None:
        return result.emit(result.stopped(TOOL, "invalid", "--step・--later・--substitution は検証リクエストにだけ渡す"))
    if files.is_learn(question):
        return _answer_learn(folder, args, question)
    if choose.REASON_OF in question:
        return _answer_reason(folder, args, question)
    if proposal_ask.is_proposal(question):
        return _answer_proposal(folder, args, question)
    return _answer_choice(folder, args, question)


def _answer_proposal(folder: Path, args: argparse.Namespace, question: dict[str, Any]) -> int:
    """提案を選ぶ質問に回答する。1 件ずつ聞く利用者の回答は、全部そろうまで質問を待ちのままにする。"""
    try:
        found = proposal_ask.read_answer(question, args.option, args.note)
        if _only_choices():
            answer = proposal_ask.keep_step(folder, question, found, args.by)
        else:
            answer = proposal_ask.whole_answer(question, found)
            if args.option is None or args.option in proposal_ask.WHOLE:  # 人の書いたままの回答を残す
                answer |= {"option": args.option, "note": args.note}
    except proposal_ask.Unread as exc:
        return result.emit(result.stopped(TOOL, "invalid", str(exc)))
    except proposal_ask.Conflict as exc:
        return result.emit(result.stopped(TOOL, "precondition", str(exc)))
    if answer is None:
        numbers = "・".join(map(str, found))
        return _emit_question(question, f"提案 {numbers} への回答を残した。続けて次の提案を選ぶ", applied=True)
    return _settle(folder, args.id, store.ANSWERED, {**_answer_value(args, None, None), **answer})


def _answer_choice(folder: Path, args: argparse.Namespace, question: dict[str, Any]) -> int:
    """ふつうの質問に回答する。"""
    option, note = args.option, args.note
    if _only_choices():
        option, note = choose.folded_answer(question, option, note)
    if (problem := _answer_problem(question, option, note)) is not None:
        return result.emit(result.stopped(TOOL, *problem))
    # 受け付けの質問にオーガナイザーが回答したことを、Issue に残す 1 行が読む
    by = intake.ORGANIZER if intake.organizer_session(os.environ) and question.get("intake") is not None else args.by
    got = store.settle(folder, args.id, store.ANSWERED, {**_answer_value(args, option, note), "by": by})
    # 前に証跡を書けていなければ、同じ回答をもう一度渡したときに書き直す
    follow = (
        reflect.record_issue_approval(folder, got.question) if question["source"] == issue_ask.SOURCE and (got.applied or got.same) else ""
    )
    return _emit_settled(args.id, store.ANSWERED, got, follow)


def _wait_reply(ident: str) -> int:
    question, why, delivered = window.of(os.environ).receive(ident)
    metrics = {"woke_by": why, "delivered": delivered}
    if why == store.TIMEOUT:
        summary = f"質問 {ident} の回答はまだ無い。next を同じ形で打って待ち直す"
        return _emit_question(question, summary, following=result.command(TOOL, "wait", ident), **metrics)
    if why == store.RETRACTED:
        return _emit_question(question, f"質問 {ident} は取り下げられた: {question['retracted']['reason']}", **metrics)
    if delivered:
        said = f"回答が来た。{files.REPORT}。その後に続きを始める: {files.received_text(question)}"
    else:
        head = f"この回答は {question['delivered_at']} に受け取り済み。続きを始めていれば、繰り返さない"
        said = f"{head}: {files.said_with_read(question)}"
    return _emit_question(question, said, **metrics)


def _report_unresolved(start: str, found: list[dict[str, Any]]) -> int:
    """渡された ID が 1 つの質問に決まらない。何も変えず、当たった質問があれば候補を返す（#7572）。"""
    if not found:
        return result.emit(result.stopped(TOOL, "precondition", f"質問が無い: {start}（ID か、その始めの {files.SHORT} 文字以上を渡す）"))
    rows = [
        {"kind": "candidate", **{k: q[k] for k in ("id", "question", "state")}, "short_id": files.short_id(q["id"])}
        for q in map(beginner_exit.shown_question, found)
    ]
    named = " / ".join(f"{r['id']}「{r['question']}」（{r['state']}）" for r in rows)
    return result.emit(
        result.stopped(
            TOOL, "precondition", f"{start} に当たる質問が {len(rows)} 件ある。何も変えていない。ID をもっと長く渡す: {named}", items=rows
        )
    )


def _show_question(folder: Path, question: dict[str, Any]) -> int:
    """質問 1 つの全文。"""
    shown = beginner_exit.shown_question(question)
    if files.is_learn(question):
        return _emit_question(question, f"{shown['question']}（{shown['state']}）")
    text = brief.full_text(shown, revise.history(folder, question["id"]))
    if question.get("kind") == verify.KIND:
        text += f"\n\n{verify.answer_guide(question['id'], _only_choices(), kids.is_for_guardian(question))}"
    if question[files.REVISION] and question["state"] == store.WAITING:
        text += f"\n\n回答するときは、読んだ版として `--revision {question[files.REVISION]}` を付ける"
    if proposal_ask.is_proposal(question) and question["state"] == store.WAITING:
        text += f"\n\n{proposal_ask.where_to_answer(question, _proposal_step(question))}"
    return _emit_question(question, text, **window.of(os.environ).asking(question))


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    if args.action == "open":
        return _open_question(args)
    folder = places.prepare("ndf-ask", Path.cwd())
    if args.action == "list" and args.short:
        return _list_short(folder, args.all, args.intake)
    if args.action == "list":
        return _list(folder, args.all, args.intake, args.kind, args.guardian)
    found = store.resolve(folder, args.id)
    if len(found) != 1:
        return _report_unresolved(args.id, found)
    (question,) = found
    args.id = question["id"]
    if args.action == "show":
        return _show_question(folder, question)
    if args.action == "revise":
        return _revise(folder, args, question)
    if args.action == "answer":
        return _answer(folder, args, question)
    if args.action == "forward":
        return _forward(folder, args, question)
    if args.action == "retract":
        _drop_reasons(folder, args.id)
        return _settle(folder, args.id, store.RETRACTED, {"reason": args.reason})
    return _wait_reply(args.id)
