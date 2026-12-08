"""`ndf progress units`: レビューの単位を扱うサブコマンド（#3702 の決定 12）。

ndf progress units run <ステートマシンの ID> [--cwd <作業場所>]
ndf progress units sync [<ステートマシンの ID>] [--cwd <作業場所>]
ndf progress units guard --issue <N>... --base <ブランチ> --branch <ブランチ> --unit-file=<ファイルか空>
    [--criteria <課題>:<番号>]... [--no-criteria] [--cwd <作業場所>]

`run` は工程「実装」だけを、`ndf progress next` と同じ処理（`run.decide`・`run.play_move`）で流し、同じ工程のイベントを書く。
別の流し方を持つと、失敗や回答の待ちが記録に残らず、開始前の検査も抜ける。`next` との違いは、別のプロセスを起動せず
その場で流すことと、工程「実装」の外へ進まないことの 2 つである。承認した HEAD や、承認が要らないという指定は引数で受けない。

`sync` は承認した文書をスプリントブランチへ反映する（`units_sync`。決定 1・11）。ID を省けば環境変数 `NDF_MACHINE_ID` を読む
（工程のステップが打つ形）。

`guard` は実装のプランが実装の前に打つ確かめ（`units_guard`。決定 12）で、人は打たない。

サブコマンドの引数は `add_parsers` が `ndf progress` の解析器へ足し、エントリポイント（`ndf.progress.gate`）が `handle_units` へ渡す。
"""

from __future__ import annotations

import argparse
import contextlib
import os
from pathlib import Path
from typing import Any

from ndf import identity
from ndf.adapters import github
from ndf.contracts import result
from ndf.core import route
from ndf.core.route import acceptance_args
from ndf.progress import command, design_record, model, run, store, units_guard, units_invoke, units_sync, units_wait
from ndf.progress.run_view import completion_warnings

# `sync` の ID を省いたときに読む環境変数（工程の script のステップへ `run` が渡す）
MACHINE_ID_ENV = identity.env_name("machine-id")
_PLAYABLE = (run.Action.START, run.Action.RESUME)


def add_parsers(sub: Any) -> None:
    """`ndf progress` のサブコマンドの並び `sub` へ `units` とその下のサブコマンドを足す。"""
    units = sub.add_parser("units", help="レビューの単位を扱う").add_subparsers(dest="units_action", required=True)
    units.add_parser("run", help="工程「実装」だけを next と同じ処理で流す").add_argument("machine_id")
    take = units.add_parser("sync", help="承認した文書をスプリントブランチへ反映する")
    take.add_argument("machine_id", nargs="?", help=f"省けば環境変数 {MACHINE_ID_ENV}")
    check = units.add_parser("guard", help="実装のプランを通すかを確かめる（実装のプランが打つ）")
    check.add_argument("--issue", action="append", type=int, required=True, help="プランの課題の番号（繰り返せる）")
    check.add_argument("--base", required=True, help="単位の PR のマージ先のブランチ")
    check.add_argument("--branch", required=True, help="作業のブランチ")
    check.add_argument("--unit-file", required=True, help="担当への指示を書いたファイルのパス。指示がない場合は `--unit-file=` を指定する")
    # 実装のプランは受け入れ条件の確かめの引数の並び（`{{acceptance}}`）をそのまま足すので、課題のほかのフラグは受けて使わない
    check.add_argument(route.ACCEPTANCE_CRITERIA, action="append", help="受け付けるが使わない（受け入れ条件の確かめの引数）")
    for flag in (acceptance_args.RUN, acceptance_args.MODE, acceptance_args.DIGEST):
        check.add_argument(flag, action="append", help="受け付けるが使わない（受け入れ条件の確かめの引数。#4735）")
    check.add_argument("--no-criteria", action="store_true", help="受け付けるが使わない（受け入れ条件の確かめの引数）")
    command.add_cwd(units.choices.values())


def handle_units(a: argparse.Namespace, cwd: Path) -> dict[str, Any]:
    """状態の保存先を開いてサブコマンドを打つ。`guard` は、保存先を読めなければ理由の語を `precondition` にして止める。"""
    try:
        return command.with_store(cwd, dispatch, a)
    except (*command.STOPPABLE, OSError) as exc:
        if a.units_action != "guard":
            raise
        reason = command.stopped_from(exc)["summary"] if isinstance(exc, command.STOPPABLE) else str(exc)
        return result.stopped(run.TOOL, "precondition", f"状態の保存先を読めないので、実装のプランを通さない: {reason}")


def dispatch(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    """`a.env` は `ndf progress next` と同じ外との接点（`run` だけが使う）。"""
    if a.units_action == "guard":
        return check_plan(st, a, cwd)
    if a.units_action == "sync":
        return sync_documents(st, a.machine_id or os.environ.get(MACHINE_ID_ENV), cwd)
    return run_implement(st, a.machine_id, cwd, a.env)


def check_plan(st: store.Store, a: argparse.Namespace, cwd: Path) -> dict[str, Any]:
    """実装のプランを通せば `ok`、通さなければ `refused`（指示のファイルを読めなければ `precondition`）で止まる。"""
    unit_file = (cwd / a.unit_file) if a.unit_file else None
    # 後のステップのレビュー（cross-review）が読む指示。プランの実行の環境変数は、このステップにも同じ値が渡る
    given = os.environ.get(units_invoke.UNIT_FILE_ENV)
    review_file = (cwd / given) if given else None
    try:
        repo = command.repo_id(cwd)
        reasons = units_guard.guard(st, repo, a.issue, a.base, a.branch, units_guard.Instructions(unit_file, review_file))
    except units_guard.Unreadable as exc:
        return result.stopped(run.TOOL, "precondition", str(exc))
    if reasons:
        return result.stopped(run.TOOL, "refused", "; ".join(reasons))
    return result.result(run.TOOL, result.OK, f"実装のプラン（{a.branch} → {a.base}）を通す")


def sync_documents(st: store.Store, machine_id: str | None, cwd: Path) -> dict[str, Any]:
    """承認した文書を反映する。工程のステップから打つときは呼び手がステートマシンの排他を持つので、ここでは取らない。"""
    if not machine_id:
        return result.stopped(run.TOOL, "invalid", f"ステートマシンの ID を引数か環境変数 {MACHINE_ID_ENV} で渡す")
    return units_sync.sync_approved(st, machine_id, cwd, lambda repo: github.GitHub(repo, github.client()))


def run_implement(st: store.Store, machine_id: str, cwd: Path, env: run.Env) -> dict[str, Any]:
    """工程「実装」を流す。ほかが排他を持つか、`next` が起動した作業がまだ排他を取っていなければ、何も流さず待つ結果を返す。"""
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(store.run_lock(st, machine_id))
        except model.Refused:
            return units_wait.working_report(machine_id)
        if run.launching(st, machine_id):
            return units_wait.working_report(machine_id)
        run.migrate_definition(st, machine_id)
        drive = run.Drive(st, machine_id, cwd, env, inline=True)
        return command.with_warnings(_flow(drive), before=drive.warnings)
    raise AssertionError("到達しない")


def _implement_move(d: run.Drive) -> tuple[run.View, run.Move, bool]:
    """今のステートマシンと次の 1 手と、その手が工程「実装」のものか。"""
    v = run.read(d.st, d.machine_id)
    m = run.decide(v)
    return v, m, m.stage is not None and m.stage.id == design_record.IMPLEMENT_DEFINITION.stem


def _flow(d: run.Drive) -> dict[str, Any]:
    """次の 1 手が工程「実装」の開始か続きの間だけ手を打ち、抜けた時点の状態の結果を返す。"""
    played = None
    while True:
        v, m, ours = _implement_move(d)
        if not ours or m.action not in _PLAYABLE:
            break
        played = m.stage
        out = run.play_move(d, v, m)
        if out is not None:
            return out
    if ours and m.action in (run.Action.FAILED, run.Action.GATE):
        return run.report(v, m)
    if played is not None:
        return _stage_finished(v, played.name)
    ended = _ended_stage(v)
    if ended is None:
        return _not_next(v, m)
    # 打ち直しは記録を読むだけで、進捗記録（課題と PR の本文）を読み書きしない。今の状態は `ndf progress resync` で揃える
    d.warnings.extend(completion_warnings(v, ended))
    return _stage_finished(v, ended)


def _end_event(v: run.View, stage: str) -> model.EventDraft | None:
    """工程の行の状態を最後に変えたイベント。"""
    changed = [e.draft for e in v.row_events(stage) if e.draft.state is not None]
    return changed[-1] if changed else None


def _ended_stage(v: run.View) -> str | None:
    """前の実行が工程「実装」を流し終えた（完了か、開始の条件が偽で飛ばした）なら工程の名前。打ち直しに同じ結果を返すために読む。"""
    for s in v.snap.stages:
        if s.id == design_record.IMPLEMENT_DEFINITION.stem:
            last = _end_event(v, s.name)
            return s.name if last is not None and last.kind in (run.FINISHED, "skipped") else None
    return None


def _not_next(v: run.View, m: run.Move) -> dict[str, Any]:
    where = f"工程 {m.stage.name} の {m.action}" if m.stage is not None else str(m.action)
    detail = f"次の 1 手が工程「実装」の開始か続きでないので流さない（次の 1 手は{where}）"
    return result.stopped(run.TOOL, "precondition", detail, metrics={"machine_id": v.machine_id})


def _stage_finished(v: run.View, stage: str) -> dict[str, Any]:
    """流し終えた結果。開始の条件が偽で飛ばしたときは、その条件を書く。"""
    last = _end_event(v, stage)
    assert last is not None
    summary = f"工程 {stage} を流した"
    if last.kind == "skipped":
        summary = f"工程 {stage} は{last.reason}なので飛ばした"
    nxt = result.command(run.TOOL, "next", v.machine_id)
    return result.result(run.TOOL, result.OK, summary, metrics={"machine_id": v.machine_id}, next=nxt)
