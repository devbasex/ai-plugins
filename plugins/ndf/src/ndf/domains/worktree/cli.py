"""`ndf worktree` のサブコマンド。

    ndf worktree create <ブランチ> [--from <起点>] [--state-dir <dir>]   # 作業場所を用意する（結果の outputs に worktree と branch）
    ndf worktree create --ticket <番号> --summary <要約> [...]          # Redmine の作業の全体のブランチ <branch_prefix><番号>-<要約> を用意する
    ndf worktree list                               # 保存先 .worktrees/ の下の worktree の一覧
    ndf worktree cleanup [--dry-run]                # マージ済みのブランチの worktree を片付ける
    ndf worktree session                            # メインディレクトリの逸脱を伝え、設定で有効ならブランチを追従する
    ndf worktree merged <PR番号>... [--snapshot <JSON>]   # マージの後のクリーンアップ（worktree・ブランチ・マージ）
    ndf worktree remove --machine <ID> --redo <redo_recorded の payload.redo>   # 開き直した設計の作り直し用の作業場所を外す
    ndf worktree trash --ref <コミット> [--yes --only <退避先>...]   # 本番に出た退避先を挙げる（承認した名前だけ消す）
    ndf worktree sweep                              # マージ・クローズの後に残ったブランチ・worktree・退避先を片付ける（ndf run の始めに毎回呼ぶ）
    ndf worktree init [--force] | check             # 設定を作る・設定の状態を出す
    ndf worktree deps|localenv|testenv ...          # worktree の環境（cli_env）

どのサブコマンドも今の位置（`--cwd`。既定はカレントディレクトリ）のリポジトリを対象にし、設定はメインディレクトリから読む。
"""

from __future__ import annotations

import argparse
import functools
import importlib
import os
from pathlib import Path
from typing import Any, Callable

from filelock import Timeout

from ndf import cli, identity
from ndf.adapters import github as github_mod
from ndf.adapters.git import Git, GitError
from ndf.contracts import result
from ndf.core import durable, places
from ndf.domains.worktree import (
    cleanup,
    cleanup_decide,
    cli_env,
    compose_sweep,
    compose_sweep_decide,
    create,
    ndf_settings,
    deps,
    follow,
    localenv,
    merged,
    outcomes,
    repo,
    session_decide,
    setup,
    sweep,
    testenv,
    trash,
)
from ndf.testing.command import parse_period
from ndf.progress import command, model, stages, store

TOOL = cli.tool_of(__name__)
COMMANDS = {
    "create": "作業場所（ブランチの worktree）を用意する",
    "list": "保存先の下の worktree の一覧",
    "cleanup": "マージ済みのブランチの worktree を片付ける",
    "session": "メインディレクトリの逸脱（未コミットの変更）を伝える文を出す",
    "merged": "マージ済みの PR のブランチの worktree とブランチを外し、メインディレクトリをマージする",
    cleanup_decide.REMOVE: "開き直した設計の作り直し用の作業場所とブランチを外す（対象はステートマシンの記録から引く）",
    "trash": "本番に出たブランチの退避先を挙げる。承認した名前だけを消す",
    "sweep": "マージした PR と、閉じて 14 日たった PR のブランチ・worktree と、リリースに入った退避先を片付ける",
    "init": f"設定（{identity.FIXED_WORDS['ndf_settings_dir']}/worktree.json）を作る",
    "check": "設定の状態とベースブランチ・本番ブランチを出す",
}


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}")
    p.add_argument("--cwd", type=Path, default=None, help="対象のリポジトリの中の位置（既定はカレントディレクトリ）")
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser("create", help=COMMANDS["create"])
    c.add_argument("branch", nargs="?", default=None)
    c.add_argument(
        "--ticket", type=int, default=None, help="Redmine のチケット番号（--summary と組で、作業の全体のブランチの名前を組み立てる）"
    )
    c.add_argument("--summary", default=None, help="作業の全体のブランチの名前の要約（英小文字・数字を - でつなぐ。--ticket と組で渡す）")
    c.add_argument("--from", dest="start", default=None, help="worktree を切る起点（既定はブランチ戦略の設定のスプリントの起点）")
    c.add_argument("--state-dir", type=Path, default=None,
                   help="スプリントの状態の保存先。渡すとブランチ戦略の設定の全体をスナップショットとして書く（スプリントの開始）")  # fmt: skip
    c.add_argument(
        "--require-fetch",
        action="store_true",
        help="ベースブランチを指定して取得し、取れなければ作らずに止める（既定は取得済みの参照で続ける）",
    )
    sub.add_parser("list", help=COMMANDS["list"])
    k = sub.add_parser("cleanup", help=COMMANDS["cleanup"])
    k.add_argument(cli.DRY_RUN, action="store_true", help="判断だけを出し、何も消さない")
    sub.add_parser("session", help=COMMANDS["session"])
    m = sub.add_parser("merged", help=COMMANDS["merged"])
    m.add_argument("prs", nargs="+", type=int, metavar="PR番号")
    m.add_argument(
        "--snapshot",
        type=Path,
        default=None,
        help="スプリントの開始時のブランチ戦略のスナップショット（create --state-dir が書いたファイル）",
    )
    r = sub.add_parser(cleanup_decide.REMOVE, help=COMMANDS[cleanup_decide.REMOVE])
    r.add_argument(model.MACHINE_FLAG, required=True, help="作り直しを記録したステートマシンの ID")
    r.add_argument("--redo", required=True, type=int, help="`ndf progress show <ID>` の履歴にある `redo_recorded` の `payload.redo` の値")
    r.add_argument("--no-wait", action="store_true", help="メインディレクトリの排他を待たず、取れなければすぐに止まる")
    t = sub.add_parser("trash", help=COMMANDS["trash"])
    t.add_argument("--ref", required=True, help="本番に出たコミット（タグ・本番チャネル）")
    t.add_argument("--yes", action="store_true", help="--only の退避先を消す。人が候補を見て承認したときだけ付ける")
    t.add_argument("--only", nargs="+", default=[], metavar="退避先")
    sub.add_parser("sweep", help=COMMANDS["sweep"])
    i = sub.add_parser("init", help=COMMANDS["init"])
    i.add_argument("--force", action="store_true", help="既にある設定を書き直す")
    sub.add_parser("check", help=COMMANDS["check"])
    cli_env.add_parsers(sub)
    return p


def _create(args: argparse.Namespace, where: repo.Location) -> dict[str, Any]:
    try:
        branch = create.resolve_branch(where.main_dir, args.branch, args.ticket, args.summary)
        got = create.create(where.main_dir, branch, args.start, state_dir=args.state_dir, require_fetch=args.require_fetch)
    except create.CreateError as exc:
        return result.stopped(TOOL, exc.kind, str(exc), items=exc.items)
    outputs = {"worktree": str(got.path), "branch": got.branch}
    item: dict[str, Any] = {
        "path": str(got.path),
        "branch": got.branch,
        "base": got.base,
        "start_ref": got.start_ref,
        "new_branch": got.new_branch,
    }
    if got.snapshot is not None:
        item["snapshot"] = got.snapshot
    found = [item, *got.disks, *([got.shared] if got.shared is not None else [])]
    return result.result(
        TOOL, result.OK, f"worktree を用意した: {got.path}（起点 {got.base}）", found, outputs=outputs, warnings=got.warnings
    )


def _list(args: argparse.Namespace, where: repo.Location) -> dict[str, Any]:
    items = repo.dev_worktrees(where.main_dir, Git(where.main_dir).worktrees())
    rows = [{"path": str(w.path), "branch": w.branch, "head": w.head, "prunable": w.prunable, "locked": w.locked} for w in items]
    return result.result(TOOL, result.OK, f"worktree は {len(rows)} 件", rows, {"count": len(rows)})


def _hub(main: Git) -> github_mod.GitHub:
    """メインディレクトリの origin のリポジトリを読む GitHub の窓口。"""
    return github_mod.GitHub(main.remote_repo(), github_mod.client())


def _cleanup(args: argparse.Namespace, where: repo.Location) -> dict[str, Any]:
    main = Git(where.main_dir)
    hub = _hub(main)
    got = cleanup.cleanup(where.main_dir, args.cwd, hub, dry_run=args.dry_run, git=main)
    removed = sum(1 for o in got if o.removed)
    metrics = {"worktrees": len(got), "removed": removed, "branches_deleted": sum(1 for o in got if o.branch_deleted)}
    warnings = [f"{o.path}: {o.note}" for o in got if o.note]
    verb = "消す候補" if args.dry_run else "消した worktree"
    return result.result(TOOL, result.OK, f"{verb}: {sum(1 for o in got if o.verdict == cleanup_decide.REMOVE)} 件（見た {len(got)} 件）",
                         [o.item() for o in got], metrics, warnings=warnings)  # fmt: skip


def _session(args: argparse.Namespace, where: repo.Location) -> dict[str, Any]:
    decl = ndf_settings.load(where.main_dir)
    dirty = repo.dirty_paths(Git(where.main_dir))
    text = session_decide.deviation(dirty, where.in_worktree, decl is not None, decl is not None and decl.follow_branch)
    moved = None if where.in_worktree else follow.follow(where.main_dir, decl)
    items = [{"context": x} for x in (text, moved) if x is not None]
    summary = "メインディレクトリに未コミットの変更がある" if text is not None else "伝えることは無い"
    return result.result(TOOL, result.OK, summary, items, {"dirty": len(dirty), "followed": moved is not None})


def _merged(args: argparse.Namespace, where: repo.Location) -> dict[str, Any]:
    main = Git(where.main_dir)
    hub = _hub(main)
    rec = merged.after_merge(where.main_dir, args.prs, hub, args.snapshot)
    counted = (("worktree", outcomes.REMOVED), ("branch", outcomes.DELETED), ("worktree", outcomes.KEPT), ("branch", outcomes.KEPT))
    metrics = {f"{kind}:{word}": rec.count(kind, word) for kind, word in counted}
    summary = f"worktree {metrics['worktree:removed']} 件を外し、ブランチ {metrics['branch:deleted']} 件を消した（残した {metrics['worktree:kept'] + metrics['branch:kept']} 件）"
    if rec.stopped is not None:
        return result.stopped(TOOL, "refused", rec.stopped, items=rec.items)
    return result.result(TOOL, result.OK, summary, rec.items, metrics)


def _redos_of(cwd: Path, machine_id: str) -> dict[int, dict[str, Any]]:
    """ステートマシンの作り直しの記録（番号 → 最新の値）。無いか、別のリポジトリのステートマシンなら空。

    DB は読むだけで開き（`store.open_existing`）、今の定義の改訂の作り直しの事象だけを読む。用意か移行が要れば `StoreStopped`。"""
    root = command.store_root_of(cwd)
    with store.open_existing(store.default_url(root), root) as st, store.transaction(st) as conn:
        meta = store.read_machine(conn, machine_id)
        if meta is None or meta["repo"] != command.repo_id(cwd):
            return {}
        rev, _ = store.read_definition(conn, machine_id)
        found = [ev.draft.payload for ev in store.read_kind(conn, machine_id, stages.REDO_EVENT, rev)]
    return {p["redo"]: dict(p) for p in found if p is not None}


def _redo_read(cwd: Path, machine_id: str, number: int) -> merged.RedoRead:
    """番号 `number` の作り直しの記録と、後の記録がその作業場所を引き継いでいるかを、1 回の読み取りから求める。"""
    records = _redos_of(cwd, machine_id)
    found = records.get(number)
    return None if found is None else (found, stages.taken_over(records, found))


def _remove(args: argparse.Namespace, where: repo.Location) -> dict[str, Any]:
    try:
        read = functools.partial(_redo_read, args.cwd, args.machine, args.redo)
        rec, found = merged.remove_redo(Git(where.main_dir), read, not args.no_wait)
    except durable.StoreStopped as exc:
        return result.stopped(TOOL, exc.kind, f"ステートマシンの記録を読めない: {exc}")
    except Timeout as exc:
        return result.stopped(TOOL, "transient", f"ほかの処理が排他を持っていて取れないので片付けない（打ち直す）: {exc}")
    if found is None:
        return result.stopped(TOOL, "refused", f"このリポジトリのステートマシン {args.machine} に作り直し {args.redo} の記録が無い")
    if rec.stopped is not None:
        return result.stopped(TOOL, "refused", f"何も消さない: {rec.stopped}")
    numbers = "・".join(f"#{m['pr']}" for m in found["merged"])
    where_is = f"マージ済みの PR {numbers} か {found['branch']}" if numbers else str(found["branch"])
    warnings = []
    for item in rec.items:
        if item["result"] != outcomes.KEPT:
            continue
        hint = f"。内容は {where_is} にある。消すなら確かめて git branch -D {item['name']}" if item["kind"] == "branch" else ""
        why = item["reason"] if "reason" in item else ""
        warnings.append(f"作り直し用の {item['kind']} {item['name']} が残った: {why}{hint}")
    return result.result(TOOL, result.OK, "作り直し用の作業場所を片付けた", rec.items, warnings=warnings)


def _trash(args: argparse.Namespace, where: repo.Location) -> dict[str, Any]:
    if args.yes != bool(args.only):
        return result.stopped(TOOL, "invalid", "--yes には承認した退避先の名前を --only で渡す")
    main = Git(where.main_dir)
    target = main.rev_parse(args.ref)
    done = trash.sweep(main, target, args.only) if args.yes else []
    items = [{"name": c.name, "branch": c.branch, "released": c.released, "reason": c.reason, "removed": c.name in done}
             for c in trash.candidates(main, target)]  # fmt: skip
    ready = [i["name"] for i in items if i["released"]]
    nxt = result.command(TOOL, "trash", "--ref", args.ref, "--yes", "--only", *ready) if ready and not args.yes else None
    return result.result(TOOL, result.OK, f"消した {len(done)} 件・回収の候補 {len(ready)} 件（候補は人が見て承認してから消す）",
                         items, {"removed": len(done), "candidates": len(ready)}, next=nxt)  # fmt: skip


def _sweep(args: argparse.Namespace, where: repo.Location) -> dict[str, Any]:
    try:
        # `ndf run` が片付け（この領域）を import するので、逆向きは打ったときにだけ読み込む
        report = importlib.import_module("ndf.domains.run.report")
        in_use = functools.partial(report.branch_in_use, places.resolve("ndf-run", where.main_dir))
        rec = sweep.sweep(where.main_dir, _hub(Git(where.main_dir)), in_use, args.cwd)
    except Timeout as exc:
        return result.stopped(TOOL, "transient", f"ほかの処理が排他を持っていて取れないので片付けない（あとでもう一度実行する）: {exc}")
    counted = (
        ("worktree", outcomes.REMOVED),
        ("branch", outcomes.DELETED),
        (sweep.REMOTE, outcomes.DELETED),
        (sweep.TRASH, outcomes.REMOVED),
    )
    metrics = {f"{kind}:{word}": rec.count(kind, word) for kind, word in counted}
    warnings = sweep.kept_notes(rec)  # 消さずに残したもの（未コミットの変更・push していないコミットなど）を知らせる
    summary = (f"worktree {metrics['worktree:removed']} 件・ブランチ {metrics['branch:deleted']} 件・リモートのブランチ "
               f"{metrics[sweep.REMOTE + ':deleted']} 件・退避先 {metrics[sweep.TRASH + ':removed']} 件を消した（残して知らせる {len(warnings)} 件）")  # fmt: skip
    return result.result(TOOL, result.OK, summary, rec.items, {**metrics, "kept": len(warnings)}, warnings=warnings)


def _init(args: argparse.Namespace, where: repo.Location) -> dict[str, Any]:
    try:
        got = setup.init(where.main_dir, args.force)
    except setup.SetupError as exc:
        return result.stopped(TOOL, "refused", str(exc))
    summary = f"設定を作った: {got.path}（コミットする）" if got.written else f"設定は既にある: {got.path}"
    # outputs はスプリントの文脈の閉じた語彙だけを持つ（設定のパスは工程どうしで渡す値ではない）
    return result.result(TOOL, result.OK, summary, [{"path": str(got.path), "written": got.written}], warnings=list(got.warnings))


def _check(args: argparse.Namespace, where: repo.Location) -> dict[str, Any]:
    got = setup.state(where.main_dir)
    items: list[dict[str, Any]] = [{"ndf_settings": got.state, "detail": got.detail}]
    if got.decl is not None:
        items.append({"local_ignored": list(got.decl.local_ignored)})
    if got.state != setup.UNREADABLE:
        try:
            strategy = ndf_settings.strategy(where.main_dir)
        except ndf_settings.NdfSettingsError as exc:
            return result.stopped(TOOL, "precondition", str(exc), items=items)
        items.append({"base": strategy.base, "production": strategy.production, "sprint_start": strategy.sprint_start_ref()})
    if got.state == setup.UNREADABLE:
        return result.stopped(TOOL, "precondition", got.detail, items=items)
    return result.result(TOOL, result.OK, f"設定: {got.state}", items, {"present": got.state == setup.PRESENT})


def _testenv_sweep(args: argparse.Namespace, where: repo.Location) -> dict[str, Any]:
    """割り当ての無い環境の見回り。`--apply` が無ければ見るだけ。"""
    try:
        idle = parse_period(args.idle) if args.idle is not None else None
    except ValueError as exc:
        return result.stopped(TOOL, "invalid", f"--idle: {exc}")
    main, decl = Git(where.main_dir), ndf_settings.load(where.main_dir)
    pick = merged.merged_branches(main, where.main_dir, _hub(main), sweep.strategy_or_none(where.main_dir), main.remote())
    limit = decl.max_running if decl is not None else None
    items = compose_sweep.sweep(where.main_dir, pick, compose_sweep.Options(limit, idle, args.apply, args.volumes))
    if args.apply:
        count = {word: sum(1 for i in items if i["result"] == word) for word in (outcomes.RECLAIMED, outcomes.STOPPED)}
        return result.result(TOOL, result.OK, f"外した: {count[outcomes.RECLAIMED]} 件・止めた: {count[outcomes.STOPPED]} 件", items)
    verdicts = [i["verdict"] for i in items if "verdict" in i]
    removes = sum(1 for v in verdicts if v in compose_sweep_decide.REMOVES)
    stops = sum(1 for v in verdicts if v in compose_sweep_decide.STOPS)
    return result.result(TOOL, result.OK, f"見ただけ: 外す {removes} 件・止める {stops} 件（片付けるなら --apply を付ける）", items)


def _testenv(args: argparse.Namespace, where: repo.Location) -> dict[str, Any]:
    return _testenv_sweep(args, where) if args.action == "sweep" else cli_env.run_testenv(TOOL, args)


def _env(run: Callable[[str, argparse.Namespace], dict[str, Any]]) -> Callable[[argparse.Namespace, repo.Location], dict[str, Any]]:
    return lambda args, where: run(TOOL, args)


HANDLERS: dict[str, Callable[[argparse.Namespace, repo.Location], dict[str, Any]]] = {
    "create": _create,
    "list": _list,
    "cleanup": _cleanup,
    "session": _session,
    "merged": _merged,
    cleanup_decide.REMOVE: _remove,
    "trash": _trash,
    "sweep": _sweep,
    "init": _init,
    "check": _check,
    deps.SECTION: _env(cli_env.run_deps),
    localenv.SECTION: _env(cli_env.run_localenv),
    testenv.SECTION: _testenv,
}


def _run(args: argparse.Namespace) -> dict[str, Any]:
    args.cwd = Path(os.path.realpath(args.cwd if args.cwd is not None else Path.cwd()))
    try:
        where = repo.locate(Git(args.cwd))
    except GitError as exc:
        return result.stopped(TOOL, "precondition", f"git のリポジトリの中で打つ: {exc}")
    try:
        return HANDLERS[args.command](args, where)
    except ndf_settings.NdfSettingsError as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    except GitError as exc:
        return result.stopped(TOOL, "unknown", str(exc))
    except places.PlaceError as exc:
        return result.stopped(TOOL, exc.kind, str(exc))
    except github_mod.GitHubError as exc:
        kind = "infra_wait" if exc.retry_after is not None else "unknown"
        return result.stopped(TOOL, kind, str(exc), retry_after=exc.retry_after)


def main(argv: list[str]) -> int:
    return result.emit(_run(_parser().parse_args(argv)))
