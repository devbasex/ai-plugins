"""サブコマンド `ndf lanes`: 計画のステートマシンとレーンのステートマシンを読み書きする（#3097）。

ndf lanes init <計画のファイル> [<スプリント実行計画のファイル>...]
                                                 計画の検査を通し、計画のステートマシンと各レーンのステートマシンを未着手で作る。
                                                 先頭は並列開発計画（レーンが指すスプリント実行計画を続けて渡す）か、
                                                 単独のスプリント実行計画（レーン 1 つの計画にする。続けて渡さない）
                                                 スプリント実行計画を使う場合は、`init` で計画を登録し、結果の `metrics.plan` に返る計画名を `ndf lanes status <計画名>` に渡して状態を確認します。`start` による起動は後続の変更で対応します
ndf lanes start <plan.json>                      並列開発計画から init と同じに作り（作ってあれば読み）、計画を始めて耐久ワークフローを切り離して起動する。
                                                 スプリント実行計画を使う場合は、`init` で計画を登録し、結果の `metrics.plan` に返る計画名を `ndf lanes status <計画名>` に渡して状態を確認します。`start` による起動は後続の変更で対応します
ndf lanes run <計画>                             計画を進める耐久ワークフローを前で流す（start が切り離して打つ）
ndf lanes wait <計画> [--after <番号>]           計画の知らせ（リクエスト・終わり・止まり）を、渡した番号より後からすべて待って返す
ndf lanes status <計画>                          計画とレーンのステートマシンから計画の状態を出す
ndf lanes lane add <計画> <lane.json> [--request <リクエスト>]
ndf lanes set <計画> <レーン> [--touches <場所>...] [--after <先>...] --reason <理由> [--request <リクエスト>]
ndf lanes move <計画> <元のレーン> <行> <先のレーン> --reason <理由>
ndf lanes stop <計画> [--now] --reason <理由>       区切りで止める（--now はすぐ中止する）。再開は start を打ち直す
ndf lanes request close <計画> <リクエスト> --reason <理由>
ndf lanes question <計画> --wrapper <ラッパーの名前> --question <question.json>
                                                 レーンの質問（AskUserQuestion）をリクエストとして載せる（中継のラッパーが打つ）
ndf lanes release <計画> <リクエスト>... --result released|rejected --reason <理由> [--version <バージョン>] [--release <PR>]
                                                 まとめたリリースの回答を記録し、まとめたリクエストを閉じる。released なら、打った
                                                 作業ディレクトリ（リリースしたリポジトリ）の設定から届け先と保存先の種類も記録する
ndf lanes answered <スプリントのステートマシンの ID> --answer <回答>
ndf lanes row add|move|cancel|carry|start|end|resumed ...   （レーンの conductor が打つ。レーンのステートマシン）

書き手はステップごとに 1 つに寄る。計画のステートマシンのサブコマンドの書き手はオーガナイザー（作成・レーンをまたぐ変更・中止・リクエストを閉じる・
回答の記録）で、完了は耐久ワークフロー（`run`）が書く。`row` のサブコマンドはレーンのステートマシン（`ndf.progress.lane`）を書き、
書き手はレーンの conductor になる。`question` はレーンの中継のラッパーが打ち、計画のステートマシンへ質問のリクエストを書く（#3035）。結果は結果 JSON の 1 行で返す。
"""

from __future__ import annotations

import argparse
import functools
import json
import logging
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from ndf import contracts, identity
from ndf.adapters.git import GitError
from ndf.contracts import causes, limits, result
from ndf.core import durable
from ndf.progress import command, lane, model, store
from ndf.progress.plan import (
    LANE_SCHEMA,
    PLAN_SCHEMA,
    RELEASE_RESULTS,
    RELEASED,
    SPRINT_PLAN,
    TOOL,
    PlanInputError,
    ReleaseAnswer,
    add_lane,
    ask_request,
    change_lane,
    close_request,
    create_plan,
    link_errors,
    move_row,
    pause_plan,
    plan_doc_of,
    plan_id,
    read_doc,
    read_inputs,
    record_release,
    released_where,
    source_of,
    start_plan,
    status_of,
    stop_plan,
)
from ndf.progress.command import FactUnknown
from ndf.progress.plan import run, wait

log = logging.getLogger(__name__)

Command = Callable[[argparse.Namespace, sa.Connection, str], dict[str, Any]]


def _ok(summary: str, **metrics: Any) -> dict[str, Any]:
    return result.result(TOOL, result.OK, summary, metrics=metrics)


def _pid(conn: sa.Connection, repo: str, name: str) -> str:
    pid = plan_id(repo, name)
    lane.read_plan(conn, pid)
    return pid


def _cmd_create(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    start = a.action == "start"
    if start:
        doc, sprint_plans, source = read_doc(Path(a.plan_file), PLAN_SCHEMA, "計画の設定"), {}, None
        _refuse_pointing_start(doc)
    else:
        inputs = read_inputs([Path(p) for p in (a.plan_file, *a.sprint_plan_files)])
        (doc, sprint_plans), source = plan_doc_of(inputs), source_of(inputs)
    existing = store.read_machine(conn, plan_id(repo, doc["name"]))
    if existing is None:
        pid = create_plan(conn, repo, doc, start, sprint_plans, source)
    elif start:
        pid = existing["id"]
        view, _ = lane.read_plan(conn, pid)
        _refuse_unmatched_start(view, pid)
        start_plan(conn, pid, view)
    else:
        raise model.Refused(f"計画 {doc['name']} のステートマシンは既にある", current_id=existing["id"])
    view, _ = lane.read_plan(conn, pid)
    summary = f"計画 {view.name} のステートマシンを作った（{model.label(view.state)}・レーン {len(view.lanes)}）"
    return _ok(summary, plan_id=pid, plan=view.name, state=view.state)


def _refuse_pointing_start(doc: dict[str, Any]) -> None:
    """`start` に渡した計画にスプリント実行計画を参照するレーンがあれば、保存済みの計画を探す前に断る（#4550）。

    `start` はスプリント実行計画のファイルを受け取らない。保存済みの計画を先に探すと、旧形式で `init` 済みの同名の計画が
    あったときに、渡したファイルの参照先が無いまま同名の別の計画が起動する。新しく作る場合の `create_plan` の検査（I34）と
    同じ文言で断る。
    """
    errs = link_errors(doc["lanes"], {})
    if errs:
        raise model.Refused("; ".join(errs))


def _refuse_unmatched_start(view: lane.PlanView, pid: str) -> None:
    """スプリント実行計画を使って `init` で作った計画を、`start` の再開で断る（#4550）。

    `start` は渡したファイルと保存済みの計画の中身を比べないまま、同じ名前の計画を起動する。スプリント実行計画から作った作業の
    行は、渡したファイルに無い作業が動き出しうる。中身の要約を比べる再開（実装計画の Task 5）を入れるまで、先頭がスプリント実行
    計画の計画と、並列開発計画がスプリント実行計画を参照する計画だけを断る。`init` は既存形式（`input`・`rows` だけ）の計画にも
    `source` を保存するので、`source` の有無では区別しない。
    """
    source = view.source
    if source is not None and (source.get("kind") == SPRINT_PLAN or source.get("sprint_plans")):
        raise model.Refused(
            f"計画 {view.name} はスプリント実行計画を使って作ったので、start で再開できない（中身を比べる再開は後の変更で入る）",
            current_id=pid,
        )


def _cmd_status(a: argparse.Namespace, where: run.Where) -> dict[str, Any]:
    """計画の状態。生死の材料（`ndf progress wait` など同じ DB を開くサブコマンド）は、ステートマシンを読んでトランザクションを
    閉じてから読む（耐久ワークフローの `observe` と同じ順）。"""
    with store.open_store(where.url, where.root) as st:
        with store.transaction(st) as conn:
            pid = _pid(conn, where.repo, a.plan)
            view, rows = lane.read_view(conn, pid)
        warnings = list(st.warnings)
    out = status_of(pid, view, rows, datetime.now(UTC), run.probes(where.repo, a.plan))
    if warnings:
        out.setdefault("warnings", []).extend(warnings)
    return out


def _cmd_lane_add(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    decl = read_doc(Path(a.lane_file), LANE_SCHEMA, "レーンの設定")
    tid = add_lane(conn, _pid(conn, repo, a.plan), decl, a.request)
    return _ok(f"計画 {a.plan} にレーン {decl['name']} を足した", lane_machine_id=tid)


def _cmd_set(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    changes = {k: v for k, v in (("touches", a.touches), ("after", a.after)) if v is not None}
    change_lane(conn, _pid(conn, repo, a.plan), a.lane, changes, a.reason, a.request)
    return _ok(f"計画 {a.plan} のレーン {a.lane} を変えた", changes=changes)


def _cmd_move(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    key = move_row(conn, _pid(conn, repo, a.plan), (a.from_lane, a.row), a.to_lane, a.reason)
    return _ok(f"行 {a.from_lane}/{a.row} をレーン {a.to_lane} の行 {key} へ移した", row=key)


def _cmd_stop(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    if not a.now:
        return _pause(a, conn, repo)
    running = stop_plan(conn, _pid(conn, repo, a.plan), a.reason)
    items = [{"sprint_id": s, "next": result.command("progress", "cancel", s, "--reason", a.reason)} for s in running]
    out = _ok(f"計画 {a.plan} を中止した（実行中のスプリント {len(running)}）", running=running)
    out["items"] = items
    return out


def _pause(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    """区切りで止める。実行中の行は終わりまで流れ、再開は同じ名前で `start` を打ち直す。"""
    running = pause_plan(conn, _pid(conn, repo, a.plan), a.reason)
    out = _ok(f"計画 {a.plan} を区切りで止めた（終わりまで流す実行中のスプリント {len(running)}）", running=running)
    out["items"] = [{"sprint_id": s} for s in running]
    out["next"] = result.command(TOOL, "start", ask=("plan-file",))
    return out


def _cmd_request_close(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    close_request(conn, _pid(conn, repo, a.plan), a.request, a.reason)
    return _ok(f"計画 {a.plan} のリクエスト {a.request} を閉じた", request=a.request)


def _cmd_question(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    question = _read_question(Path(a.question))
    key, opened = ask_request(conn, _pid(conn, repo, a.plan), a.wrapper, question)
    said = "載せた" if opened else "既に載っている"
    return _ok(f"計画 {a.plan} のリクエスト {key} にレーンの質問を{said}", request=key, opened=opened)


def _read_question(path: Path) -> dict[str, Any]:
    """hook が書いた質問（`question.json`）。読めない・オブジェクトでなければ `PlanInputError`。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PlanInputError(f"質問 {path} を JSON として読めない: {exc}") from exc
    if not isinstance(data, dict):
        raise PlanInputError(f"質問 {path} の形が違う（オブジェクトでない）")
    return data


def _read_delivered(a: argparse.Namespace, cwd: Path) -> None:
    """リリースした回答なら、打った作業ディレクトリ（リリースしたリポジトリ）の設定から届け先と保存先の種類を決めて `a.delivered` に置く
    （#4513）。レーンが回答を受け取る時点の設定で決め直すと、その間に設定が変わったとき、リリースしていない届け先を記録する。
    設定を読めなければ種類を `unknown` にし、届け先は記録しない（回答は断らない）。"""
    if a.result != RELEASED:
        a.delivered = (None, None)
        return
    try:
        found: Any = command.strategy(cwd)
    except (FactUnknown, GitError, OSError) as exc:  # 設定: 読めなければ種類を unknown として記録する
        log.info("ブランチ戦略の設定を読めないので届け先を記録しない", extra={"cwd": str(cwd), "error": str(exc)})
        found = None
    a.delivered = released_where(found)


def _cmd_release(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    store_kind, delivery = a.delivered
    answer = ReleaseAnswer(a.result, a.reason, a.version, a.release, store_kind, delivery)
    record_release(conn, _pid(conn, repo, a.plan), a.requests, answer)
    return _ok(
        f"計画 {a.plan} のまとめたリリースの回答（{a.result}）をリクエスト {len(a.requests)} 件へ記録した",
        requests=a.requests,
        result=a.result,
    )


def _cmd_answered(a: argparse.Namespace, conn: sa.Connection, _repo: str) -> dict[str, Any]:
    seq = lane.record_answer(conn, a.sprint_id, {"answer": a.answer})
    if seq is None:
        raise model.Refused(f"スプリント {a.sprint_id} を持つレーンの行が無い")
    return _ok(f"スプリント {a.sprint_id} の回答をレーンの行へ載せた（次はそのレーンの conductor が next を打つ）", seq=seq)


def _row_change(a: argparse.Namespace) -> lane.RowChange:
    return lane.RowChange("conductor", getattr(a, "reason", None), getattr(a, "index", None))


def _cmd_row(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    """レーンの conductor のサブコマンド（レーンのステートマシンを書く）。ハンドラと計画の解決の要否は解析器が渡す。"""
    if not a.row_by_plan:
        return a.row_handler(a, conn)
    pid = _pid(conn, repo, a.plan)
    return a.row_handler(a, conn, pid)


def _row_add(a: argparse.Namespace, conn: sa.Connection, pid: str) -> dict[str, Any]:
    key = lane.add_row(conn, pid, a.lane, {"kind": "sprint", "issues": a.issues, "args": a.args}, _row_change(a))
    return _ok(f"レーン {a.lane} に行 {key} を足した", row=key)


def _row_move(a: argparse.Namespace, conn: sa.Connection, pid: str) -> dict[str, Any]:
    lane.move_row(conn, pid, a.lane, a.row, _row_change(a))
    return _ok(f"レーン {a.lane} の行 {a.row} を位置 {a.index} へ動かした", row=a.row)


def _row_cancel(a: argparse.Namespace, conn: sa.Connection, pid: str) -> dict[str, Any]:
    lane.cancel_row(conn, pid, a.lane, a.row, _row_change(a))
    return _ok(f"レーン {a.lane} の行 {a.row} を中止にした", row=a.row)


def _row_carry(a: argparse.Namespace, conn: sa.Connection, pid: str) -> dict[str, Any]:
    key = lane.carry_issues(conn, pid, a.lane, a.row, a.issues, a.reason)
    return _ok(f"外した課題をレーン {a.lane} の次の行 {key} へ入れた", row=key)


def _row_start(a: argparse.Namespace, conn: sa.Connection, pid: str) -> dict[str, Any]:
    warnings = lane.start_row(conn, pid, a.lane, a.row, a.sprint)
    out = _ok(f"レーン {a.lane} の行 {a.row} を実行中にした", row=a.row, sprint_id=a.sprint)
    if warnings:
        out["warnings"] = warnings
    return out


def _row_end(a: argparse.Namespace, conn: sa.Connection) -> dict[str, Any]:
    nxt = lane.end_row(conn, a.sprint_id, a.outcome, "conductor")
    return _ok(f"スプリント {a.sprint_id} の行を{model.label(a.outcome)}にした", next_row=nxt)


def _row_resumed(a: argparse.Namespace, conn: sa.Connection) -> dict[str, Any]:
    seq = lane.record_resumed(conn, a.sprint_id, "conductor")
    return _ok(f"スプリント {a.sprint_id} の回答の後の next を記録した", seq=seq)


COMMANDS: dict[str, Command] = {
    "init": _cmd_create,
    "start": _cmd_create,
    "lane": _cmd_lane_add,
    "set": _cmd_set,
    "move": _cmd_move,
    "stop": _cmd_stop,
    "request": _cmd_request_close,
    "question": _cmd_question,
    "release": _cmd_release,
    "answered": _cmd_answered,
    "row": _cmd_row,
}


ArgMaker = Callable[[argparse.ArgumentParser], Any]


def _arg_row(p: argparse.ArgumentParser) -> Any:
    return p.add_argument("row", help="行のキー（r1 など）")


def _arg_issues(p: argparse.ArgumentParser) -> Any:
    return p.add_argument("--issues", type=int, nargs="+", required=True)


def _arg_index(p: argparse.ArgumentParser, required: bool) -> Any:
    return p.add_argument("--index", type=int, required=required, help="並びの位置（0 が先頭）")


def _arg_args(p: argparse.ArgumentParser) -> Any:
    return p.add_argument("--args", nargs="*", default=[])


def _arg_reason(p: argparse.ArgumentParser) -> Any:
    return p.add_argument("--reason", required=True)


def _arg_sprint(p: argparse.ArgumentParser) -> Any:
    return p.add_argument("--sprint", required=True, help="スプリントのステートマシンの ID")


RowByPlan = Callable[[argparse.Namespace, sa.Connection, str], dict[str, Any]]
# plan と lane で行を解決する row のサブコマンドごとの、ハンドラと plan と lane の後に足す引数（足す順）
_ROW_BY_PLAN: dict[str, tuple[RowByPlan, tuple[ArgMaker, ...]]] = {
    "add": (_row_add, (_arg_issues, functools.partial(_arg_index, required=False), _arg_args, _arg_reason)),
    "move": (_row_move, (_arg_row, functools.partial(_arg_index, required=True), _arg_reason)),
    "cancel": (_row_cancel, (_arg_row, _arg_reason)),
    "carry": (_row_carry, (_arg_row, _arg_issues, _arg_reason)),
    "start": (_row_start, (_arg_row, _arg_sprint)),
}


def _row_parser(sub: Any) -> None:
    row = sub.add_parser("row", help="レーンのステートマシンを書く（レーンの conductor）").add_subparsers(dest="row_action", required=True)
    for name, (handler, makers) in _ROW_BY_PLAN.items():
        p = row.add_parser(name)
        p.add_argument("plan")
        p.add_argument("lane")
        for make in makers:
            make(p)
        p.set_defaults(row_handler=handler, row_by_plan=True)
    end = row.add_parser("end")
    end.add_argument("sprint_id")
    end.add_argument("--outcome", choices=lane.DONE_STATES, required=True)
    end.set_defaults(row_handler=_row_end, row_by_plan=False)
    resumed = row.add_parser("resumed")
    resumed.add_argument("sprint_id")
    resumed.set_defaults(row_handler=_row_resumed, row_by_plan=False)


# `ndf lanes init` の先頭の引数の説明（引数のスキーマと commands.md の生成元）
_PLAN_FILE_HELP = (
    "並列開発計画か、単独のスプリント実行計画のファイル。スプリント実行計画を使う場合は、`init` で計画を登録し、"
    "結果の `metrics.plan` に返る計画名を `ndf lanes status <計画名>` に渡して状態を確認します。"
    "`start` による起動は後続の変更で対応します"
)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=f"ndf {TOOL}", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init")
    init.add_argument("plan_file", help=_PLAN_FILE_HELP)
    init.add_argument(
        "sprint_plan_files",
        nargs="*",
        help=(
            "先頭に並列開発計画を渡すときは、レーンが参照するスプリント実行計画のファイルをすべて続けて渡す。"
            "先頭にスプリント実行計画を渡すときは、追加のファイルを渡さない"
        ),
    )
    sub.add_parser("start").add_argument("plan_file")
    sub.add_parser("status").add_argument("plan")
    sub.add_parser("run").add_argument("plan")
    wt = sub.add_parser("wait")
    wt.add_argument("plan")
    wt.add_argument("--after", type=int, default=0, help="計画のステートマシンの事象の番号（前の wait の next が渡す）")
    wt.add_argument("--known-stalls", nargs="*", default=[], help="知らせ済みの止まり（<レーン>/<行>）")
    add = sub.add_parser("lane").add_subparsers(dest="lane_action", required=True).add_parser("add")
    add.add_argument("plan")
    add.add_argument("lane_file")
    add.add_argument("--request")
    st = sub.add_parser("set")
    st.add_argument("plan")
    st.add_argument("lane")
    st.add_argument("--touches", nargs="+")
    st.add_argument("--after", nargs="*")
    st.add_argument("--request")
    st.add_argument("--reason", required=True)
    mv = sub.add_parser("move")
    for arg in ("plan", "from_lane", "row", "to_lane"):
        mv.add_argument(arg)
    mv.add_argument("--reason", required=True)
    stop = sub.add_parser("stop")
    stop.add_argument("plan")
    stop.add_argument("--now", action="store_true", help="区切りを待たずに中止する（未着手の行を中止にし、実行中のスプリントを中止させる）")
    stop.add_argument("--reason", required=True)
    req = sub.add_parser("request").add_subparsers(dest="request_action", required=True).add_parser("close")
    for arg in ("plan", "request"):
        req.add_argument(arg)
    req.add_argument("--reason", required=True)
    qn = sub.add_parser("question")
    qn.add_argument("plan")
    qn.add_argument("--wrapper", required=True, help="質問を出したレーンのラッパーの名前（NDF_RELAY_NAME）")
    qn.add_argument("--question", required=True, help="hook が書いた質問のファイル（question.json）")
    rel = sub.add_parser("release")
    rel.add_argument("plan")
    rel.add_argument("requests", nargs="+")
    rel.add_argument("--result", required=True, choices=RELEASE_RESULTS)
    rel.add_argument("--reason", required=True)
    rel.add_argument("--version")
    rel.add_argument("--release")
    ans = sub.add_parser("answered")
    ans.add_argument("sprint_id")
    ans.add_argument("--answer", required=True)
    _row_parser(sub)
    return ap


def _where(cwd: Path) -> run.Where:
    """計画の保存先を求め、チェックアウトの保存先を用意する。"""
    root, url = command.prepare_checkout_store(cwd)
    with store.open_store(url, root) as st:
        return run.Where(root=root, url=url, repo=command.repo_id(cwd, st.root), cwd=cwd)


def _detach_run(out: dict[str, Any], cwd: Path) -> None:
    """計画を始めた後に、計画を進める耐久ワークフローを切り離して起動し、pid を結果へ載せる。"""
    out["metrics"]["run_pid"] = run.detach(out["metrics"]["plan"], cwd)


# トランザクションと保存先を閉じた後に打つ、サブコマンドごとの後処理
_AFTER: dict[str, Callable[[dict[str, Any], Path], None]] = {"start": _detach_run}
# トランザクションを開く前に打つ、サブコマンドごとの前処理（設定のファイルを DB のトランザクションの外で読む）
_BEFORE: dict[str, Callable[[argparse.Namespace, Path], None]] = {"release": _read_delivered}


def _dispatch(a: argparse.Namespace, cwd: Path) -> dict[str, Any]:
    if a.action in SESSIONS:
        return SESSIONS[a.action](a, _where(cwd))
    where = _where(cwd)
    before = _BEFORE.get(a.action)
    if before is not None:
        before(a, cwd)
    with store.open_store(where.url, where.root) as st:
        with store.transaction(st) as conn:
            out = COMMANDS[a.action](a, conn, where.repo)
        if st.warnings:
            out.setdefault("warnings", []).extend(st.warnings)
    after = _AFTER.get(a.action)
    if after is not None:
        after(out, cwd)
    return out


def _cmd_run(a: argparse.Namespace, where: run.Where) -> dict[str, Any]:
    final = run.advance(where, a.plan, run.policy())
    summary = f"計画 {a.plan} の耐久ワークフローが終わった（{final['outcome']}・起動した {len(final['launched'])}・起動できなかった {len(final['failed'])}）"
    return result.result(TOOL, result.OK, summary, metrics=final, warnings=final["errors"])


def _cmd_wait(a: argparse.Namespace, where: run.Where) -> dict[str, Any]:
    with store.open_store(where.url, where.root) as st:
        pid = plan_id(where.repo, a.plan)

        def read() -> wait.Seen:
            with store.transaction(st) as conn:
                return wait.read_seen(conn, pid, a.after, wait.now())

        seen = wait.wait(read, a.known_stalls, limits.seconds(wait.POLL))
    got = wait.report(a.plan, seen, a.known_stalls)
    return result.result(TOOL, result.OK, got["summary"], items=got["items"], metrics=got["metrics"], next=got["next"])


SESSIONS: dict[str, Callable[[argparse.Namespace, run.Where], dict[str, Any]]] = {"run": _cmd_run, "wait": _cmd_wait, "status": _cmd_status}


# 止まった例外の型 → 結果を作る関数（例外の MRO を順にたどって引く。表に無ければ invalid）
_STOPPED: dict[type, Callable[[Any], dict[str, Any]]] = {
    model.Refused: functools.partial(command.stopped_refused, TOOL),
    lane.FormatMismatch: lambda exc: result.stopped(TOOL, lane.FormatMismatch.kind, str(exc)),
    durable.StoreStopped: lambda exc: exc.stopped(TOOL),
    sa.exc.SQLAlchemyError: functools.partial(command.stopped_db, TOOL),
    identity.IdentityError: lambda exc: result.stopped(TOOL, "config_broken", str(exc)),
    subprocess.CalledProcessError: lambda exc: result.stopped(
        TOOL, "precondition", f"git の中で打つ（チェックアウトの保存先を求められない）: {exc}"
    ),
}


def _stopped(exc: Exception) -> dict[str, Any]:
    make = next((_STOPPED[k] for k in type(exc).__mro__ if k in _STOPPED), None)
    return make(exc) if make is not None else result.stopped(TOOL, "invalid", str(exc))


STOPPABLE = (
    model.Refused,
    lane.FormatMismatch,
    durable.StoreStopped,
    sa.exc.SQLAlchemyError,
    contracts.ContractError,
    GitError,
    identity.IdentityError,
    subprocess.CalledProcessError,
)


def main(argv: list[str]) -> int:
    try:
        a = parser().parse_args(argv)
    except SystemExit as exc:
        # 使い方の誤りは argparse が標準エラーへ書いた。--help は 0
        return causes.exit_code("invalid") if exc.code else 0
    try:
        out = _dispatch(a, Path.cwd())
    except STOPPABLE as exc:
        out = _stopped(exc)
    return result.emit(out)
