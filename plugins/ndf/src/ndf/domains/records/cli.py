"""`ndf records` のサブコマンド（記録: 確定仕様化・引継ぎ・用語集・使用量・MVV・手順 0 の確かめ・工程の終わり）。

    ndf records glossary render [--check]          # 用語集の文書をコンテキストごとのファイルと索引に作る
    ndf records glossary meanings                  # 意味の説明に残った廃止した語
    ndf records docs build [--check]               # 文書の断片（docs/<対象>/fragments/）から文書を組み立て、断片の無いモジュール・工程を知らせる
    ndf records docs split <文書>...                # 組み立てた形の文書を断片へ分ける（断片の形へ移すとき）
    ndf records docs html <ディレクトリ> --out <出力> [--include <パターン>]... [--title <題>] [--version <値>]
                          [--source-url <URL>] [--mermaid <コマンド>]   # 文書を目次と図つきの HTML のサイトにする（#6172）
    ndf records spec finalize --spec <F>... [--remove <設計>...] [--source-of <語>=<F>...] [-m <件名>]
    ndf records handoff check <文書> [--trim --history <退避先>]
    ndf records usage stop                         # SubagentStop の hook の入力（標準入力）を使用量ログへ 1 行書く
    ndf records usage report --since <日付> --until <日付>   # JST の日付の期間の合計と閉じた課題の数
    ndf records mvv current --base <ブランチ> [--allow-mismatch]   # ベースブランチの承認済みの MVV を読み、本文をファイルに書く
    ndf records mvv signals --base <ブランチ>       # ベースブランチの MVV のバージョンで改訂の兆候を数える
    ndf records mvv answer [--version <バージョン>]         # 承認ゲートの回答（標準入力の JSON）を覆しの記録へ写す
    ndf records mvv gate --gate design|release [--machine <ID>] [--expect-pr <番号>] [--ask-human]   # 承認ゲートの直前の MVV 判定（工程の入力は環境変数 NDF_STAGE_INPUT か --machine）
    ndf records mvv cite --gate design|release --base <ブランチ> <ファイル>...   # 承認資料の根拠の行を承認済みの MVV で確かめる
    ndf records design check [--result <F>] (<ファイル>... | --base <ブランチ> [--remote <名前>])
                                                   # 番号の無い「人へ残す判断」の行を止める設計の検査（#2912）
    ndf records preflight                          # 手順 0 の 3 つの確かめ（worktree の設定・設定・MVV）
    ndf records cleanup-stage <PR番号>...           # クリーンアップを終えた PR が閉じる課題に工程の記録を付ける
    ndf records close-check <課題> [--verification <JSON> --skipped-deploy <ID> | --records <records の出力>] [--require]   # 課題を閉じてよいか（流れの設定の close を読む）
    ndf records close-release --pr <記録の PR> --version <値> [--unit <単位>] [--release <本番の PR>] --stage <最終工程> [--require]
                                                   # 対応の記録があるリリースの課題を閉じ、閉じた後に確かめ直し、確認の表を整理する（#4735）
    ndf records gws-check                          # gws の認証を確かめる
    ndf records reading prompt|add --file <JSON>   # 読み手役への指示・確認の記録
    ndf records reading check --gate <design|release> --pr <番号> [--material <ファイル>] --questions-out <ファイル>
                                   [--head <sha>] [--base <ブランチ>] [--title-sha256 <値>] [--body-sha256 <値>]
                                                   # 承認の質問を作り直し、出す前に足りないもの（#4446）

どのサブコマンドも今の位置（`--cwd`。既定はカレントディレクトリ）のリポジトリを対象にする。
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import errno
import json
import os
import secrets
import shlex
import sys
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Callable

import sqlalchemy as sa

from ndf import cli, contracts
from ndf.adapters import github as github_mod
from ndf.adapters import publish
from ndf.adapters.git import Git, GitError
from ndf.contracts import result
from ndf.domains.records import (
    cleanup_stage,
    close_decide,
    close_release,
    design_check,
    doc_parts,
    doc_site,
    glossary,
    gws,
    handoff,
    issues_cmd,
    mvv,
    mvv_gate,
    preflight,
    reading,
    requirements_cmd,
    screen_mock,
    spec,
    usage,
)
from ndf.core import acceptance_port, branch_strategy, durable, issue_body, start_point
from ndf.core.plan import runner as plan_runner
from ndf.progress import command, definition, flow, invoke, model, stage_inputs, store
from ndf.progress.invoke import INPUT_ENV
from ndf.domains.records import doc_parts_decide as dpd
from ndf.domains.records import doc_site_decide
from ndf.domains.records import glossary_decide as gd
from ndf.domains.records import spec_decide as sd
from ndf.domains.records.mvv_decide import State
from ndf.safe_read import open_regular

TOOL = cli.tool_of(__name__)
# リリース後テストの記録のスキーマ（contracts/schemas/release-verification.schema.json）
VERIFICATION = "release-verification"
# `release-steps records` の outputs の形（書き手の `cmd_records` と同じ定義。#4580）
RECORDS_OUTPUTS = "schemas/io/release-steps.result.schema.json#/$defs/records_outputs"


def _root(args: argparse.Namespace) -> Path:
    where = args.cwd if args.cwd is not None else Path.cwd()
    return Git(where).toplevel()


def _hub(root: Path, remote: str | None = None, repo: str | None = None) -> github_mod.GitHub:
    """`root` のリモート（`remote` を省けば解く）の GitHub。解き済みのリモート名を渡すと解き直さず、そのリモートの
    `<所有者>/<リポジトリ>`（`repo`）も渡すと URL を読み直さない。"""
    return _repo_hub(repo if repo is not None else Git(root).remote_repo(remote))


def _repo_hub(repo: str) -> github_mod.GitHub:
    return github_mod.GitHub(repo, github_mod.client())


def _stdin_json() -> Any:
    try:
        return json.loads(sys.stdin.read() or "null")
    except json.JSONDecodeError:  # noqa: NDF401 利用者の入力: 読めない入力は無いものとして呼び手が止める
        return None


def _glossary_meanings(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    found = glossary.check_meanings(root)
    if found:
        return result.stopped(TOOL, "check_failed", f"意味の説明に廃止した語が {len(found)} 件ある", items=found)
    return result.result(TOOL, result.OK, "意味の説明に廃止した語は無い")


def _glossary_render(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        differ = glossary.render(root, args.check)
    except gd.RenderError as exc:
        items = [{"context": cid, "lines": n} for cid, n in sorted(exc.over.items())]
        return result.stopped(TOOL, "check_failed", str(exc), items=items)
    if args.check and differ:
        return result.stopped(TOOL, "check_failed", f"用語集の文書が SSOT と違う: {len(differ)} 件", items=differ)
    verb = "今と違う" if args.check else "書いた"
    return result.result(TOOL, result.OK, f"用語集の文書: {verb}ファイル {len(differ)} 件", differ)


def _docs_build(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    built = doc_parts.build_docs(root, args.check)
    missing = doc_parts.uncovered(root)
    if missing:
        return result.stopped(TOOL, "check_failed", f"断片の無いモジュール・工程が {len(missing)} 件ある", items=missing)
    verb = "組み立てられる" if args.check else "組み立てた"
    return result.result(TOOL, result.OK, f"文書の断片から{verb}文書: {len(built)} 本", built)


def _docs_split(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    written = [row for doc in args.documents for row in doc_parts.split_doc(root, doc)]
    return result.result(TOOL, result.OK, f"文書を断片へ分けた: {len(written)} 個", written)


def _docs_html(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    source = doc_site.Source(
        args.src if args.src.is_absolute() else Path.cwd() / args.src,
        tuple(args.include) if args.include else doc_site.DEFAULT_INCLUDE,
        tuple(shlex.split(args.mermaid)),
    )
    stamp = doc_site_decide.Stamp(args.title, args.version, args.source_url)
    written = doc_site.build_site(root, source, args.out, stamp)
    return result.result(TOOL, result.OK, f"文書の HTML: {len(written)} ページを {args.out} へ書いた", written)


def _spec(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        overrides = sd.parse_overrides(args.source_of)
        paths = spec.finalize(root, args.spec, args.remove, overrides)
    except sd.SourceError as exc:
        items = [{"term": t, "reason": "missing"} for t in exc.missing]
        items += [{"term": t, "reason": "ambiguous", "files": f} for t, f in exc.ambiguous.items()]
        return result.stopped(TOOL, "precondition", str(exc), items=items)
    except gd.RenderError as exc:
        return result.stopped(TOOL, "check_failed", str(exc))
    except (ValueError, OSError) as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    items = [{"path": p} for p in paths]
    if args.message is None:
        return result.result(TOOL, result.OK, f"確定仕様化: コミットに入れるパス {len(paths)} 件", items)
    sha = spec.commit(root, paths, args.message)
    return result.result(TOOL, result.OK, f"確定仕様化をコミットした: {len(paths)} 件", items, {"commit": sha})


def _handoff(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    moved: list[str] = []
    # 相対パスは対象のリポジトリ（--cwd）の根から解く。呼び出し元の同名の文書を読み書きしない
    path = root / args.path.expanduser()
    try:
        if args.trim:
            if args.history is None:
                return result.stopped(TOOL, "invalid", "--trim には --history が要る")
            moved = handoff.trim_file(path, root / args.history.expanduser())
        report = handoff.check_file(path, root, handoff.body_limits())
    except OSError as exc:
        return result.stopped(TOOL, "precondition", f"引継ぎ文書を読み書きできない: {exc}")
    metrics = {"lines": report.lines, "bytes": report.bytes}
    items = [{"violation": v} for v in report.violations] + [{"missing_path": p} for p in report.missing_paths]
    items += [{"moved": h} for h in moved]
    if not report.passed:
        detail = f"引継ぎ文書が通らない: 違反 {len(report.violations)} 件・無いパス {len(report.missing_paths)} 件"
        return result.stopped(TOOL, "check_failed", detail, items=items, metrics=metrics)
    return result.result(TOOL, result.OK, "引継ぎ文書は通った", items, metrics)


def _usage_stop(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    payload = _stdin_json()
    warnings: list[dict[str, Any]] = []
    row = usage.record_subagent(payload if isinstance(payload, dict) else {}, warnings=warnings)
    # hook を落とさない（書けなかった理由は標準エラーへ出した）
    summary = "使用量の使用量ログへ書いた" if row else "使用量の使用量ログへ書かなかった"
    return result.result(TOOL, result.OK, summary, ([row] if row else []) + warnings)


def _usage_report(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        path = usage.usage_log_path()
    except LookupError as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    hub = _hub(root)
    got = usage.report(path, args.since, args.until, lambda q: usage.closed_count(hub, q))
    return result.result(TOOL, result.OK, f"使用量: {got['since']}..{got['until']}", [got])


def _base_mvv(root: Path, base: str, allow_mismatch: bool = False) -> mvv.Snapshot:
    """ベースブランチ `base` を取得し、その MVV を読む（`mvv.current`）。取得できなければ `GitError`。"""
    g = Git(root)
    remote = g.remote()
    # 取得先の参照まで指定して取得する。別のブランチだけを clone した作業場所でも、直前にリモートで承認された MVV を読む
    g.fetch_branch_or_raise(remote, base)
    return mvv.current(root, f"refs/remotes/{remote}/{base}", allow_mismatch=allow_mismatch)


def _mvv_current(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        snap = _base_mvv(root, args.base, args.allow_mismatch)
    except GitError as exc:
        return result.stopped(TOOL, "precondition", f"MVV を読むベースブランチを取得できない: {exc}")
    except (mvv.MvvError, OSError) as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    out: dict[str, Any] = {"state": snap.state}
    if snap.state == State.APPROVED:
        out |= {"version": snap.version, "sha256": snap.sha256, "path": str(snap.path)}
        out |= {"principles_path": str(snap.principles_path), "items": list(snap.items)}
    warnings = [mvv.mismatch_detail(snap.blobs)] if snap.state == State.MISMATCH else []
    return result.result(TOOL, result.OK, f"{args.base} の MVV: {snap.state}", outputs={"mvv": out}, warnings=warnings)


def _mvv_signals(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    warnings: list[dict[str, Any]] = []
    try:
        s = mvv.signals(root, args.base, warnings=warnings)
    except (mvv.MvvError, OSError) as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    item = {k: v for k, v in dataclasses.asdict(s).items() if k != "revision_due"}
    summary = "MVV の改訂を提案する兆候がある" if s.revision_due else "MVV の改訂の兆候は閾値に届かない"
    return result.result(TOOL, result.OK, summary, [item, *warnings], {"revision_due": s.revision_due})


def _mvv_answer(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        answer = _stdin_json()
        if not isinstance(answer, dict):
            return result.stopped(TOOL, "invalid", "承認ゲートの回答（標準入力の JSON object）が無い")
        rows = mvv.record_answer(root, answer, args.version)
    except (mvv.MvvError, OSError) as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    kinds = "・".join(r["kind"] for r in rows)
    return result.result(TOOL, result.OK, f"覆しの記録: {kinds}" if rows else "覆しではないので書かなかった", rows)


class _InputError(Exception):
    """判定の入力を決められない。`kind` は停止理由の語（`invalid`・`input_missing`・`refused`）。

    `stopped` があれば、その止まった結果をそのまま返す（保存先・DB の例外を `ndf progress` と同じ形に変えたもの）。
    """

    def __init__(self, kind: str, summary: str, stopped: dict[str, Any] | None = None) -> None:
        super().__init__(summary)
        self.kind, self.summary, self.stopped = kind, summary, stopped


def _env_inputs(stages: Sequence[str], inputs: Any) -> dict[str, Any]:
    """`NDF_STAGE_INPUT` の値を、プランが組むのと同じ規則（工程の入力の規約 `stage-in` と工程の入力のキー）で確かめて返す。

    工程の入力の規則はモードに依らないので、`stages` の工程（判定のステップを持ちうる工程や、画面モックを確かめる工程）の文書から
    `mode` を読まずに定義を作る。どれかの工程の
    規則に合えば受ける。どれにも合わないとき、規約の誤りが無くキーだけが足りない工程があれば `input_missing`、無ければ
    最初の工程の規約の誤りを `invalid` にする（`{"context": {...}}` の形もここで落ちる）。
    """
    checked = [definition.stage_input_errors(definition.stage_io(name), inputs) for name in stages]
    if any(not got.schema and not got.missing for got in checked):
        return dict(inputs)
    got = next((got for got in checked if not got.schema), checked[0])
    if got.schema:
        raise _InputError("invalid", f"工程の入力（環境変数 {INPUT_ENV}）の形が合わない: " + "; ".join(got.schema))
    raise _InputError("input_missing", f"工程の入力（環境変数 {INPUT_ENV}）にキーが足りない: " + "; ".join(got.missing))


def _parsed_env_input(raw: str) -> Any:
    """`NDF_STAGE_INPUT` の値を JSON として読む。読めなければ `invalid` で止める。"""
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise _InputError("invalid", f"工程の入力（環境変数 {INPUT_ENV}）を JSON として読めない") from exc


def _mvv_inputs(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    """判定の入力。`NDF_STAGE_INPUT`（プランの経路）か `--machine`（ステートマシンの ID）のどちらか一方から決める。"""
    raw = os.environ.get(INPUT_ENV)
    if raw is not None and args.machine is not None:
        raise _InputError("invalid", f"判定の入力の出所が 2 つある（環境変数 {INPUT_ENV} と --machine）。どちらか一方にする")
    if args.machine is not None:
        try:
            return stage_inputs.stage_inputs_of(root, args.machine, mvv_gate.GATE_STEPS[args.gate])
        except model.Refused as exc:
            raise _InputError("refused", str(exc)) from exc
        except invoke.StageInputError as exc:
            raise _InputError(exc.kind, str(exc)) from exc
        except sa.exc.SQLAlchemyError as exc:
            # 本文は SQL・バインド値・接続先を含みうるので、ndf progress と同じく種類の名前だけを出す
            raise _InputError("", "", command.stopped_db(TOOL, exc)) from exc
        except durable.StoreStopped as exc:
            raise _InputError("", "", exc.stopped(TOOL)) from exc
    if raw is None:
        raise _InputError("invalid", f"工程の入力（環境変数 {INPUT_ENV} の JSON object か --machine <ステートマシンの ID>）が無い")
    return _env_inputs(mvv_gate.GATE_STAGES[args.gate], _parsed_env_input(raw))


# --expect-pr の番号が判定する PR と違うときの要約。どちらの PR の番号も載せない（結果は承認資料へ写されうる）
OTHER_PR = "判定する PR が承認する PR と違うので判定しない"


def _mvv_gate(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        inputs = _mvv_inputs(args, root)
    except _InputError as exc:
        return exc.stopped if exc.stopped is not None else result.stopped(TOOL, exc.kind, exc.summary)
    if args.expect_pr is not None and args.gate == mvv_gate.RELEASE:
        # 判定に使う入力そのものと比べる（gate の中は変えない）。比べるだけなので GitHub へつながない
        try:
            judged: int | None = mvv_gate.release_pr(inputs)
        except mvv_gate.GateError:
            judged = None  # 判定する PR を決められなければ、今どおり gate が停止理由を返す
        if judged is not None and judged != args.expect_pr:
            return result.stopped(TOOL, "not_applicable", OTHER_PR)
    if args.ask_human:
        inputs = {**inputs, mvv_gate.ASK_HUMAN: True}
    warnings: list[dict[str, Any]] = []
    if args.no_skip:
        inputs = {**inputs, mvv_gate.NO_SKIP: True}
    if args.expect_pr is not None:
        # 設計の判定する PR は作業場所のブランチで決まるので、gate の中で PR の中身を読む前に比べる
        inputs = {**inputs, mvv_gate.EXPECT_PR: args.expect_pr}
    try:
        out = mvv_gate.gate(root, args.gate, inputs, _hub, warnings=warnings)
    except mvv_gate.OtherPull:
        return result.stopped(TOOL, "not_applicable", OTHER_PR)
    except mvv_gate.StaleReview as exc:
        return result.stopped(TOOL, plan_runner.APPROVAL_STALE, str(exc))
    summary = "MVV 判定で承認ゲートを省く" if out["skip"] else "承認ゲートを人へ問う: " + " / ".join(out["why"])
    return result.result(TOOL, result.OK, summary, warnings, outputs={model.MVV_KEY: out})


# 根拠の行の誤りの自由記述を伏せられなかったときの注意の頭（後ろに failure_text の定型文と診断の記録の識別子）
CITE_WITHHELD = "根拠の行の誤りの自由記述を伏せた（参照先の公開範囲を照会できない）: "


def _cite_shown(root: Path, errors: list[dict[str, Any]], where: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """根拠の行の誤りの自由記述（`path`・`cited`・`unknown` の要素）を 1 回の伏せる処理に通した誤りと、注意。

    伏せ方は判定するリポジトリの公開範囲を照会せず、公開の書き先と同じにする（結果の受け手はその閲覧者と限らない。#3959）。
    照会に失敗したら各欄を `WITHHELD` にし、注意の原因は `failure_text` の定型文と診断の記録の識別子にする。
    """
    seen = publish.Once(lambda texts: publish.Publisher(_hub(root)).guarded(*texts, assume_public=True)[0])
    shown = iter(seen([t for e in errors for t in (e["path"], e["cited"], *e["unknown"])]))
    items = [{**e, "path": next(shown), "cited": next(shown), "unknown": [next(shown) for _ in e["unknown"]]} for e in errors]
    if seen.failure is None:
        return items, []
    cause = seen.error if seen.error is not None else seen.failure
    return items, [CITE_WITHHELD + mvv_gate.failure_text("cite_lookup_failed", cause, where)]


def _mvv_cite(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    where = {"gate": args.gate}
    # 相対パスは対象のリポジトリ（--cwd）の根から解く（引継ぎ文書と同じ）
    files = [root / f.expanduser() for f in args.files]
    try:
        snap = _base_mvv(root, args.base)
        got = mvv.cite(snap, files, require_basis=args.gate == mvv_gate.DESIGN)
    except (GitError, mvv.MvvError, OSError, UnicodeDecodeError) as exc:
        # 例外の文は認証情報の付いた URL・社内のホスト名・手元のパスを含みうるので、定型文と診断の記録の識別子だけを出す
        return result.stopped(TOOL, "precondition", mvv_gate.failure_text("cite_precondition", exc, where))
    if snap.state != State.APPROVED:
        return result.result(TOOL, result.OK, "承認済みの MVV が無いので確かめていない")
    metrics = got.metrics(snap)
    if not got.errors:
        return result.result(
            TOOL, result.OK, f"根拠の行の誤り 0 件（MVV バージョン {snap.version}・{len(files)} ファイル）", metrics=metrics
        )
    items, warnings = _cite_shown(root, got.errors, where)
    first = items[0]
    summary = f"根拠の行の誤り {len(items)} 件（最初: {first['path']}:{first['line']} {first['cited']}）"
    return result.stopped(TOOL, "refused", summary, items=items, metrics=metrics, warnings=warnings)


def _cleanup_stage(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    overwritten: cleanup_stage.Overwritten = []
    warnings: list[str] = []
    items = cleanup_stage.record_cleanup_stage(_hub(root), args.prs, root, overwritten, warnings)
    extra = issue_body.overwrite_extra(overwritten, warnings)
    failed = [i for i in items if i["result"] == cleanup_stage.FAILED]
    recorded = sum(1 for i in items if i["result"] == cleanup_stage.RECORDED)
    if failed:
        detail = f"クリーンアップの工程の記録が {len(failed)} 件失敗した（クリーンアップの本体は戻さない）"
        gaps = [{"kind": "stage_record", "name": cleanup_stage.item_name(i), "reason": i["reason"]} for i in failed]
        return result.stopped(TOOL, "incomplete", detail, items=items, gaps=gaps, **extra)
    return result.result(TOOL, result.OK, f"クリーンアップの工程を {recorded} 件の Issue に記録した", items, **extra)


def _verification_record(path: Path) -> tuple[Any, str | None]:
    """リリース後テストの記録を読んで形を確かめ、(記録, 止める理由) を返す。"""
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"リリース後テストの記録を読めない: {exc}"
    errs = contracts.schema_errors(record, contracts.schema_path(VERIFICATION))
    if errs:
        return None, "リリース後テストの記録の形が違う: " + "; ".join(errs)
    return record, None


# デプロイの工程（定義の stage の名前）と、工程を飛ばした行の状態（`progress.json` の `skipped` と `disable` の状態）
DEPLOY_STAGE = "デプロイ"
SKIPPED_STATE = command.TOGGLE_KINDS["disable"]


def _skipped_deploy(root: Path, machine_id: str, issue: int, record: Mapping[str, Any]) -> str | None:
    """`machine_id` の実行がデプロイの工程を飛ばし、課題がその入力にあり、記録の `state_machine` が同じ ID かを確かめる（#4735 の決定 2）。

    確かめられなければ止める理由を返す。確認対象のハッシュ値を照らさない判定（`--verification`）を、リリースのある課題と前の実行の記録に使わないため。"""
    try:
        store_root = command.store_root_of(root)
        with store.open_existing(store.default_url(store_root), store_root) as st, store.transaction(st) as conn:
            meta = store.read_machine(conn, machine_id)
            if meta is None or meta["repo"] != command.repo_id(root):
                return f"ステートマシン {machine_id} はこのリポジトリに無い"
            current = command.read_current(conn, machine_id)
    except (model.Refused, store.StoreNotReady) as exc:
        return f"ステートマシン {machine_id} を読めない: {exc}"
    row = model.fold(current.events, current.rev).get(DEPLOY_STAGE)
    if row is None or row.state != SKIPPED_STATE:
        return f"ステートマシン {machine_id} はデプロイの工程を飛ばした実行でない。リリースのある実行は --records を渡す"
    if issue not in command.machine_context(current)["issues"]:
        return f"#{issue} はステートマシン {machine_id} の入力の課題に無い"
    if record.get("state_machine") != machine_id:
        return f"リリース後テストの記録の state_machine が {machine_id} でない（前の実行の記録で閉じない）"
    return None


def _records_view(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """`release-steps records --version` の結果 JSON（標準出力を保存したファイルの最後の行）を確かめ、(outputs, 止める理由) を返す。

    通すのは、結果のコントラクトに合う `release-steps` の `ok` の結果か、対応の記録が無い値で止まった `records close-release` の
    `not_applicable` の結果で、`outputs` が `$defs.records_outputs` に合うものだけ（#4735）。"""
    try:
        got = result.last_line(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return None, f"records の出力を読めない: {exc}"
    if got is None or not (_records_ok(got) or _close_release_skipped(got)):
        return None, "records の出力が release-steps records の成功の結果 JSON でも、records close-release の not_applicable の結果でもない"
    outputs = result.outputs_of(got)
    errs = contracts.schema_errors(outputs, RECORDS_OUTPUTS)
    if errs:
        return None, "records の出力の outputs の形が違う（release-steps records に --version を渡して打つ）: " + "; ".join(errs)
    return outputs, None


def _records_ok(got: Mapping[str, Any]) -> bool:
    return got.get("tool") == "release-steps" and got.get("status") == result.OK


def _close_release_skipped(got: Mapping[str, Any]) -> bool:
    """対応の記録が無い値で何も書かずに止まった `records close-release` の結果か（`outputs` に読み出し結果を載せる）。"""
    cause = got.get("cause")
    return (
        got.get("tool") == TOOL
        and got.get("status") == result.STOPPED
        and isinstance(cause, dict)
        and cause.get("kind") == "not_applicable"
    )


def _without_versions(root: Path) -> bool:
    """バージョン番号を持たないリポジトリ（`branch_strategy.release.version_store.kind` が none）か。設定が無いか読めなければ偽。"""
    return branch_strategy.without_version_number(lambda: branch_strategy.load(root))


def _pair_error(args: argparse.Namespace, root: Path) -> str | None:
    """引数の組の誤り（両方の記録・バージョンの無いリポジトリでの --verification）。"""
    if args.records is not None and args.verification is not None:
        return "--records と --verification は一緒に渡さない"
    if (args.verification is None) != (args.skipped_deploy is None):
        return "--verification と --skipped-deploy <ステートマシンの ID> は一緒に渡す（デプロイを飛ばした実行だけが --verification を使う）"
    if args.verification is not None and _without_versions(root):
        return (
            "バージョンの保存先が none のリポジトリでは --verification を受けない。"
            "release-steps records --version <値> --bodies の出力を保存し、--records に渡す"
        )
    return None


def _judged(args: argparse.Namespace, root: Path, condition: close_decide.Condition) -> tuple[close_decide.Verdict | None, str | None]:
    """渡した記録で判定する（`--records` なら `records_verdict`、ほかは `verdict`）。読めなければ (None, 止める理由)。"""
    enforced = condition.enforced
    if args.records is not None:
        view, err = _records_view(args.records)
        if view is None:
            return None, err
        return close_decide.records_verdict(args.issue, view, enforced, condition.excluded), None
    rows = None
    if args.verification is not None:
        record, err = _verification_record(args.verification)
        if err is None:
            err = _skipped_deploy(root, args.skipped_deploy, args.issue, record)
        if err is not None:
            return None, err
        rows = record["issues"]
    return close_decide.verdict(args.issue, rows, enforced), None


def _close_check(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        rules = flow.close_rules(flow.read_flow(root))
    except contracts.ContractError as exc:
        return result.stopped(TOOL, "precondition", f"流れの設定を読めない: {exc}")
    conditions = close_decide.conditions_of(rules, args.require)
    err = _pair_error(args, root)
    if err is not None:
        return result.stopped(TOOL, "precondition", err)
    got, err = _judged(args, root, conditions[flow.require_flag_condition()])
    if got is None:
        return result.stopped(TOOL, "precondition", err or "記録を読めない")
    item = {"issue": args.issue, "closable": got.decided == close_decide.CLOSE, "reason": got.reason}
    outputs: dict[str, Any] = {"conditions": {name: c._asdict() for name, c in conditions.items()}, "verified": got.verified}
    if args.records is not None:
        outputs["release"] = got.release
    note = close_decide.excluded_note(conditions)
    if got.decided == close_decide.KEEP:
        return result.stopped(TOOL, "refused", f"#{args.issue} を閉じない: {got.reason}{note}", items=[item], outputs=outputs)
    if got.decided == close_decide.ASK:
        # 閉じる操作は gh issue close で、ndf のコマンドを持たない
        routes = {"approved": None, "rejected": None}
        summary = f"#{args.issue} を閉じるかは人が決める: {got.reason}{note}"
        return result.result(TOOL, result.GATE, summary, [item], routes=routes, outputs=outputs)
    return result.result(TOOL, result.OK, f"#{args.issue} を閉じてよい: {got.reason}{note}", [item], outputs=outputs)


def _gws_check(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        status = gws.auth_status()
    except gws.GwsError as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    if not gws.authenticated(status):
        return result.stopped(TOOL, "precondition", "gws は未認証（クライアントの設定だけがあり、トークンが無い）")
    return result.result(TOOL, result.OK, "gws は認証済み")


def _reading(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        # 相対パスは対象のリポジトリ（--cwd）の根から解く（引継ぎ文書と同じ）
        entry = json.loads((root / args.file.expanduser()).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return result.stopped(TOOL, "precondition", f"入力の JSON を読めない: {exc}")
    try:
        return _READING[args.action](entry, root)
    except reading.ReadingInvalid as exc:
        return result.stopped(TOOL, "invalid", f"入力の形が違う: {exc}", items=[{"error": str(exc)}])
    except OSError as exc:
        return result.stopped(TOOL, "precondition", f"読み手役が確認した記録を読み書きできない: {exc}")
    except (github_mod.GitHubError, reading.HeadUnknown) as exc:
        return result.stopped(TOOL, "unknown", f"承認する PR の今の head を GitHub から読めない: {exc}")


def _reading_prompt(entry: Any, root: Path) -> dict[str, Any]:
    return result.result(TOOL, result.OK, "読み手役への指示を作った", metrics={"prompt": reading.prompt(entry)})


def _reading_add(entry: Any, root: Path) -> dict[str, Any]:
    return result.result(TOOL, result.OK, "読み手役が確認した記録を 1 行足した", [reading.add(entry, root)])


def _reading_check(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    """承認の質問を作り直して `--questions-out` へ書き、記録と突き合わせる（#4446 の「承認を問う側の手順」の 1）。"""
    material = (root / args.material.expanduser()) if args.material is not None else None
    try:
        expected = {k: getattr(args, k) for k in reading.TARGET_KEYS}
        missing, questions, target, changed = reading.check(args.gate, args.pr, material, root, _repo_hub, expected)
        (root / args.questions_out.expanduser()).write_text(
            json.dumps({"questions": questions}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except reading.ReadingInvalid as exc:
        return result.stopped(TOOL, "precondition", f"承認の質問を作れない: {exc}")
    except OSError as exc:
        return result.stopped(TOOL, "precondition", f"記録か承認資料か質問のファイルを読み書きできない: {exc}")
    except (github_mod.GitHubError, reading.HeadUnknown) as exc:
        return result.stopped(TOOL, "unknown", f"承認する PR を GitHub から読めない: {exc}")
    shown = {"target": target}
    if changed:  # 承認資料が古い。記録の有無より先に知らせる（資料と回答のコマンドを取り直してから打ち直す）
        detail = "承認資料で見た対象と今の PR が違う: " + "・".join(changed)
        return result.stopped(TOOL, "precondition", detail, items=[{"changed": key} for key in changed], metrics=shown)
    if missing:
        detail = "読み手役が確認した記録が足りない: " + "・".join(missing)
        return result.stopped(TOOL, "precondition", detail, items=[{"missing": word} for word in missing], metrics=shown)
    return result.result(
        TOOL,
        result.OK,
        "読み手役が確認した記録は、質問・承認する PR・承認資料に合う",
        outputs={"questions": str(args.questions_out)},
        metrics=shown,
    )


_READING: dict[str, Callable[[Any, Path], dict[str, Any]]] = {"prompt": _reading_prompt, "add": _reading_add}


def _preflight(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    return preflight.check(root)


def _add_spec(sub: Any) -> None:
    s = sub.add_parser("spec").add_subparsers(dest="action", required=True).add_parser("finalize")
    s.add_argument("--spec", action="append", default=[], required=True, help="溶かした先の確定仕様（複数可）")
    s.add_argument("--remove", action="append", default=[], help="消す設計（複数可）")
    s.add_argument("--source-of", action="append", default=[], help="<語>=<ファイル> で語の SSOT を明示する")
    s.add_argument("-m", "--message", default=None, help="コミットの件名。無ければコミットせずパスだけを出す")
    sub.choices["spec"].set_defaults(handler=_spec)


def _add_handoff(sub: Any) -> None:
    h = sub.add_parser("handoff").add_subparsers(dest="action", required=True).add_parser("check")
    h.add_argument("path", type=Path)
    h.add_argument("--trim", action="store_true", help="テンプレートに無いセクションを退避先へ移してから確かめる")
    h.add_argument("--history", type=Path, default=None, help="退避先（--trim のとき要る）")
    sub.choices["handoff"].set_defaults(handler=_handoff)


def _add_usage(sub: Any) -> None:
    u = sub.add_parser("usage").add_subparsers(dest="action", required=True)
    u.add_parser("stop").set_defaults(handler=_usage_stop)
    r = u.add_parser("report")
    r.add_argument("--since", type=date.fromisoformat, required=True)
    r.add_argument("--until", type=date.fromisoformat, required=True)
    r.set_defaults(handler=_usage_report)


def _add_mvv(sub: Any) -> None:
    m = sub.add_parser("mvv").add_subparsers(dest="action", required=True)
    current = m.add_parser("current")
    current.add_argument("--base", required=True, help="ベースブランチ")
    current.add_argument("--allow-mismatch", action="store_true", help="本文が承認の記録と合わなくても止まらず、警告を付けて状態だけを返す")
    current.set_defaults(handler=_mvv_current)
    signals = m.add_parser("signals")
    signals.add_argument("--base", required=True, help="ベースブランチ")
    signals.set_defaults(handler=_mvv_signals)
    answer = m.add_parser("answer")
    answer.add_argument(
        "--version", type=int, default=None, help="回答したときの MVV のバージョン（無ければ worktree の設定の現行のバージョン）"
    )
    answer.set_defaults(handler=_mvv_answer)
    gate = m.add_parser("gate")
    gate.add_argument("--gate", required=True, choices=(mvv_gate.DESIGN, mvv_gate.RELEASE), help="承認ゲートの区分")
    gate.add_argument(
        model.MACHINE_FLAG,
        default=None,
        help="ステートマシンの ID（プランの外で打つとき。環境変数 NDF_STAGE_INPUT の代わりに文脈から入力を組み、両方は渡せない）。"
        "NDF_STAGE_INPUT は工程の入力の規約 stage-in の平らな形で、外れれば invalid、キーが足りなければ input_missing で止まる",
    )
    gate.add_argument(
        "--expect-pr",
        type=int,
        default=None,
        help="承認する PR の番号。判定に使う PR（release は入力の pr。design は入力の worktree のブランチの開いた PR で、"
        "worktree が無ければ対象のリポジトリのルートのブランチの開いた PR）と違えば、PR の中身を読まず判定もコメントもせずに "
        "not_applicable で止まる",
    )
    gate.add_argument(
        model.ASK_HUMAN_FLAG,
        action="store_true",
        help="承認ゲートが人の回答を待つと決まっているときに渡す。判定は打つが省かず、PR にマージの承認の証跡を書かない",
    )
    gate.add_argument("--no-skip", action="store_true", help="承認ゲートを省かない（承認でない回答が残るとき）")
    gate.set_defaults(handler=_mvv_gate)
    cite = m.add_parser("cite")
    cite.add_argument(
        "--gate", required=True, choices=(mvv_gate.DESIGN, mvv_gate.RELEASE),
        help="資料を返す承認ゲートの区分（design なら「目指す姿の根拠」のセクションと、決定ごとの根拠の行の有無も確かめる）",
    )  # fmt: skip
    cite.add_argument("--base", required=True, help="ベースブランチ（取得して承認済みの MVV を読む）")
    cite.add_argument("files", nargs="+", type=Path, metavar="ファイル", help="確かめる承認資料")
    cite.set_defaults(handler=_mvv_cite)


def _write_result(dest: Path, root: Path, inputs: list[str], text: str) -> str | None:
    """`--result` の `dest` へ `text` を書く。書けないときは書かずに理由を返す（書けたら None）。

    親のディレクトリを 1 度だけ開いて記述子に固定し、以後の確かめと書き込みはすべてその記述子からの名前で行う（途中の階層が
    差し替えられても、確かめた場所と書く場所がずれない）。末尾の名前はリンクをたどらずに開き、開いた記述子で確かめる。
    シンボリックリンクと通常ファイルでないものは書かない。検査した文書と同じファイルは書かない（未コミットの本文を消さない）。
    既にあるファイルは、前の検査の結果（`tool` がこの CLI の結果 JSON）だけを置き換える（プランが同じ保存先を打ち直すため）。
    書き込みは、同じディレクトリに所有者だけが読める（0600）一時ファイルを排他的に作り、名前の置き換えで差し替える。既にある
    ファイルを切り詰めないので、確かめた後に名前が差し替えられても、別のファイルの中身は消えない。結果には設計文書の行の
    原文が入るので、置き換えた後のファイルも 0600 になる。
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    dfd = os.open(dest.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        refused = _existing_refusal(dfd, dest, root, inputs)
        if refused is not None:
            return refused
        tmp = f".{dest.name}.{secrets.token_hex(8)}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(text)
            os.replace(tmp, dest.name, src_dir_fd=dfd, dst_dir_fd=dfd)
        except BaseException:
            with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 書けなかった一時ファイルの後始末。元の失敗を上げる
                os.unlink(tmp, dir_fd=dfd)
            raise
        return None
    finally:
        os.close(dfd)


def _existing_refusal(dfd: int, dest: Path, root: Path, inputs: list[str]) -> str | None:
    """固定したディレクトリ `dfd` の `dest.name` が、置き換えてよいもの（無いか、前の検査の結果）か。開いた記述子で確かめる。"""
    try:
        fd = open_regular(dest.name, dir_fd=dfd)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無ければ置き換えてよい
        return None
    except OSError as exc:
        if exc.errno == errno.EINVAL:
            return f"--result の {dest} は通常ファイルでないので書かない"
        # ELOOP（シンボリックリンク）と、開けないもの
        return f"--result の {dest} はシンボリックリンクか開けないファイルなので書かない"
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        same = _same_input(root, inputs, st)
        if same is not None:
            return f"--result に検査する文書 {same} を指定した（検査結果で本文を上書きしない）"
        try:
            prev = json.loads(f.read().decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            prev = None
    if not (isinstance(prev, dict) and prev.get("tool") == TOOL):
        return f"--result の {dest} は前の検査結果でない既存のファイルなので上書きしない"
    return None


def _same_input(root: Path, inputs: list[str], st: os.stat_result) -> str | None:
    """`inputs` のうち、`st` と同じファイル（デバイスと inode が一致）を指す最初のパス。無ければ None。"""
    for p in inputs:
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 調べられない文書は同じファイルとみなさない
            other = os.stat(root / p)
            if (other.st_dev, other.st_ino) == (st.st_dev, st.st_ino):
                return p
    return None


def _design_check(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    """ファイルか `--base` のどちらか一方で対象を集めて検査し、`--result` があれば同じ結果をそのファイルへも書く。"""
    if bool(args.files) == (args.base is not None):
        return result.stopped(TOOL, "invalid", "検査するファイルか --base のどちらか一方を渡す")
    try:
        if args.files:
            targets = design_check.from_files(root, args.files)
        else:
            targets = design_check.from_base(root, args.base, args.remote if args.remote is not None else Git(root).remote())
    except design_check.DesignCheckError as exc:
        targets = []
        out = result.stopped(TOOL, "precondition", str(exc))
    else:
        out = design_check.check(targets)
    if args.result is not None:
        inputs = [*args.files, *(t.path for t in targets)]
        refused = _write_result(args.result, root, inputs, json.dumps(out, ensure_ascii=False) + "\n")
        if refused is not None:
            return result.stopped(TOOL, "invalid", refused)
    return out


def _design_mock(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    """`--design-gate` なら `NDF_STAGE_INPUT`（工程「ドキュメントレビュー」の入力）から、`--pr` なら PR の今の head から画面モックを確かめる。"""
    if not args.design_gate:
        if not args.issue:
            return result.stopped(TOOL, "invalid", "--pr には確かめる Issue の番号 --issue を 1 つ以上渡す")
        return screen_mock.by_pr(root, args.pr, args.issue, _hub(root))
    raw = os.environ.get(INPUT_ENV)
    if raw is None:
        return result.stopped(TOOL, "invalid", f"工程の入力（環境変数 {INPUT_ENV} の JSON object）が無い")
    try:
        checked = _env_inputs((screen_mock.STAGE,), _parsed_env_input(raw))
    except _InputError as exc:
        return result.stopped(TOOL, exc.kind, exc.summary)
    return screen_mock.by_review(checked, _repo_hub)


def _add_design(sub: Any) -> None:
    d = sub.add_parser("design").add_subparsers(dest="action", required=True)
    c = d.add_parser("check")
    c.add_argument("files", nargs="*", metavar="ファイル", help="全行を検査するファイル（名前を問わない。--base とどちらか一方）")
    c.add_argument("--base", default=None, help="マージ先のブランチ名。分岐点からの差分の設計成果物の、変えた行を検査する")
    c.add_argument(start_point.REMOTE_OPTION, default=None, help=f"起点のリモート名（既定は {start_point.WORKTREE_REMOTE}）")
    c.add_argument("--result", type=Path, default=None, help="標準出力と同じ結果を書くファイル")
    c.set_defaults(handler=_design_check)
    m = d.add_parser("mock", help="画面モックの画像を設計 PR の本文へ載せ、足りないものがあれば止まる")
    which = m.add_mutually_exclusive_group(required=True)
    which.add_argument("--design-gate", action="store_true", help=f"工程の入力（環境変数 {INPUT_ENV}）のレビューした HEAD を読む")
    which.add_argument("--pr", type=int, default=None, help="PR の番号。PR の今の head を読む（--issue が必要）")
    m.add_argument("--issue", type=int, action="append", default=None, help="--pr で確かめる Issue の番号（何度でも）")
    m.set_defaults(handler=_design_mock)


def _add_reading(sub: Any) -> None:
    r = sub.add_parser("reading").add_subparsers(dest="action", required=True)
    for action in _READING:
        a = r.add_parser(action)
        a.add_argument("--file", type=Path, required=True, help="入力の JSON のファイル")
        a.set_defaults(handler=_reading)
    c = r.add_parser("check")
    c.add_argument("--gate", required=True, choices=(mvv_gate.DESIGN, mvv_gate.RELEASE), help="承認ゲートの種類")
    c.add_argument("--pr", type=int, required=True, help="承認する PR の番号")
    c.add_argument("--material", type=Path, help="会話のセッションのリリースで present に渡す承認資料のファイル")
    c.add_argument("--questions-out", type=Path, required=True, help="作り直した承認の質問（questions）を書くファイル")
    c.add_argument("--head", help="承認資料で見た PR の HEAD（違えば止まる）")
    c.add_argument("--base", help="承認資料で見た PR のマージ先（違えば止まる）")
    c.add_argument("--title-sha256", help="承認資料で見た PR の題の sha256（違えば止まる）")
    c.add_argument("--body-sha256", help="承認資料で見た PR の本文の sha256（違えば止まる）")
    c.set_defaults(handler=_reading_check)


def _add_close_check(sub: Any) -> None:
    k = sub.add_parser("close-check")
    k.add_argument("issue", type=int)
    k.add_argument("--verification", type=Path, default=None, help="リリース後テストの記録（release-verification のスキーマの JSON）")
    k.add_argument(
        "--records",
        type=Path,
        default=None,
        help="release-steps records --version の出力（結果 JSON）を保存したファイル。届け先ごとに判定する",
    )
    k.add_argument(
        "--skipped-deploy",
        default=None,
        help="デプロイを飛ばした実行のステートマシンの ID（--verification と一緒に必須。記録の state_machine と同じ値）",
    )
    k.add_argument("--require", action="store_true", help="記録が無ければ閉じない")
    k.set_defaults(handler=_close_check)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}")
    p.add_argument("--cwd", type=Path, default=None, help="対象のリポジトリの中の位置（既定はカレントディレクトリ）")
    sub = p.add_subparsers(dest="command", required=True)
    g = sub.add_parser("glossary").add_subparsers(dest="action", required=True)
    render = g.add_parser("render")
    render.add_argument("--check", action="store_true", help="書かずに、今と違うファイルを出す")
    render.set_defaults(handler=_glossary_render)
    g.add_parser("meanings").set_defaults(handler=_glossary_meanings)
    d = sub.add_parser("docs").add_subparsers(dest="action", required=True)
    build = d.add_parser("build")
    build.add_argument("--check", action="store_true", help="書かずに、組み立てられるかと断片の無いモジュール・工程を見る")
    build.set_defaults(handler=_docs_build)
    split = d.add_parser("split")
    split.add_argument("documents", nargs="+", metavar="文書", help="分ける文書（docs/<対象>/<文書のパス>.md）")
    split.set_defaults(handler=_docs_split)
    html = d.add_parser("html")
    html.add_argument("src", type=Path, metavar="ディレクトリ", help="文書（.md）を置いたディレクトリ")
    html.add_argument("--out", type=Path, required=True, help="HTML を書くディレクトリ")
    html.add_argument("--include", action="append", default=[], help="変換する文書の gitignore の形のパターン（何度でも。既定は **/*.md）")
    html.add_argument("--title", default="文書", help="サイトの題")
    html.add_argument("--version", default="", help="見出しの帯に出すバージョン（コミットなど）")
    html.add_argument(
        "--source-url",
        default="",
        help="SSOT のパスと入力の外へのリンクの前に付ける URL（例 https://github.com/<所有者>/<名前>/blob/<コミット>）",
    )
    html.add_argument("--mermaid", default="", help="mermaid の図を SVG に描くコマンド（-i・-o・-I を足して打つ。省けば図の元を残す）")
    html.set_defaults(handler=_docs_html)
    _add_spec(sub)
    _add_handoff(sub)
    _add_usage(sub)
    _add_mvv(sub)
    _add_design(sub)
    c = sub.add_parser("cleanup-stage")
    c.add_argument("prs", nargs="+", type=int, metavar="PR番号")
    c.set_defaults(handler=_cleanup_stage)
    _add_close_check(sub)
    close_release.add_close_release(sub)
    requirements_cmd.add_parsers(sub)
    issues_cmd.add_parsers(sub)
    _add_reading(sub)
    sub.add_parser("preflight").set_defaults(handler=_preflight)
    sub.add_parser("gws-check").set_defaults(handler=_gws_check)
    return p


def _run(args: argparse.Namespace) -> dict[str, Any]:
    try:
        root = _root(args)
        handler: Callable[[argparse.Namespace, Path], dict[str, Any]] = args.handler
        return handler(args, root)
    except GitError as exc:
        return result.stopped(TOOL, "precondition", f"リポジトリを読めない: {exc}")
    except glossary.GlossaryError as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    except dpd.PartsError as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    except doc_site.SiteError as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    except github_mod.GitHubError as exc:
        return result.stopped(TOOL, "transient", f"GitHub を読めない: {exc}")


def main(argv: list[str]) -> int:
    return result.emit(acceptance_port.with_overwrites(_run(_parser().parse_args(argv))))
