"""`ndf relay context` のサブコマンド（文脈の切り替えの 2 つの値・判定の記録・費用の見込み・作業ごとの集計。#3569・#3995）。

`relay/cli.py` から分けた。結果 JSON の tool の名前は `ndf relay` と同じ。
"""

from __future__ import annotations

import argparse
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from ndf import cli, identity
from ndf.contracts import limits, result
from ndf.core import settings
from ndf.domains.ask import window_kind
from ndf.domains.hooks import tables
from ndf.domains.relay import context_extension, context_records, context_report, context_thresholds, procinfo, registry, signals
from ndf.domains.settings import scopes

# 結果 JSON の tool の名前はサブコマンドの名前（SSOT は `cli.COMMANDS`）
TOOL = cli.tool_of(f"{__package__}.cli")
EXTEND, DECLINE = "extend", "decline"
HUMAN_ONLY = "延長に回答するのは人だけ。会話の AI の中で動くコマンドからは受けない"
CONTEXT_COMMANDS = {
    "resolve": "判断開始の値と運用上限と値ごとの出所を出す",
    "record": "再起動かマーカー（引継ぎ開始・復元完了）の 1 行を判定の記録へ足す",
    "calibrate": "判定の記録と会話の記録から費用の見込みを較正して書く",
    "extension": "上限の延長の待ちの状態を読む（--answer で、延長する・延長しないの回答を渡す）",
    "report": "作業ごとの区分の token・秒・費用・再起動・自動圧縮・品質・復元の量を集計する",
}


def _here() -> context_thresholds.Thresholds:
    """今の場所から見た設定の 2 つの値（上限を延ばした会話の中では延ばした値）。設定のファイルが読めなければ `settings.SettingsError`。"""
    got = context_thresholds.thresholds(os.environ, tables.policy_value, scopes.opened_at(Path.cwd()))
    return context_extension.applied(got, context_extension.of_session(os.environ, os.environ.get("CLAUDE_CODE_SESSION_ID")))


def _context_resolve(args: argparse.Namespace) -> int:
    try:
        got = _here()
    except settings.SettingsError as exc:
        return result.emit(result.stopped(TOOL, "invalid", str(exc)))
    summary = f"判断開始の値 {got.decide_from} / 運用上限 {got.limit}"
    metrics = {"decide_from": got.decide_from, "limit": got.limit}
    warnings = context_thresholds.auto_compact_first(got, tables.policy_value)
    return result.emit(result.result(TOOL, result.OK, summary, items=[got.as_dict()], metrics=metrics, warnings=warnings))


def _context_record(args: argparse.Namespace) -> int:
    root = context_records.toplevel(None)
    raw_sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    sid = raw_sid if raw_sid else None  # noqa: NDF501 利用者の入力: 空の CLAUDE_CODE_SESSION_ID は未設定と同じ
    work = context_records.recorded_work(args.work, sid)
    try:
        applied = _here()
    except settings.SettingsError as exc:
        return result.emit(result.stopped(TOOL, "invalid", str(exc)))
    row = context_records.record_row(sid, work, applied, args.event, args.reason)
    try:
        context_records.append(context_records.repo_key(root), row, os.environ)
    except OSError as exc:
        return result.emit(result.stopped(TOOL, "unknown", f"判定の記録へ書けない（{context_records.context_dir(os.environ)}）: {exc}"))
    label = args.event if args.event else args.verdict
    return result.emit(result.result(TOOL, result.OK, f"{label} を記録した（{work if work else 'セッションの前の行の作業'}）", items=[row]))


def _context_calibrate(args: argparse.Namespace) -> int:
    try:
        body, skipped = context_records.calibrate(context_records.toplevel(None), args.days, time.time(), os.environ)
    except OSError as exc:
        return result.emit(result.stopped(TOOL, "unknown", f"見込みのファイルへ書けない: {exc}"))
    samples = body["samples"]
    metrics = {"samples": sum(samples.values()), "skipped": skipped}
    return result.emit(result.result(TOOL, result.OK, f"見込みを較正した（標本 {samples}）", items=[body], metrics=metrics))


def _span(args: argparse.Namespace) -> Optional[tuple[float, float]]:
    """`--from`・`--until` の区切り。どちらも無ければ None。読めなければ `ValueError`。"""
    if not (args.from_ or args.until):
        return None
    lo = context_records.parse_ts(args.from_) if args.from_ else float("-inf")
    hi = context_records.parse_ts(args.until) if args.until else float("inf")
    if lo is None or hi is None:
        raise ValueError(f"--from と --until は ISO 8601 の時刻: {args.from_} / {args.until}")
    return lo, hi


def _since(args: argparse.Namespace) -> Optional[float]:
    if not args.since:
        return None
    at = context_records.parse_ts(f"{args.since}T00:00:00Z")
    if at is None:
        raise ValueError(f"--since は YYYY-MM-DD: {args.since}")
    return at


def _context_report(args: argparse.Namespace) -> int:
    try:
        span, since = _span(args), _since(args)
    except ValueError as exc:
        return result.emit(result.stopped(TOOL, "invalid", str(exc)))
    repo = context_records.repo_key(context_records.toplevel(None))
    try:
        rows, skipped = context_records.read(repo, os.environ)
    except OSError as exc:
        return result.emit(result.stopped(TOOL, "unknown", f"判定の記録を読めない: {exc}"))
    rows = [r for r in rows if since is None or context_records.at_least(r, since)]
    usage_log, usage_skipped = context_report.load_usage_log(os.environ)
    targets = [context_records.recorded_work(args.work, None)] if args.work else context_report.works(rows)
    reports = [context_report.report(w, rows, usage_log, span) for w in targets]
    metrics = {"works": len(reports), "skipped": skipped, "usage_skipped": usage_skipped}
    return result.emit(result.result(TOOL, result.OK, f"{len(reports)} 件の作業を集計した", items=reports, metrics=metrics))


def _ai_caller(environ: Mapping[str, str]) -> bool:
    """会話の AI の中から打ったか（環境変数か、親をたどって当たる claude。環境変数を外しても通さない）。"""
    return window_kind.ai_session(environ) or signals.under_relay(environ) or procinfo.first_claude(os.getpid()) is not None


def _utc_text(at: Optional[float]) -> Optional[str]:
    return None if at is None else datetime.fromtimestamp(at, timezone.utc).isoformat()


def _extension_item(name: str, row: Mapping[str, Any], reason: Optional[str]) -> dict[str, Any]:
    """延長の状態の項目 1 件。2 つの値は今この会話で効くもの。状態が無ければ `none`。"""
    if not row:
        return {"name": name, "state": "none", "reason": reason}
    times = {"since": _utc_text(row["since"]), "until": _utc_text(row["until"])}
    values = {"context": row["tokens"], **context_extension.in_effect(row).as_dict()}
    return {"name": name, "state": row["status"], "reason": reason, "session_id": row["session_id"], **times, **values}


def _context_extension(args: argparse.Namespace) -> int:
    """延長の待ちを読む（`--answer` が無い）か、人の回答を渡す。回答は待っている間の 1 回だけ受け、ほかは理由を添えて断る。"""
    if args.answer is not None and _ai_caller(os.environ):
        return result.emit(result.stopped(TOOL, "refused", HUMAN_ONLY))
    directory = registry.wrapper_dir(identity.load().state_dir, args.name)
    running = identity.lock_held(directory / registry.LOCK_FILE)
    refused = None if running else f"ラッパー {args.name} が動いていない"
    if args.answer is not None and running:
        refused = context_extension.take_reply(directory, args.answer == EXTEND, time.time, limits.seconds("relay.answer"))
    row = context_extension.read_extension(directory) if running else {}
    if args.answer is None and running:
        refused = context_extension.why_refused(row, time.time()) if row else context_extension.NOT_OFFERED
    item = _extension_item(args.name, row, refused)
    if args.answer is not None and refused is not None:
        return result.emit(result.stopped(TOOL, "refused", f"延長の回答を受けない: {refused}", items=[item]))
    return result.emit(result.result(TOOL, result.OK, f"延長の状態: {item['state']}", items=[item]))


CONTEXT_HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "resolve": _context_resolve,
    "record": _context_record,
    "calibrate": _context_calibrate,
    "extension": _context_extension,
    "report": _context_report,
}


def parser(sub: Any, help_text: str) -> None:
    """`context` のサブコマンドの parser を `sub` へ足す（`help_text` は `ndf relay` の一覧の説明）。"""
    ctx = sub.add_parser(
        "context", help=help_text, description="サブコマンド: " + " / ".join(f"{k}（{v}）" for k, v in CONTEXT_COMMANDS.items())
    )
    ctx_sub = ctx.add_subparsers(dest="context_action", required=True)
    p = {name: ctx_sub.add_parser(name, help=text, description=text) for name, text in CONTEXT_COMMANDS.items()}
    kind = p["record"].add_mutually_exclusive_group(required=True)
    kind.add_argument("--verdict", choices=(context_thresholds.Verdict.RESTART.value,), help="再起動の行を書く（--reason と組む）")
    kind.add_argument("--event", choices=context_records.MARKS, help="マーカーの行を書く")
    p["record"].add_argument("--reason", choices=[r.value for r in context_thresholds.Reason], help="再起動の理由")
    p["record"].add_argument("--work", required=True, help="作業の識別子（課題番号の並び）")
    p["calibrate"].add_argument("--days", type=int, default=30, help="較正に使う直近の日数")
    p["extension"].add_argument("name", help="名前つきのラッパー")
    p["extension"].add_argument("--answer", choices=(EXTEND, DECLINE), help="人の回答（extend は延長する・decline は延長しない）")
    target = p["report"].add_mutually_exclusive_group(required=True)
    target.add_argument("--work", help="集計する作業の識別子")
    target.add_argument("--all", action="store_true", help="記録にあるすべての作業を集計する")
    p["report"].add_argument("--since", help="この日（YYYY-MM-DD）以降の判定の行だけを読む")
    p["report"].add_argument("--from", dest="from_", help="この時刻（ISO 8601）からの呼び出しと行だけを数える")
    p["report"].add_argument("--until", help="この時刻（ISO 8601）までの呼び出しと行だけを数える")
