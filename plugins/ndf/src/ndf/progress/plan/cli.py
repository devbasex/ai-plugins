"""サブコマンド `ndf lanes`: 計画のステートマシンとレーンのステートマシンを読み書きする（#3097）。

サブコマンドと引数の一覧は `ndf.progress.plan.cli_parser` のモジュールの説明にある（`--help` の説明もそこから出す）。
"""

from __future__ import annotations

import argparse
from dataclasses import replace
import functools
import json
import logging
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional, TextIO

import sqlalchemy as sa

from ndf import contracts, identity
from ndf.child_command import ndf_command
from ndf.adapters import github
from ndf.adapters.git import Git, GitError
from ndf.contracts import causes, limits, result
from ndf.core import actors, durable, merge_approval, places
from ndf.progress import command, lane, model, store
from ndf.progress.plan import (
    BY_HUMAN,
    LANE_CHANGES_SCHEMA,
    LANE_SCHEMA,
    RELEASED,
    RETURNED,
    SPRINT_PLAN,
    TOOL,
    Adding,
    Changing,
    PlanInputError,
    PlanInputs,
    ReleaseAnswer,
    RequestAnswer,
    add_lane_with,
    answer_request,
    answerable_request,
    answered_row,
    ask_request,
    change_lanes,
    close_request,
    check_created,
    gate_question,
    make_plan,
    move_row,
    pause_plan,
    plan_doc_of,
    plan_id,
    read_doc,
    read_inputs,
    read_plan_file,
    record_decided,
    record_release,
    released_where,
    resume_cancelled,
    resume_plan,
    source_of,
    start_from,
    status_of,
    stop_plan,
)
from ndf.progress.command import FactUnknown
from ndf.progress.lane import launch, machine
from ndf.progress.plan import external, idle, keep, leave_probe, report, run, run_decide, run_failed, run_state, wait
from ndf.progress.plan import cli_parser
from ndf.progress.plan.cli_parser import RowAction, RowCommand
from ndf.progress.plan.merge_sync import MergeSource, read_merge_files

log = logging.getLogger(__name__)

Command = Callable[[argparse.Namespace, sa.Connection, str], dict[str, Any]]

# `start` が再開の指示を書く前の状態（実行中・区切り停止）。中止した計画は `start` が断る
RECOVERED_STATES = (lane.RUNNING, lane.PAUSED)


def _ok(summary: str, **metrics: Any) -> dict[str, Any]:
    return result.result(TOOL, result.OK, summary, metrics=metrics)


def _pid(conn: sa.Connection, repo: str, name: str) -> str:
    pid = plan_id(repo, name)
    lane.read_plan(conn, pid)
    return pid


def _check_start(a: argparse.Namespace, cwd: Path) -> None:
    """保存先を準備する（旧い形を退避しうる）前に、`start` の引数の組み合わせと `--resume` の計画があるかを確かめる（#4550）。

    計画は保存先を変えずに読む（`store.open_existing`）。保存先が無いか空なら計画も無いとして断り、移行が要る形なら退避せずに止まる。
    ここでは計画のステートマシンがあるかだけを 1 行で読み、状態は再開するトランザクション（`resume_plan`）で 1 回だけ読む。
    求めたリポジトリの識別は `a.known_repo` に置き、`_where` が git を打ち直さずに使う。
    """
    if a.resume is None:
        if a.plan_file is None:
            raise PlanInputError("start には計画のファイルか --resume <計画名> を渡す")
        return
    if a.plan_file is not None:
        raise PlanInputError("start に計画のファイルと --resume を一緒に渡さない（どちらか一方を渡す）")
    root = command.store_root_of(cwd)
    url = store.default_url(root)
    if store.sqlite_path(url) is not None and (not root.is_dir() or not identity.holds_data(root)):
        raise model.Refused(f"計画 {a.resume} は無い。作るときはファイルを渡す")
    try:
        with store.open_existing(url, root) as st, store.transaction(st) as conn:
            repo = command.repo_id(cwd)
            if store.read_machine(conn, plan_id(repo, a.resume)) is None:
                raise model.Refused(f"計画 {a.resume} は無い。作るときはファイルを渡す")
    except store.StoreNotReady:
        raise store.StoreNotReady(
            f"計画 {a.resume} を再開する前に、ステートマシンの保存先の用意か移行が要る（保存先は変えずに止めた）。"
            "保存先を用意するコマンド（ndf lanes status など）は、旧い形の保存先を退避する"
        ) from None
    a.known_repo = repo


def _read_plan_files(a: argparse.Namespace) -> PlanInputs:
    """引数の計画ファイルと各スプリントの計画ファイルを読む（`init`・`start` で共有）。"""
    return read_inputs([Path(p) for p in (a.plan_file, *a.sprint_plan_files)])


def _read_for_start(a: argparse.Namespace, _cwd: Path) -> None:
    """`start` の前処理。対象の計画の名前を決め、計画ファイルなら読んだ入力を `a.start_inputs` に置き、
    耐久ワークフローの記録から状態が `ERROR` の実行の ID を `a.failed_runs` に置く。

    名前は `--resume` の引数か、計画ファイルの `plan_doc_of` の名前で、どちらで打っても同じ計画の同じ ID を読む。
    計画ファイルと記録は DB のトランザクションの外で読む（`_read_merge_files` と同じ扱い）。
    記録の場所は、`_dispatch` が用意した保存先（`a.store_root`）から求める（保存先を用意し直さない）。
    """
    if a.resume is not None:
        name = a.resume
    else:
        a.start_inputs = _read_plan_files(a)
        name = plan_doc_of(a.start_inputs)[0]["name"]
    a.failed_runs = run_failed.failed_runs(a.store_root, run.durable_key(name))


def _cmd_create(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    """計画を作る（`init`・`start`）。`start` は作ってあれば始め、実行中か区切りで止めた計画なら同じトランザクションで
    再開の指示を書く（#4575 の決定 1）。前の状態（作ったときは None）を `a.prior` に置き、後処理（`_detach_run`）が読む。"""
    a.prior = None
    merge = a.merge_source
    if a.resume is not None:
        pid, a.prior = resume_plan(conn, repo, a.resume, merge, a.failed_runs, a.rerun)
    else:
        if a.action == "start":
            pid, a.prior = start_from(conn, repo, a.start_inputs, merge, a.failed_runs, a.rerun)
        else:
            pid = _init(conn, repo, _read_plan_files(a), merge)
    if a.prior in RECOVERED_STATES:
        lane.request_recovery(conn, pid, "organizer")
    view, _ = lane.read_plan(conn, pid)
    a.down_keeper = keep.last_keeper_pid(view)
    summary = f"計画 {view.name} のステートマシンを作った（{model.label(view.state)}・レーン {len(view.lanes)}）"
    return _ok(summary, plan_id=pid, plan=view.name, state=view.state)


def _init(conn: sa.Connection, repo: str, inputs: PlanInputs, merge: MergeSource) -> str:
    """計画を未着手で作る。同じ名前の計画が既にあれば断る。"""
    doc, sprint_plans = plan_doc_of(inputs)
    existing = store.read_machine(conn, plan_id(repo, doc["name"]))
    if existing is not None:
        raise model.Refused(f"計画 {doc['name']} のステートマシンは既にある", current_id=existing["id"])
    return check_created(conn, make_plan(conn, repo, doc, False, sprint_plans, source_of(inputs)), merge)


def _status_read(conn: sa.Connection, repo: str, plan: str) -> tuple[str, Any, Any]:
    pid = _pid(conn, repo, plan)
    view, rows = lane.read_view(conn, pid)
    return pid, view, rows


def _cmd_status(a: argparse.Namespace, where: run.Where) -> dict[str, Any]:
    """計画の状態。生死の材料（`ndf progress wait` など同じ DB を開くサブコマンド）は、ステートマシンを読んでトランザクションを
    閉じてから読む（耐久ワークフローの `observe` と同じ順）。

    `metrics.formats` は自分の形の番号。見守りプロセスが、導入済みのバージョンのこの値を読む（#4304 の決定 13）。"""
    with store.open_store(where.url, where.root) as st:
        pid, view, rows = store.read(st, lambda conn: _status_read(conn, where.repo, a.plan))
        warnings = list(st.warnings)
    out = status_of(pid, view, rows, datetime.now(UTC), run.probes(where.repo, a.plan))
    # 終わったレーン（完了・中止）は載せず数だけ残す。読み手が毎回読み飛ばす分を出さない
    finished = [i for i in out["items"] if model.is_terminal(i["state"])]
    out["items"] = [i for i in out["items"] if not model.is_terminal(i["state"])]
    out["metrics"]["finished_lanes"] = len(finished)
    out["metrics"]["formats"] = lane.current_formats()
    if warnings:
        out.setdefault("warnings", []).extend(warnings)
    return out


def _cmd_seats(stdin: Optional[TextIO] = None) -> dict[str, Any]:
    """実行中の行を持つレーンのラッパーの名前を返す（`ndf relay spawn`・`restart` が頼む。#4044）。

    標準入力の `ndf relay ls` の `items`（登録簿の一覧）から、計画の索引にある計画だけを読む。子プロセスは起動しない
    （Git も `ndf relay ls` も呼ばない）。端末なら待たずに止める。読めない計画は読めた分で続け、`metrics.unreadable` に載せる。
    `items` の要素は共通の結果の規約でオブジェクトに限るので、名前は `{"name": ..., "standby": ...}` で返す。`standby` は待機レーンなら
    待機の理由（`phase`・`approval`）、ほかは null（#5151）。"""
    src = stdin if stdin is not None else sys.stdin
    detail = "登録簿の一覧（ndf relay ls の items の JSON 配列）を標準入力に渡す"
    if src.isatty():
        return result.stopped(TOOL, "invalid", detail)
    try:
        listed = launch.wrappers_by_name(json.load(src))
    except ValueError:
        listed = None
    if listed is None:
        return result.stopped(TOOL, "invalid", detail)
    seated = machine.machine_seats(listed)
    reasons = dict(seated.standby)
    return result.result(
        TOOL,
        result.OK,
        f"実行中の行を持つレーンのラッパー: {len(seated.names)} 本",
        items=[{"name": n, "standby": reasons.get(n)} for n in sorted(seated.names)],
        metrics={"unreadable": list(seated.unreadable), "legacy": seated.legacy},
    )


def _cmd_lane_add(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    decl = read_doc(Path(a.lane_file), LANE_SCHEMA, "レーンの設定")
    sprint_plan = None if a.sprint_plan_file is None else read_plan_file(Path(a.sprint_plan_file))
    if sprint_plan is not None and sprint_plan.kind != SPRINT_PLAN:
        raise PlanInputError(f"lane add の 3 つ目に渡すのはスプリント実行計画だけ: {sprint_plan.path}")
    pid = _pid(conn, repo, a.plan)
    tid = add_lane_with(conn, pid, decl, Adding(a.request, sprint_plan, a.replace, merge=a.merge_source))
    return _ok(f"計画 {a.plan} にレーン {decl['name']} を足した", lane_machine_id=tid)


def _read_changes(a: argparse.Namespace, _cwd: Path) -> None:
    """`set` の引数の排他を確かめ、`--from` の変更のファイルを読んで `a.lane_changes` に置く（#5299）。

    計画の状態に依らない検査なので、書き込みのトランザクションを開く前に済ませる（SQLite の `BEGIN IMMEDIATE` は保存先全体の
    書き込みを排他するので、ファイルを読む間ほかのレーンの記録を待たせない）。形の誤りは、取り違えたファイルの値を出さないよう
    場所と規則の名前だけで返す。"""
    if (a.lane is None) == (a.from_file is None):
        raise PlanInputError("set にはレーンか --from <変更のファイル> のどちらか一方を渡す")
    if a.from_file is None:
        changes = {k: v for k, v in (("touches", a.touches), ("after", a.after)) if v is not None}
        a.lane_changes = [(a.lane, changes)]
        return
    if a.touches is not None or a.after is not None:
        raise PlanInputError("set --from に --touches・--after を一緒に渡さない（変更のファイルに書く）")
    doc = read_doc(Path(a.from_file), LANE_CHANGES_SCHEMA, "レーンの変更", quote=False)
    a.lane_changes = [(c["lane"], {k: c[k] for k in ("touches", "after") if k in c}) for c in doc["changes"]]


def _read_merge_files(a: argparse.Namespace, cwd: Path) -> None:
    """打った作業ディレクトリのリポジトリの主の作業ディレクトリの設定から、重なってもマージで解くファイルの一覧を読み、入れ物を
    `a.merge_source` に置く（#5298）。設定のファイルを DB のトランザクションの外で読むための前処理で、コマンドは同じ入れ物を渡す。"""
    a.merge_source = MergeSource(read_merge_files(cwd))


def _warn_merge_files(out: dict[str, Any], a: argparse.Namespace) -> dict[str, Any]:
    """コマンドの結果の `warnings` に、一覧の設定の診断を足す。同期がロックの下で読み直したときは置き換えた後の値を読むので、
    計画の検査が使った一覧と `warnings` が食い違わない。"""
    invalid = a.merge_source.read.invalid
    return out if invalid is None else {**out, "warnings": [*out["warnings"], invalid] if "warnings" in out else [invalid]}


def _cmd_set(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    """1 本のレーン（位置引数）か、複数のレーンの変更のファイル（`--from`。#5299）。引数とファイルは `_read_changes` が先に読む。"""
    items = a.lane_changes
    pid = _pid(conn, repo, a.plan)
    change_lanes(conn, pid, items, a.reason, a.request, how=Changing(quote=a.from_file is None, merge=a.merge_source))
    if a.from_file is None:
        return _ok(f"計画 {a.plan} のレーン {a.lane} を変えた", changes=items[0][1])
    return _ok(f"計画 {a.plan} のレーン {'・'.join(n for n, _ in items)} を変えた", changes=dict(items))


def _cmd_move(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    key = move_row(conn, _pid(conn, repo, a.plan), (a.from_lane, a.row), a.to_lane, a.reason)
    return _ok(f"行 {a.from_lane}/{a.row} をレーン {a.to_lane} の行 {key} へ移した", row=key)


def _cmd_stop(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    if not a.now:
        return _stop_at_boundary(a, conn, repo)
    running = stop_plan(conn, _pid(conn, repo, a.plan), a.reason)
    items = [{"sprint_id": s, "next": result.command("progress", "cancel", s, "--reason", a.reason)} for s in running]
    out = _ok(f"計画 {a.plan} を中止した（実行中のスプリント {len(running)}）", running=running)
    out["items"] = items
    return out


def _stop_at_boundary(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    """区切りで止める。実行中の行は終わりまで流れ、再開は `start --resume <計画>` で同じ名前の計画を選ぶ。

    計画のファイルを渡す `start` は、前のバージョンで作った計画とファイルの要約が合わない計画を断るので、`next` はファイルを要しない形にする。
    """
    running = pause_plan(conn, _pid(conn, repo, a.plan), a.reason)
    out = _ok(f"計画 {a.plan} を区切りで止めた（終わりまで流す実行中のスプリント {len(running)}）", running=running)
    out["items"] = [{"sprint_id": s} for s in running]
    out["next"] = result.command(TOOL, "start", "--resume", a.plan)
    return out


def _cmd_request_close(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    if a.resume_run is not None:
        if a.level is not None:
            raise model.Refused("--resume-run と --level は一緒に指定しない")
        resume_cancelled(conn, _pid(conn, repo, a.plan), a.request, a.reason, a.resume_run)
    else:
        close_request(conn, _pid(conn, repo, a.plan), a.request, a.reason, level=a.level)
    level = "" if a.level is None else f"（組み直す桁 {a.level}）"
    return _ok(f"計画 {a.plan} のリクエスト {a.request} を閉じた{level}", request=a.request)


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


def _refuse_from_lane(_a: argparse.Namespace, _cwd: Path) -> None:
    """レーンの会話からの回答を断る。レーンの AI が、自分の送ったリクエストに回答できないようにする（I11）。"""
    if actors.relay_plan(os.environ) or external.organizer_dir(os.environ) is not None:
        raise model.Refused("レーンからは回答できない（環境変数 NDF_RELAY_PLAN か NDF_ORGANIZER_DIR がある）。回答はオーガナイザーが打つ")


def _cmd_request_answer(a: argparse.Namespace, where: run.Where) -> dict[str, Any]:
    """回答の記録。承認ゲートの回答か承認の証跡を書けた後に、計画とレーンの作業へ記録する。

    途中で落ちても同じ引数で打ち直せる（承認ゲートの回答は冪等のキーがリクエストのキーで、証跡は同じ行を重ねない）。
    記録済みの同じ回答は、承認ゲートの回答も証跡も打たずに成功で返す。

    回答の有無を読むところから記録するまでを、リクエストごとの排他（`store.run_lock`）で囲む。並行する違う回答が
    どちらも証跡を書くと、計画の記録と PR の最新の証跡が食い違うため。排他を取れない呼び出しは何も書かずに断る。
    """
    answer = RequestAnswer(a.result, a.reason, a.by)
    with store.open_store(where.url, where.root) as st:
        with store.transaction(st) as conn:
            pid = _pid(conn, where.repo, a.plan)
        with store.run_lock(st, f"{pid}/request/{a.request}"):
            got = _record_request_answer(a, st, pid, answer)
        if isinstance(got, dict):
            return got
        request, new, in_lane, written = got
        warnings = [*st.warnings, *written]
    said = "記録した" if new else "記録してある"
    out = _ok(f"計画 {a.plan} のリクエスト {a.request} の回答（{a.result}）を{said}", request=a.request, result=a.result)
    if not in_lane and request.body.get("kind") != run_decide.RELEASE_READY:
        warnings.append(f"回答を載せるレーンの作業を特定できないので、レーン {request.lane} の画面へだけ返す")
    if warnings:
        out["warnings"] = warnings
    return out


def _record_request_answer(
    a: argparse.Namespace, st: store.Store, pid: str, answer: RequestAnswer
) -> dict[str, Any] | tuple[lane.Request, bool, bool, list[str]]:
    """リクエストごとの排他の中で打つ部分。承認ゲートの回答か証跡を書けなければ、その結果を返して何も記録しない。

    書けたら、リクエスト・新しく記録したか・レーンの作業へ載せたか・証跡のコマンドの警告を返す。"""
    with store.transaction(st) as conn:
        view, rows = lane.read_view(conn, pid)
        request = answerable_request(view, a.request, answer)
        found = answered_row(conn, pid, rows, request)
    written: list[str] = []
    argv = _evidence_argv(a, request, found) if request.answer is None else None
    if argv is not None:
        got = _sub_result(argv)
        if got["status"] != result.OK:
            return got
        written = got["warnings"] if "warnings" in got else []
        outputs = got["outputs"] if "outputs" in got else {}
        approval = outputs["approval"] if "approval" in outputs else None
        if isinstance(approval, int):
            # `merge_on: dispatch` の CD の起動に渡す承認の ID を回答と一緒に記録する（PR 5319 の r1-2）
            answer = replace(answer, approval=approval)
    # 承認ゲートの回答を書いたスプリントと同じ行へだけ記録する（書く間に行が入れ替わったら断る。#4685）
    expected = (found[2].key, str(found[2].sprint_id)) if found is not None and argv is not None else None
    with store.transaction(st) as conn:
        new, in_lane = answer_request(conn, pid, a.request, answer, expected)
    return request, new, in_lane, written


def _evidence_argv(a: argparse.Namespace, request: lane.Request, found: tuple[str, str, lane.LaneRow] | None) -> list[str] | None:
    """記録の前に打つコマンドの引数。無ければ None（区分が承認ゲートでない質問と、`returned`）。

    - `release_ready`: `ndf release-steps answer --by user`。提示した HEAD・資料・提示の ID・前の回答はリクエストの中身から読む
    - 承認ゲートの質問: `ndf answer`。冪等のキーはリクエストのキー。承認ゲートの値は利用者に示した routes の値をそのまま渡し、
      足りない値は `--require-presented` を受けた `ndf answer` が断る
    """
    body = request.body
    if body.get("kind") == run_decide.RELEASE_READY:
        shown = merge_approval.ReleaseShown(**{name: body[name] for name in merge_approval.ReleaseShown._fields})
        argv = ["release-steps", "answer", "--repo", shown.repo, "--pr", str(body["pr"]), "--answer", a.result]
        flags = merge_approval.release_flags(shown.head, str(body[model.MATERIAL_KEY]), shown.presentation, shown.after)
        return [*argv, "--by", merge_approval.USER_BY, *flags]
    if a.result == RETURNED:
        return None
    if not gate_question(request):
        # 渡された承認ゲートの値を捨てて記録しない（区分を運ぶ前の hook が書いた質問は、承認ゲートの質問と確かめられない）
        if a.gate or merge_approval.seen_argv(a):
            raise model.Refused(
                f"リクエスト {a.request} は承認ゲートの質問と確かめられず、承認ゲートの回答を記録できない。"
                f"ndf lanes answer を --result {RETURNED} で打って、レーンに区分を付けて質問し直させる"
            )
        return None
    if found is None:
        raise model.Refused(f"レーン {request.lane} の実行中の作業が無く、承認ゲートの回答を書くステートマシンを特定できない")
    if not a.gate:
        raise PlanInputError("承認ゲートの引数が足りない: --gate（利用者に示した質問の routes の値をそのまま渡す）")
    argv = ["answer", str(found[2].sprint_id), "--gate", a.gate, "--result", a.result, "--reason", a.reason, "--by", BY_HUMAN]
    argv += ["--key", f"lanes:{a.request}", "--require-presented"]
    argv += merge_approval.seen_argv(a) + (["--notes", a.notes] if a.notes else [])
    return [*argv, "--drop", *(str(n) for n in a.drop)] if a.drop else argv


def _sub_result(argv: list[str]) -> dict[str, Any]:
    """承認の記録を書く自分のサブコマンドを打つ。書けなければ元の停止の理由を持つ結果を返す。"""
    got = launch._probe(launch._entry(*argv), None)
    if got is None:
        return result.stopped(TOOL, "unknown", f"ndf {argv[0]} の結果を読めない（同じコマンドを打ち直す）")
    if got["status"] == result.OK:
        return got
    cause = got["cause"] if "cause" in got else {"kind": "unknown", "detail": got["summary"]}
    return result.stopped(TOOL, cause["kind"], cause["detail"], retry_after=cause.get("retry_after"))


def _cmd_answered(a: argparse.Namespace, conn: sa.Connection, _repo: str) -> dict[str, Any]:
    seq = lane.record_answer(conn, a.sprint_id, {"answer": a.answer})
    if seq is None:
        raise model.Refused(f"スプリント {a.sprint_id} を持つレーンの行が無い")
    return _ok(f"スプリント {a.sprint_id} の回答をレーンの行へ載せた（次はそのレーンの conductor が next を打つ）", seq=seq)


def _reset_lane_denials() -> None:
    """記録できたら、区分の無い質問の拒否の通算を `ndf relay denials-reset` で 0 に戻す。ラッパーの外（名前が無い）なら何もしない。

    戻せなくても記録は残すので、失敗は断らず警告に残す（層の規則で `progress` は `domains` を読めないので子として打つ）。
    """
    name = os.environ.get(identity.env_name("relay-name"))
    if not name:
        return
    done = subprocess.run(ndf_command("relay", "denials-reset", name), capture_output=True, check=False)
    if done.returncode != 0:
        log.warning("拒否の通算を戻せなかった", extra={"wrapper": name, "code": done.returncode})


def _cmd_decided(a: argparse.Namespace, conn: sa.Connection, _repo: str) -> dict[str, Any]:
    questions = _read_json_value(Path(a.questions))
    seq = record_decided(conn, a.sprint_id, questions, a.choice, a.reason)
    _reset_lane_denials()
    return _ok(f"スプリント {a.sprint_id} のレーンが自分で決めた質問を記録した", seq=seq)


def _read_json_value(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PlanInputError(f"質問 {path} を JSON として読めない: {exc}") from exc


def _row_change(a: argparse.Namespace) -> lane.RowChange:
    return lane.RowChange("conductor", getattr(a, "reason", None), getattr(a, "index", None))


def _cmd_row(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    """レーンの conductor のサブコマンド（レーンのステートマシンを書く）。計画の解決の要否は解析器が渡す。"""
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


def _no_row(sprint_id: str) -> str:
    """`row end`・`row resumed` が、渡された値から行を探せないときに断る文（#4558・#4685）。"""
    return (
        f"スプリント {sprint_id} を指すレーンの行が無く、行を書かなかった。"
        "行のために作ったスプリントのステートマシンの ID（`sprint:<キー>:<名前>`。`ndf progress new` の結果の ID）を渡す"
    )


def _row_end(a: argparse.Namespace, conn: sa.Connection) -> dict[str, Any]:
    found = lane.sprint_row(conn, a.sprint_id, lock=True)
    if found is None:
        raise model.Refused(_no_row(a.sprint_id))
    nxt = lane.end_found(conn, found, a.outcome, "conductor")
    return _ok(f"スプリント {a.sprint_id} の行を{model.label(a.outcome)}にした", next_row=nxt)


def _row_resumed(a: argparse.Namespace, conn: sa.Connection) -> dict[str, Any]:
    seq = lane.record_resumed(conn, a.sprint_id, "conductor", a.act, a.answered)
    if seq is None:
        raise model.Refused(_no_row(a.sprint_id))
    return _ok(f"スプリント {a.sprint_id} の回答の後の next を記録した", seq=seq)


# row のサブコマンドごとの、ハンドラ・計画の解決の要否・plan と lane の後に足す引数（足す順）。パーサーの登録と振り分けが共有する
ROW_COMMANDS: dict[RowAction, RowCommand] = {
    RowAction.ADD: RowCommand(
        _row_add,
        True,
        (cli_parser.arg_issues, functools.partial(cli_parser.arg_index, required=False), cli_parser.arg_args, cli_parser.arg_reason),
    ),
    RowAction.MOVE: RowCommand(
        _row_move, True, (cli_parser.arg_row, functools.partial(cli_parser.arg_index, required=True), cli_parser.arg_reason)
    ),
    RowAction.CANCEL: RowCommand(_row_cancel, True, (cli_parser.arg_row, cli_parser.arg_reason)),
    RowAction.CARRY: RowCommand(_row_carry, True, (cli_parser.arg_row, cli_parser.arg_issues, cli_parser.arg_reason)),
    RowAction.START: RowCommand(_row_start, True, (cli_parser.arg_row, cli_parser.arg_sprint)),
    RowAction.END: RowCommand(_row_end, False, (cli_parser.arg_sprint_id, cli_parser.arg_outcome)),
    RowAction.RESUMED: RowCommand(_row_resumed, False, (cli_parser.arg_sprint_id, cli_parser.arg_resumed_by)),
}


def parser() -> argparse.ArgumentParser:
    """`ndf lanes` の解析器（引数の定義は `cli_parser`。row の表はここから渡す）。"""
    return cli_parser.parser(ROW_COMMANDS)


def _idle_refresh(a: argparse.Namespace, where: run.Where, pid: str, st: store.Store) -> dict[str, Any]:
    actor = idle.caller_actor(os.environ)
    model.check_writer("plan", "idle_listed", actor)

    def source_of() -> idle.Source:
        # 作り直すときだけ組む。使い回すときに git と gh を起動しない（#4088 の決定 24・I20）
        idle.refuse_tickets(where.cwd)
        git = Git(where.cwd)
        base = lane.base_ref_of(where.cwd)
        return idle.Source(github.GitHub(git.remote_repo(base.remote), github.client()), git, base)

    return idle.relist(st, pid, source_of, a.milestone, actor, lambda: datetime.now(UTC))


def _idle_set(a: argparse.Namespace, _where: run.Where, pid: str, st: store.Store) -> dict[str, Any]:
    how, issue = next((h, getattr(a, h)) for h in idle.HOWS if getattr(a, h) is not None)
    with store.transaction(st) as conn:
        idle.adjust(conn, pid, issue, how, a.reason, idle.caller_actor(os.environ))
    return _ok(f"計画 {a.plan} の一覧の課題 #{issue} を {how} にした", issue=issue, how=how)


def _idle_show(a: argparse.Namespace, where: run.Where, pid: str, st: store.Store) -> dict[str, Any]:
    with store.transaction(st) as conn:
        view, rows = lane.read_view(conn, pid)
    return idle.show_of(pid, view, rows, run.probes(where.repo, a.plan).wrappers())


_IDLE: dict[str, Callable[[argparse.Namespace, run.Where, str, store.Store], dict[str, Any]]] = {
    "refresh": _idle_refresh,
    "set": _idle_set,
    "show": _idle_show,
}


def _cmd_idle(a: argparse.Namespace, where: run.Where) -> dict[str, Any]:
    """空いた時間にやることの一覧（`refresh`・`set`・`show`）。書き手は `idle.caller_actor` が決め、事象の `actors` が断る。"""
    with store.open_store(where.url, where.root) as st:
        with store.transaction(st) as conn:
            pid = _pid(conn, where.repo, a.plan)
        out = _IDLE[a.idle_action](a, where, pid, st)
        if st.warnings:
            out.setdefault("warnings", []).extend(st.warnings)
    return out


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
    "decided": _cmd_decided,
    "row": _cmd_row,
}


def _where(cwd: Path, repo: str | None = None) -> run.Where:
    """計画の保存先を求め、チェックアウトの保存先を用意する。

    リポジトリの識別を前処理で求めてあれば（`repo`）、DB を開いて git を打ち直さずに使う。
    """
    root, url = command.prepare_checkout_store(cwd)
    if repo is not None:
        return run.Where(root=root, url=url, repo=repo, cwd=cwd)
    with store.open_store(url, root):
        return run.Where(root=root, url=url, repo=command.repo_id(cwd), cwd=cwd)


class KeepStartError(Exception):
    """見守りプロセスの起動の値を書けない・起動できない（`start` が `precondition` で止まる）。"""


def _detach_keep(a: argparse.Namespace, out: dict[str, Any], where: run.Where) -> None:
    """計画を始めた後に、計画を進める耐久ワークフローを見守る見守りプロセスを切り離して起動し、pid を結果へ載せる。

    起動し直しに使う値（作業場所と残す変数。`start.json`）を先に書く。見守りプロセスが既に動いていれば起動せず pid を null にする
    （2 本にしない）。書けない・起動できなければ `OSError` で止める（計画は始まっている。直して打ち直す）。
    """
    plan = out["metrics"]["plan"]
    record = run.record_dir(where.cwd, plan)
    try:
        keep.save_start(record, where.cwd, os.environ)
        # 起動の判断は 1 つの排他の中で行う（同時に打った `start` が後継を重ねて起動しない。#5550 の決定 7）
        with keep.succession(record):
            out["metrics"]["keep_pid"] = keep.launch_keeper(getattr(a, "down_keeper", None), plan, record, where.cwd)
    except OSError as exc:
        raise KeepStartError(f"見守りプロセスを起動できない（計画 {plan} は始まっている。直して start を打ち直す）: {exc}") from exc


# トランザクションと保存先を閉じた後に打つ、サブコマンドごとの後処理
_AFTER: dict[str, Callable[[argparse.Namespace, dict[str, Any], run.Where], None]] = {"start": _detach_keep}


# トランザクションを開く前に打つ、サブコマンドごとの前処理（設定のファイルを DB のトランザクションの外で読む）
def _then(*steps: Callable[[argparse.Namespace, Path], None]) -> Callable[[argparse.Namespace, Path], None]:
    def run_all(a: argparse.Namespace, cwd: Path) -> None:
        for step in steps:
            step(a, cwd)

    return run_all


_BEFORE: dict[str, Callable[[argparse.Namespace, Path], None]] = {
    "release": _read_delivered,
    "set": _then(_read_changes, _read_merge_files),
    "lane": _read_merge_files,
    "init": _read_merge_files,
    "start": _then(_read_merge_files, _read_for_start),
}


# 保存先を準備する前に打つ、サブコマンドごとの前処理（保存先を変えずに断れる誤りを先に断る）
_BEFORE_STORE: dict[str, Callable[[argparse.Namespace, Path], None]] = {"start": _check_start, "answer": _refuse_from_lane}


def _dispatch(a: argparse.Namespace, cwd: Path) -> dict[str, Any]:
    check = _BEFORE_STORE.get(a.action)
    if check is not None:
        check(a, cwd)
    if a.action == "seats":
        return _cmd_seats()
    if a.action == "keep":
        return _cmd_keep(a, _where(cwd))
    if a.action == "report":
        # 読むだけのコマンドなので、ほかのサブコマンドと違い見守りプロセスを起動し直さない
        return report.command_report(a.plan, _where(cwd))
    if a.action in SESSIONS:
        where = _where(cwd)
        return _ensure_keeper(a, SESSIONS[a.action](a, where), where)
    where = _where(cwd, getattr(a, "known_repo", None))
    before = _BEFORE.get(a.action)
    if before is not None:
        a.store_root = where.root  # 前処理は、用意した保存先をそのまま使う
        before(a, cwd)
    with store.open_store(where.url, where.root) as st:
        with store.transaction(st) as conn:
            out = COMMANDS[a.action](a, conn, where.repo)
        if hasattr(a, "merge_source"):
            out = _warn_merge_files(out, a)
        if st.warnings:
            out.setdefault("warnings", []).extend(st.warnings)
    after = _AFTER.get(a.action)
    if after is not None:
        # 後処理が見守りプロセスを起動した（または既に居ると確かめた）ので、`ensure` で重ねて起動しない
        after(a, out, where)
        return out
    return _ensure_keeper(a, out, where)


def _ensure_keeper(a: argparse.Namespace, out: dict[str, Any], where: run.Where) -> dict[str, Any]:
    """サブコマンドの後に、見守りプロセスが居なければ起動し直す。起動し直せない計画の警告を `warnings` へ足す。

    `wait` の後は打たない。待ちの最後の読みが既に `keep.ensure` を通し、結果を `keeper` と警告に載せている。"""
    plan = getattr(a, "plan", None)
    if COMMANDS.get(a.action) is _cmd_create or SESSIONS.get(a.action) in (_cmd_run, _cmd_wait) or not isinstance(plan, str):
        return out
    pid = plan_id(where.repo, plan)

    def load(conn: sa.Connection) -> Any:
        return None if store.read_machine(conn, pid) is None else lane.read_plan(conn, pid)[0]

    with store.open_store(where.url, where.root) as st:
        view = store.read(st, load)
    if view is None:
        return out
    _, warning = keep.ensure(where, plan, view, os.environ)
    if warning is not None:
        out.setdefault("warnings", []).append(warning)
    return out


def _instruct(where: run.Where, plan: str) -> None:
    """直接打った `run` の再開の指示（#4575 の決定 2）。書き手は耐久ワークフロー。"""
    with store.open_store(where.url, where.root) as st, store.transaction(st) as conn:
        lane.request_recovery(conn, plan_id(where.repo, plan), model.WORKFLOW_ACTOR)


def _cmd_run(a: argparse.Namespace, where: run.Where) -> dict[str, Any]:
    """耐久ワークフローを流す。`--instructed` でなければ、実行のキーのロックを取った後、DBOS を起動する前に指示を書く。"""
    # 耐久ワークフローの目印（#4050 の決定 23）。前景でも detach の子でもここを通り、このプロセスと起動する子が書き手 workflow になる
    os.environ[identity.env_name("lanes-run")] = a.plan
    before = None if a.instructed else functools.partial(_instruct, where, a.plan)
    final = run.advance(where, a.plan, run.policy(), before)
    summary = f"計画 {a.plan} の耐久ワークフローが終わった（{final['outcome']}・起動した {len(final[run_state.LAUNCHED])}・起動できなかった {len(final['failed'])}）"
    return result.result(TOOL, result.OK, summary, metrics=final, warnings=final["errors"])


def _cmd_keep(a: argparse.Namespace, where: run.Where) -> dict[str, Any]:
    """見守りプロセス。耐久ワークフローを起動し、異常に終わったら起動し直し、計画が終わるまで見守る（#4304）。

    `--lock-fd` は移行で置き換わるときだけ付く（引き継いだ排他のディスクリプタ）。
    """
    # 耐久ワークフローの目印（#4050 の決定 23）。起動する子が受け継ぐ
    os.environ[identity.env_name("lanes-run")] = a.plan
    final = keep.run(where, a.plan, lock_fd=a.lock_fd, succeed=a.succeed)
    outcome = final["outcome"]
    if outcome == keep.GAVE_UP:
        return result.stopped(TOOL, "work_stopped", f"計画 {a.plan} の耐久ワークフローの起動し直しをやめた: {final['reason']}")
    summary = f"計画 {a.plan} が終わった（{outcome}）"
    if outcome == keep.ALREADY:
        summary = f"計画 {a.plan} の見守りプロセスは既に動いている"
    if outcome == keep.MIGRATED:
        summary = f"計画 {a.plan} の見守りを導入済みのバージョンへ移した"
    return result.result(TOOL, result.OK, summary, metrics={"outcome": outcome})


def _cmd_wait(a: argparse.Namespace, where: run.Where) -> dict[str, Any]:
    with store.open_store(where.url, where.root) as st:
        pid = plan_id(where.repo, a.plan)

        def read(deadline: float) -> wait.Seen:
            def load(conn: sa.Connection) -> tuple[wait.Seen, Any]:
                return wait.read_seen(conn, pid, a.after, wait.now()), lane.read_plan(conn, pid)[0]

            seen, view = store.read(st, load, deadline)
            state, _ = keep.ensure(where, a.plan, view, os.environ)
            # `busy`（確かめられなかった）は、そのまま渡して通知済みのフラグを保つ
            return replace(seen, keeper=state if state in ("down", "busy") else "up")

        seen = wait.wait(read, a.known_stalls, limits.seconds(wait.POLL), keeper_known=a.keeper_down_known)
    got = wait.report(a.plan, seen, a.known_stalls, seen.keeper_known)
    return result.result(
        TOOL, result.OK, got["summary"], items=got["items"], metrics=got["metrics"], next=got["next"], warnings=got["warnings"]
    )


SESSIONS: dict[str, Callable[[argparse.Namespace, run.Where], dict[str, Any]]] = {
    "run": _cmd_run,
    "wait": _cmd_wait,
    "status": _cmd_status,
    "answer": _cmd_request_answer,
    "idle": _cmd_idle,
}


# 止まった例外の型 → 結果を作る関数（例外の MRO を順にたどって引く。表に無ければ invalid）
_STOPPED: dict[type, Callable[[Any], dict[str, Any]]] = {
    model.Refused: functools.partial(command.stopped_refused, TOOL),
    lane.FormatMismatch: lambda exc: result.stopped(TOOL, lane.FormatMismatch.kind, str(exc)),
    durable.StoreStopped: lambda exc: exc.stopped(TOOL),
    sa.exc.SQLAlchemyError: functools.partial(command.stopped_db, TOOL),
    identity.IdentityError: lambda exc: result.stopped(TOOL, "config_broken", str(exc)),
    places.PlaceError: lambda exc: result.stopped(TOOL, exc.kind, exc.detail),
    github.GitHubError: lambda exc: result.stopped(TOOL, "work_stopped", idle.github_failure(exc)),
    KeepStartError: lambda exc: result.stopped(TOOL, "precondition", str(exc)),
    run_failed.RunStopped: lambda exc: result.stopped(TOOL, exc.kind, exc.summary, metrics={"failure": exc.failure}),
    subprocess.CalledProcessError: lambda exc: result.stopped(
        TOOL, "precondition", f"git の中で打つ（チェックアウトの保存先を求められない）: {exc}"
    ),
}


def _stopped(exc: Exception) -> dict[str, Any]:
    make = next((_STOPPED[k] for k in type(exc).__mro__ if k in _STOPPED), None)
    return make(exc) if make is not None else result.stopped(TOOL, "invalid", str(exc))


STOPPABLE = (
    model.Refused,
    KeepStartError,
    run_failed.RunStopped,
    lane.FormatMismatch,
    durable.StoreStopped,
    sa.exc.SQLAlchemyError,
    contracts.ContractError,
    GitError,
    identity.IdentityError,
    places.PlaceError,
    github.GitHubError,
    subprocess.CalledProcessError,
)


def main(argv: list[str], *, relay_probe: Optional[leave_probe.Probe] = None) -> int:
    """`relay_probe` は待機を出る手が読むリレーの記録の読み口（上の層にあるので `ndf.cli.PARTS` が渡す）。"""
    if relay_probe is not None:
        leave_probe.install(relay_probe)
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
