"""サブコマンド `ndf tickets`: Redmine で管理するリポジトリのチケットの読み書き（#5418）。

    ndf tickets show <番号>                                        # 題・人が書いた本文・NDF のセクション・注記を読む
    ndf tickets search <語>                                        # 開いた・閉じたチケットを検索する
    ndf tickets list [--state open|closed|all] [--parent <番号>]   # このリポジトリの対象のチケットを全件読む
    ndf tickets scan [--write] [--replace] [--pick <候補の名前>]    # このリポジトリの対象のチケットの抽出条件を、走査して決める
    ndf tickets create (--file <JSON> --key <キー> | --draft <識別子>) [--field k=v…] [--resend]
    ndf tickets note <番号> (--kind retro|origin --key <キー> --file <内容> | --draft <識別子>) [--resend]
    ndf tickets edit <番号> --file <本文> --since <履歴の番号>      # 人が書いた本文だけを置き換える
    ndf tickets status <番号> done|rejected|reopen (--key <キー> [--note-file <内容>] | --draft <識別子>) [--field k=v…] [--resend]
    ndf tickets parent <子の番号> (<親の番号> | --none)             # 親チケットを変える・外す

書き込みは質問を返さずにその場で送り、読み直して確かめる（`write.py`）。起票と注記が止まると下書きが残り、`--draft` で続けられる。
失敗は停止理由 `invalid`（終了コード 2）で、種類は結果の `metrics.error` に出す。検索を読み切れなかったときは `incomplete` で止まる
（「重複が無い」の根拠にさせない）。
"""

from __future__ import annotations

import argparse
import dataclasses
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import cli, contracts
from ndf.adapters.redmine import Kind, RedmineError
from ndf.contracts import result
from ndf.core import issue_body, places, tracker
from ndf.core.tracker import ConfigError, CopyUnavailable, Note, RefError, Ticket, WriteError, WriteResult
from ndf.domains.tickets import TicketsContext, context_of, read, scan, write

TOOL = cli.tool_of(__name__)
# `note` が受ける注記の種類。理由の注記の `close` は `status` だけが書く
NOTE_KINDS = ("retro", "origin")
# 親チケットを指す、サブコマンド・位置引数・`list` のオプションの名前
PARENT = "parent"

Outcome = dict[str, Any]


class InputError(ValueError):
    """引数・内容のファイル・下書きの誤り。送らずに止まる。"""


# --- 入力 ---


def open_context() -> TicketsContext:
    """今の位置のリポジトリの文脈。管理先が Redmine でなければ `ConfigError`（テストが差し替える）。"""
    main_dir = places.layout_main_dir(Path.cwd())
    if tracker.kind_of(main_dir) != tracker.REDMINE:
        raise ConfigError(f"issues.primary が {tracker.REDMINE} でない。ndf {TOOL} は Redmine で管理するリポジトリだけで使う")
    return context_of(main_dir)


def _input_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"ファイル {path} を読めない: {exc}") from exc


def _read_note(path: Path) -> str:
    text = _input_text(path).rstrip("\n")
    if not text.strip():
        raise InputError(f"注記のファイル {path} が空")
    return text


def _read_content(path: Path) -> dict[str, Any]:
    """起票の内容のファイル。値の型だけを確かめる（名前は `write.create` が許可の表と照らす）。"""
    text = _input_text(path)
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise InputError(f"内容のファイル {path} が JSON でない: {exc}") from exc
    if not isinstance(doc, dict):
        raise InputError(f"内容のファイル {path} は {'・'.join(write.CONTENT)} を持つ JSON のオブジェクトで書く")
    subject, parent = doc.get("subject"), doc.get("parent_issue_id")
    description = doc.get("description")
    if not isinstance(subject, str) or not subject.strip():
        raise InputError("内容のファイルの subject は空でない文字列で書く")
    if description is not None and not isinstance(description, str):
        raise InputError("内容のファイルの description は文字列で書く")
    if parent is not None and type(parent) is not int:
        raise InputError("内容のファイルの parent_issue_id は整数で書く")
    return {k: v for k, v in doc.items() if v is not None}


def _custom_fields(text: str) -> list[dict[str, Any]]:
    """`custom_fields` の値（`[{"id": <整数>, "value": <値>}]` の JSON）。"""
    try:
        items = json.loads(text)
    except ValueError:
        items = None
    good = (
        isinstance(items, list) and items and all(isinstance(i, dict) and set(i) == {"id", "value"} and type(i["id"]) is int for i in items)
    )
    if not good:
        raise InputError(f'--field custom_fields は [{{"id": <整数>, "value": <値>}}] の JSON で書く: {text!r}')
    return items


def _field_args(given: Sequence[str]) -> dict[str, Any]:
    """`--field k=v` の並び。使ってよい名前かは `write.py` が許可の表と照らす。"""
    out: dict[str, Any] = {}
    for text in given:
        name, sep, value = text.partition("=")
        if not sep or not name:
            raise InputError(f"--field は <項目>=<値> で書く: {text!r}")
        if name in out:
            raise InputError(f"--field の項目 {name} が 2 つある")
        out[name] = _custom_fields(value) if name == "custom_fields" else value
    return out


def _overlay_fields(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Any]:
    """下書きの項目に `--field` の項目を重ねる。カスタムフィールドは ID ごとに重ねる（前の値を落とさない）。"""
    out = {**old, **new}
    if "custom_fields" in old and "custom_fields" in new:
        out["custom_fields"] = list({i["id"]: i for i in (*old["custom_fields"], *new["custom_fields"])}.values())
    return out


class _Want(NamedTuple):
    """`--draft` の下書きが合うべき、打ったサブコマンドの操作と対象。"""

    op: str
    target: Any
    key: Optional[str] = None
    also: Mapping[str, Any] = {}


def _load_draft(ctx: TicketsContext, ident: str, want: _Want) -> Mapping[str, Any]:
    """下書きを読み、操作の種類・対象・由来のキーが打った引数と合うことを確かめる。"""
    doc = write.load_draft(ctx, ident)
    expected = {"op": want.op, "target": want.target, **want.also}
    if want.key is not None:
        expected["source"] = want.key
    for name, value in expected.items():
        if doc.get(name) != value:
            raise InputError(
                f"下書き {ident} は使えない: {name} が {doc.get(name)!r}（打った引数では {value!r}。"
                f"下書きの操作は {doc.get('op')}、対象は {doc.get('target')}）"
            )
    return doc


def _draft_extra(op: write.Op, draft: Mapping[str, Any], ident: str, given: Mapping[str, Any]) -> dict[str, Any]:
    """下書きの項目に `--field` を重ねる。下書きから来た名前は、経路を下書きと示して許可の表と照らす。"""
    return _overlay_fields(write.allowed_fields(op, draft["extra"], f"下書き {ident}"), given)


def _need_one_route(args: argparse.Namespace, needed: Sequence[str], excluded: Sequence[str]) -> None:
    """`--draft` が無ければ `needed` がすべて必要で、あれば `excluded` を受けない。"""
    values = vars(args)
    if args.draft is None:
        missing = [n for n in needed if values[n] is None]
        if missing:
            raise InputError(f"{'・'.join(f'--{n}' for n in missing)} が無い（前に止まった書き込みの続きなら --draft <識別子>）")
        return
    extra = [n for n in excluded if values[n] is not None]
    if extra:
        raise InputError(f"--draft と {'・'.join('--' + n.replace('_', '-') for n in extra)} は一緒に渡せない（内容は下書きから読む）")


def _key_arg(text: str) -> str:
    if not text.strip():
        raise InputError("--key が空")
    return text


# --- 出力 ---


def _result_shape() -> dict[str, Any]:
    """結果のスキーマの `metrics` と `items` の形。"""
    return contracts.load_json(f"schemas/io/{TOOL}.result.schema.json")["properties"]


def _marked_text(split: issue_body.SplitBody) -> str:
    """人が書いた本文。NDF のまとまりの位置に目印の行を置く（`edit` が同じ位置へ戻す）。"""
    return split.before + write.BLOCK_MARK + split.after if split.sections else split.before + split.after


def _ticket_row(found: Ticket, shape: Mapping[str, Any]) -> dict[str, Any]:
    """チケットの項目のうち、結果のスキーマの項目の表 `shape` にあるもの（返す項目はスキーマだけが決める）。本文は人が書いた部分にする。"""
    row = {k: v for k, v in found.raw.items() if k in shape}
    return {**row, "parent": found.parent_id, "description": _marked_text(issue_body.split_body(found.description))}


def _note_row(note: Note) -> dict[str, Any]:
    """注記 1 件。NDF のまとまりだけの注記は、種類と中身にして返す。"""
    block = issue_body.decode_block(note.text)
    whole = block is not None and note.text.strip().startswith("<pre>") and note.text.strip().endswith("</pre>")
    row = dataclasses.asdict(note)
    del row["details"]
    return {**row, "kind": None if block is None else block.kind, "text": block.text if block is not None and whole else note.text}


def _write_outcome(done: WriteResult, what: str) -> Outcome:
    """書き込みの結果。送らなかった理由と、上書きした人の編集を出す。"""
    metrics = {
        "number": done.number,
        "sent": done.sent,
        "skipped": done.skipped,
        "closed": done.closed,
        "ident": done.ident,
        "overwritten": None if done.overwritten is None else [o._asdict() for o in done.overwritten],
    }
    warnings = []
    if done.overwritten:
        journals = "・".join(str(o.journal_id) for o in done.overwritten)
        warnings.append(f"読んでから書くまでの間の人の編集を上書きした（履歴 {journals}）")
    if done.overwritten is None:
        warnings.append("人の編集を上書きしたかを履歴から確かめられなかった")
    note = "" if done.skipped is None else f"（送らなかったもの: {done.skipped}）"
    return result.result(TOOL, result.OK, f"チケット {tracker.ticket_ref(done.number)} {what}{note}", metrics=metrics, warnings=warnings)


# --- 読み取り ---


def _on_show(ctx: TicketsContext, args: argparse.Namespace) -> Outcome:
    found = read.ticket(ctx, tracker.parse_ref(args.number, ctx.cfg))
    metrics = {
        **_ticket_row(found, _result_shape()["metrics"]["properties"]),
        "sections": issue_body.split_body(found.description).sections,
        "read_at": found.read_at,
    }
    notes = [_note_row(n) for n in found.notes if n.text]
    return result.result(
        TOOL, result.OK, f"チケット {tracker.ticket_ref(found.number)} を読んだ（注記 {len(notes)} 件）", items=notes, metrics=metrics
    )


def _on_search(ctx: TicketsContext, args: argparse.Namespace) -> Outcome:
    found = read.search_all(ctx, args.words)
    metrics = dict(tickets=len(found.results), complete=found.complete)
    if found.complete:
        return result.result(TOOL, result.OK, f"{len(found.results)} 件見つけた", items=found.results, metrics=metrics)
    detail = f"検索の結果を読み切れなかった（読めたのは {len(found.results)} 件）。重複が無いとは判断せず、語を絞って検索し直す"
    gaps = [{"kind": "search", "name": args.words, "reason": "検索の結果が読むページの上限を超えた"}]
    return result.stopped(TOOL, "incomplete", detail, items=found.results, metrics=metrics, gaps=gaps)


def _on_list(ctx: TicketsContext, args: argparse.Namespace) -> Outcome:
    parent = None if args.parent is None else tracker.parse_ref(args.parent, ctx.cfg)
    params = dict(project_id=str(read.project_id(ctx)), status_id="*" if args.state == "all" else args.state)
    if parent is not None:
        params |= dict(parent_id=str(parent))
    shape = _result_shape()["items"]["items"]["properties"]
    listed = read.target_tickets if parent is None else read.ticket_list  # 親を名指ししたら、抽出条件の外の子も出す
    rows = [_ticket_row(t, shape) for t in listed(ctx, params)]
    return result.result(TOOL, result.OK, f"チケットを {len(rows)} 件読んだ", items=rows, metrics={"tickets": len(rows)})


# --- 走査 ---


def _candidate_named(found: scan.Found, name: str) -> Optional[scan.Candidate]:
    """名前 `name` の候補。`今は決めない` なら None。候補に無ければ `InputError`。"""
    known = {c.label: c for c in (*found.picked.options, found.picked.best) if c is not None}
    if name == scan.LATER:
        return None
    if name not in known:
        raise InputError(f"候補に無い名前: {name}（候補: {' / '.join(known)}）")
    return known[name]


def _save_scan(ctx: TicketsContext, found: scan.Found, chosen: Optional[scan.Candidate], want: scan.Want) -> tuple[str, bool, scan.Asked]:
    """求めに応じて条件を書くか質問を出す。`(要約の続き, 書いたか, 質問)`。"""
    idle = scan.Asked("")
    if not want.write:
        return f"設定は変えていない（書くなら {scan.COMMAND} --write）", False, idle
    if scan.by_hand(ctx) and not want.replace:
        return "今の条件は人が書いたものなので変えていない（人が求めたときだけ --replace を付ける）", False, idle
    if chosen is None and want.pick is None:
        asked = scan.ask_once(ctx, found)
        if asked.answer is None:
            return asked.summary, False, asked
        chosen = _candidate_named(found, asked.answer)
    if chosen is None:
        return "決めないと選ばれたので、設定は変えていない", False, idle
    done = scan.write_filter(ctx, found, chosen)
    said = f"{chosen.label}で {tracker.FILTER_KEY} に書いた。コミットして共有する" if done else "今の条件と同じなので書いていない"
    return said, done, idle


def _on_scan(ctx: TicketsContext, args: argparse.Namespace) -> Outcome:
    want = scan.Want(args.write or args.replace, args.replace, args.pick)
    found = scan.look(ctx)
    chosen = found.picked.best if want.pick is None else _candidate_named(found, want.pick)
    then, written, asked = _save_scan(ctx, found, chosen, want)
    report = {
        **found.metrics,
        "chosen": None if chosen is None else scan.candidate_row(found, chosen),
        "reason": None if chosen is None else scan.choice_reason(found, chosen),
        "difference": None if chosen is None else scan.difference(found, chosen),
        "options": [scan.candidate_row(found, c) for c in scan.options_of(found)],
        "written": written,
    }
    head = "候補が割れて決められない" if chosen is None else scan.choice_reason(found, chosen)
    metrics = {"scan": report, **asked.metrics}
    return result.result(TOOL, result.OK, f"{head}。{then}", metrics=metrics, warnings=found.warnings, next=asked.next)


# --- 書き込み ---


def _on_create(ctx: TicketsContext, args: argparse.Namespace) -> Outcome:
    _need_one_route(args, ("file", "key"), ("file",))
    extra = _field_args(args.field)
    if args.draft is None:
        done = write.create(ctx, _read_content(args.file), _key_arg(args.key), args.resend, extra=extra)
    else:
        doc = _load_draft(ctx, args.draft, _Want("create", ctx.cfg.project, args.key))
        extra = _draft_extra(write.Op.create, doc, args.draft, extra)
        done = write.create(ctx, doc["fields"], doc["source"], args.resend, doc["keep_last"], extra)
    if done.sent and "assigned_to_id" not in extra:  # 前に起票したチケットの担当者は変えない
        write.assign_self(ctx, done.number)
    return _write_outcome(done, "を起票した" if done.sent else "は起票済み")


def _on_note(ctx: TicketsContext, args: argparse.Namespace) -> Outcome:
    _need_one_route(args, ("kind", "key", "file"), ("file",))
    number = tracker.parse_ref(args.number, ctx.cfg)
    if args.draft is None:
        kind, origin, text = args.kind, f"{args.kind}:{_key_arg(args.key)}", _read_note(args.file)
    else:
        doc = _load_draft(ctx, args.draft, _Want("note", number, also={} if args.kind is None else {"kind": args.kind}))
        kind, origin, text = doc["kind"], doc["source"], doc["text"]
        if kind not in NOTE_KINDS:
            raise InputError(f"下書き {args.draft} の種類 {kind} は note では書けない（書ける種類: {'・'.join(NOTE_KINDS)}）")
        if args.key is not None and origin != f"{kind}:{args.key}":
            raise InputError(f"--key {args.key} が下書き {args.draft} の由来のキー {origin} と違う")
    return _write_outcome(write.note(ctx, number, kind, text, origin, args.resend), "に注記を書いた")


def _on_edit(ctx: TicketsContext, args: argparse.Namespace) -> Outcome:
    number = tracker.parse_ref(args.number, ctx.cfg)
    return _write_outcome(write.edit_human(ctx, number, _input_text(args.file), args.since), "の本文を書き換えた")


def _on_status(ctx: TicketsContext, args: argparse.Namespace) -> Outcome:
    _need_one_route(args, ("key",), ("note_file",))
    number = tracker.parse_ref(args.number, ctx.cfg)
    extra = _field_args(args.field)
    if args.draft is None:
        origin, notes = _key_arg(args.key), None if args.note_file is None else _read_note(args.note_file)
    else:
        doc = _load_draft(ctx, args.draft, _Want("close", number, args.key, {"which": args.to}))
        origin, notes = doc["source"], doc["notes"]
        extra = _draft_extra(write.Op.status, doc, args.draft, extra)
    done = write.set_status(ctx, number, args.to, origin, notes, write.StatusOpts(extra, args.resend))
    return _write_outcome(done, f"の状態を {args.to} にした" if done.skipped is None else "の状態は変えていない")


def _on_parent(ctx: TicketsContext, args: argparse.Namespace) -> Outcome:
    child = tracker.parse_ref(args.number, ctx.cfg)
    parent = None if args.none else tracker.parse_ref(args.parent, ctx.cfg)
    done = write.set_attrs(ctx, child, {"parent_issue_id": parent})
    return _write_outcome(done, "の親チケットを変えた" if parent is not None else "の親チケットを外した")


# --- 停止 ---


def _resume_hint(args: argparse.Namespace, draft: str) -> str:
    """422 で止まった書き込みを、下書きから続けるコマンド。"""
    where = "" if args.command == "create" else f" {args.number}"
    to = f" {args.to}" if args.command == "status" else ""
    head = f"ndf {TOOL} {args.command}{where}{to} --draft {draft}"
    if args.command == "note":
        return f"原因を Redmine で直して `{head}` で続ける（内容を直すなら --draft の代わりに直した --file を渡す）"
    return f"足りない項目の値を人に確かめ、`{head} --field <項目>=<値>` で続ける"


def _kept_draft(ctx: Optional[TicketsContext], exc: Exception) -> Optional[str]:
    """失敗した書き込みの下書きの識別子。下書きが残っていなければ `None`。"""
    ident = exc.ident if isinstance(exc, WriteError) else None
    return ident if ctx is not None and ident is not None and ident in write.drafts_of(ctx) else None


def _ticket_stop(args: argparse.Namespace, ctx: Optional[TicketsContext], exc: Exception) -> Outcome:
    """失敗を停止の結果にする。種類・拒否の理由・対象・下書きを `metrics` に出す。"""
    known = isinstance(exc, (WriteError, RedmineError))
    metrics: dict[str, Any] = {"error": str(exc.kind) if known else _ERRORS[type(exc)], "errors": list(exc.errors) if known else []}
    if isinstance(exc, WriteError):
        metrics |= {"number": exc.number, "fields": list(exc.fields)}
    detail = str(exc)
    draft = _kept_draft(ctx, exc)
    if draft is not None:
        metrics["draft"] = draft
        if metrics["error"] == Kind.rejected:
            detail = f"{detail}。{_resume_hint(args, draft)}"
    return result.stopped(TOOL, "invalid", detail, metrics=metrics)


# サブコマンドが停止の結果にする例外と、`metrics.error` の種類（`WriteError`・`RedmineError` は例外の `kind`）
_ERRORS: dict[type[Exception], str] = {
    InputError: "invalid",
    RefError: "ref",
    ConfigError: "config",
    CopyUnavailable: "no_copy",
    places.PlaceError: "place",
    WriteError: "",
    RedmineError: "",
}


# --- 引数 ---

_NUMBER_HELP = "チケットの番号（123・#R123・redmine#123・R#123・チケットの URL）"


def _add_resume(p: argparse.ArgumentParser) -> None:
    p.add_argument("--draft", default=None, help="前に止まった書き込みの下書きの識別子（内容と由来のキーを下書きから読む）")
    p.add_argument("--resend", action="store_true", help="結果の分からない送信で止まった 1 件を、Redmine で確かめた後に送り直す")


def _add_fields(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--field",
        action="append",
        default=[],
        metavar="K=V",
        help='足す Redmine の項目（繰り返せる。例: priority_id=3。custom_fields は [{"id": 1, "value": "x"}] の JSON）',
    )


def _read_parsers(sub: Any) -> None:
    p = sub.add_parser("show", help="チケット 1 件の題・人が書いた本文・NDF のセクション・注記を読む")
    p.add_argument("number", help=_NUMBER_HELP)
    p.set_defaults(handler=_on_show)
    p = sub.add_parser("search", help="設定のプロジェクトの開いた・閉じたチケットを検索する")
    p.add_argument("words", help="検索する語")
    p.set_defaults(handler=_on_search)
    p = sub.add_parser("list", help="このリポジトリの対象のチケットを全件読む（抽出条件 issues.redmine.filter があれば当たるものだけ）")
    p.add_argument("--state", default="open", choices=("open", "closed", "all"), help="開閉での絞り込み")
    p.add_argument(f"--{PARENT}", default=None, help="この番号を親に持つチケットだけにする")
    p.set_defaults(handler=_on_list)

    p = sub.add_parser(
        "scan", help="過去の PR が指すチケットを見本に、このリポジトリの対象のチケットの抽出条件を決める（チケットは読むだけ）"
    )
    p.add_argument("--write", action="store_true", help="決めた条件を設定に書く。候補が割れたら質問を 1 回出す。人が書いた条件は変えない")
    p.add_argument("--replace", action="store_true", help="人が書いた条件も書き換える（人が求めたときだけ。--write を兼ねる）")
    p.add_argument("--pick", default=None, metavar="NAME", help="候補の名前（質問への回答か、報告の options の name）で選ぶ")
    p.set_defaults(handler=_on_scan)


def _write_parsers(sub: Any) -> None:
    p = sub.add_parser("create", help="設定のプロジェクトに起票する")
    p.add_argument("--file", type=Path, default=None, help="内容の JSON のファイル。subject（必須）・description・parent_issue_id を持つ")
    p.add_argument("--key", default=None, help="由来のキー（<元のチケット番号>-<項目の短い名前>。同じキーの起票は 1 件になる）")
    _add_fields(p)
    _add_resume(p)
    p.set_defaults(handler=_on_create)
    p = sub.add_parser("note", help="チケットに注記を書く")
    p.add_argument("number", help=_NUMBER_HELP)
    p.add_argument("--kind", default=None, choices=NOTE_KINDS, help="注記の種類（retro は振り返り、origin は起票の由来）")
    p.add_argument("--key", default=None, help="由来のキー（同じ種類とキーの注記は 1 件になる）")
    p.add_argument("--file", type=Path, default=None, help="注記の本文のファイル")
    _add_resume(p)
    p.set_defaults(handler=_on_note)
    p = sub.add_parser("edit", help="人が書いた本文だけを置き換える（NDF のまとまりは残す）")
    p.add_argument("number", help=_NUMBER_HELP)
    p.add_argument("--file", type=Path, required=True, help="show が返した description を直した本文のファイル")
    p.add_argument("--since", type=int, required=True, help="show が返した last_journal_id。後に本文の編集があれば書かずに止まる")
    p.set_defaults(handler=_on_edit)
    p = sub.add_parser("status", help="チケットの状態を変える")
    p.add_argument("number", help=_NUMBER_HELP)
    p.add_argument("to", choices=("done", "rejected", "reopen"), help="変える先（設定の issues.redmine.statuses の名前）")
    p.add_argument("--key", default=None, help="理由の注記の由来のキー（判定した PR の番号など）")
    p.add_argument("--note-file", type=Path, default=None, help="状態の変更と一緒に付ける理由の注記のファイル")
    _add_fields(p)
    _add_resume(p)
    p.set_defaults(handler=_on_status)
    p = sub.add_parser(PARENT, help="チケットの親チケットを変える・外す")
    p.add_argument("number", help=f"子の{_NUMBER_HELP}")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument(PARENT, nargs="?", default=None, help=f"親の{_NUMBER_HELP}")
    g.add_argument("--none", action="store_true", help="親チケットを外す")
    p.set_defaults(handler=_on_parent)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="Redmine で管理するリポジトリのチケットの読み書き")
    sub = p.add_subparsers(dest="command", required=True)
    _read_parsers(sub)
    _write_parsers(sub)
    return p


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    handler: Callable[[TicketsContext, argparse.Namespace], Outcome] = args.handler
    ctx: Optional[TicketsContext] = None
    try:
        ctx = open_context()
        out = handler(ctx, args)
    except tuple(_ERRORS) as exc:
        out = _ticket_stop(args, ctx, exc)
    return result.emit(out)
