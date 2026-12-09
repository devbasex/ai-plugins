"""サブコマンド `ndf lanes`: 計画のステートマシンとレーンのステートマシンを読み書きする（#3097）。

ndf lanes init <計画のファイル> [<スプリント実行計画のファイル>...]
                                                 計画の検査を通し、計画のステートマシンと各レーンのステートマシンを未着手で作る。
                                                 先頭は並列開発計画（レーンが指すスプリント実行計画を続けて渡す）か、
                                                 単独のスプリント実行計画（レーン 1 つの計画にする。続けて渡さない）
ndf lanes start <計画のファイル> [<スプリント実行計画のファイル>...]
                                                 init と同じに作り（作ってあれば、渡したファイルが作成のときと同じかを確かめて読み）、
                                                 計画を始めて耐久ワークフローを切り離して起動する。実行中か区切りで止めた計画なら、
                                                 実行中の作業へ再開の指示を書く（実行中の計画では、耐久ワークフローが動いていないときだけ起動する）
ndf lanes start --resume <計画>                   ファイルを読まずに、保存済みの計画を名前で選んで始めるか再開する（再開の指示は上と同じ）
ndf lanes run <計画> [--instructed]              計画を進める耐久ワークフローを前で流す。実行のキーのロックを取った後に実行中の作業へ
                                                 再開の指示を書く（start が切り離して打つ --instructed は書かない）
ndf lanes wait <計画> [--after <番号>]           計画の知らせ（リクエスト・終わり・止まり）を、渡した番号より後からすべて待って返す
ndf lanes status <計画>                          計画とレーンのステートマシンから計画の状態を出す
ndf lanes report <計画>                          状況の報告の材料（レーンのグループ・課題の題・開いた PR・空き・リリースの後のマージ）を出す
ndf lanes seats                                  実行中の行を持つレーンのラッパーの名前を出す（標準入力の登録簿の一覧と、計画の索引から。
                                                 `ndf relay spawn`・`restart` が頼む。Git と子プロセスを使わない）
ndf lanes lane add <計画> <lane.json> [<スプリント実行計画のファイル>] [--replace <レーン>/<行>] [--request <リクエスト>]
                                                 レーンを足す。スプリント実行計画を指すレーンは、そのファイルを渡す。--replace は
                                                 作業から作った行を中止し、足すレーンへ移す（同じトランザクションで書く）
ndf lanes set <計画> <レーン> [--touches <場所>...] [--after <先>...] --reason <理由> [--request <リクエスト>]
ndf lanes move <計画> <元のレーン> <行> <先のレーン> --reason <理由>
ndf lanes stop <計画> [--now] --reason <理由>       区切りで止める（--now はすぐ中止する）。再開は start --resume <計画> を打つ
ndf lanes request close <計画> <リクエスト> --reason <理由> [--level patch|minor|major] [--resume-run <実行の ID>]
                                                 回答していないリクエストを閉じる。--level は release_ready を閉じて組み直すときの桁、
                                                 --resume-run は取り消された CD の実行で止まった release_stuck を閉じて再開する指定
ndf lanes question <計画> --wrapper <ラッパーの名前> --question <question.json>
                                                 レーンの質問（AskUserQuestion）をリクエストとして載せる（中継のラッパーが打つ）
ndf lanes release <計画> <リクエスト>... --result released|rejected --reason <理由> [--version <バージョン>] [--release <PR>]
                                                 まとめたリリースの回答を記録し、まとめたリクエストを閉じる。released なら、打った
                                                 作業ディレクトリ（リリースしたリポジトリ）の設定から届け先と保存先の種類も記録する
ndf lanes answer <計画> <リクエスト> --result <回答の語> --reason <理由> --by human|organizer
                                                 開いたリクエストへの回答を 1 回で記録する。承認ゲートの質問では、利用者に示した
                                                 routes の値（--gate・--head など）を続けて渡す。レーンの環境からは打てない
ndf lanes answered <スプリントのステートマシンの ID> --answer <回答>
ndf lanes decided <スプリントのステートマシンの ID> --questions <JSON のファイル> --choice <選んだ選択肢> --reason <理由>
                                                 レーンの conductor が、区分の無い質問を推奨で自分で決めた記録を書く（オーガナイザーへのリクエストは作らない）
ndf lanes idle refresh <計画> [--milestone <番号>]...   空いた時間にやることの一覧を作り直す（計画に変化が無ければ前の一覧を使う）
ndf lanes idle set <計画> (--pin|--exclude|--clear) <課題> --reason <理由>   一覧の課題を先頭へ出す・外す・調整を消す
ndf lanes idle show <計画>                       今の一覧とマシン全体の空きを出す（GitHub を読まない）
ndf lanes row add|move|cancel|carry|start|end|resumed ...   （レーンの conductor が打つ。レーンのステートマシン）

書き手はステップごとに 1 つに寄る。計画のステートマシンのサブコマンドの書き手はオーガナイザー（作成・レーンをまたぐ変更・中止・リクエストを閉じる・
回答の記録）で、完了は耐久ワークフロー（`run`）が書く。`row` のサブコマンドはレーンのステートマシン（`ndf.progress.lane`）を書き、
書き手はレーンの conductor になる。`question` はレーンの中継のラッパーが打ち、計画のステートマシンへ質問のリクエストを書く（#3035）。結果は結果 JSON の 1 行で返す。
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
    BY_ORGANIZER,
    LANE_SCHEMA,
    RELEASE_LEVELS,
    RELEASE_RESULTS,
    RELEASED,
    RETURNED,
    SPRINT_PLAN,
    TOOL,
    PlanInputError,
    PlanInputs,
    ReleaseAnswer,
    RequestAnswer,
    add_lane,
    answer_request,
    answerable_request,
    answered_row,
    ask_request,
    change_lane,
    close_request,
    create_plan,
    gate_question,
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
from ndf.progress.plan import external, idle, keep, report, run, run_decide, wait

log = logging.getLogger(__name__)

Command = Callable[[argparse.Namespace, sa.Connection, str], dict[str, Any]]

# `start` が再開の指示を書く前の状態（実行中・区切り停止）。中止した計画は `start` が断る
RECOVERED_STATES = (lane.RUNNING, lane.PAUSED)
# `start` が切り離して起動する `run` の引数（指示は `start` が書いてある）
INSTRUCTED = "--instructed"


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


def _cmd_create(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    """計画を作る（`init`・`start`）。`start` は作ってあれば始め、実行中か区切りで止めた計画なら同じトランザクションで
    再開の指示を書く（#4575 の決定 1）。前の状態（作ったときは None）を `a.prior` に置き、後処理（`_detach_run`）が読む。"""
    a.prior = None
    if a.resume is not None:
        pid, a.prior = resume_plan(conn, repo, a.resume)
    else:
        inputs = read_inputs([Path(p) for p in (a.plan_file, *a.sprint_plan_files)])
        if a.action == "start":
            pid, a.prior = start_from(conn, repo, inputs)
        else:
            pid = _init(conn, repo, inputs)
    if a.prior in RECOVERED_STATES:
        lane.request_recovery(conn, pid, "organizer")
    view, _ = lane.read_plan(conn, pid)
    summary = f"計画 {view.name} のステートマシンを作った（{model.label(view.state)}・レーン {len(view.lanes)}）"
    return _ok(summary, plan_id=pid, plan=view.name, state=view.state)


def _init(conn: sa.Connection, repo: str, inputs: PlanInputs) -> str:
    """計画を未着手で作る。同じ名前の計画が既にあれば断る。"""
    doc, sprint_plans = plan_doc_of(inputs)
    existing = store.read_machine(conn, plan_id(repo, doc["name"]))
    if existing is not None:
        raise model.Refused(f"計画 {doc['name']} のステートマシンは既にある", current_id=existing["id"])
    return create_plan(conn, repo, doc, False, sprint_plans, source_of(inputs))


def _cmd_status(a: argparse.Namespace, where: run.Where) -> dict[str, Any]:
    """計画の状態。生死の材料（`ndf progress wait` など同じ DB を開くサブコマンド）は、ステートマシンを読んでトランザクションを
    閉じてから読む（耐久ワークフローの `observe` と同じ順）。

    `metrics.formats` は自分の形の番号。見守りプロセスが、導入済みのバージョンのこの値を読む（#4304 の決定 13）。"""
    with store.open_store(where.url, where.root) as st:
        with store.transaction(st) as conn:
            pid = _pid(conn, where.repo, a.plan)
            view, rows = lane.read_view(conn, pid)
        warnings = list(st.warnings)
    out = status_of(pid, view, rows, datetime.now(UTC), run.probes(where.repo, a.plan))
    out["metrics"]["formats"] = lane.current_formats()
    if warnings:
        out.setdefault("warnings", []).extend(warnings)
    return out


def _cmd_seats(stdin: Optional[TextIO] = None) -> dict[str, Any]:
    """実行中の行を持つレーンのラッパーの名前を返す（`ndf relay spawn`・`restart` が頼む。#4044）。

    標準入力の `ndf relay ls` の `items`（登録簿の一覧）から、計画の索引にある計画だけを読む。子プロセスは起動しない
    （Git も `ndf relay ls` も呼ばない）。端末なら待たずに止める。読めない計画は読めた分で続け、`metrics.unreadable` に載せる。
    `items` の要素は共通の結果の規約でオブジェクトに限るので、名前は `{"name": ...}` で返す。"""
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
    return result.result(
        TOOL,
        result.OK,
        f"実行中の行を持つレーンのラッパー: {len(seated.names)} 本",
        items=[{"name": n} for n in sorted(seated.names)],
        metrics={"unreadable": list(seated.unreadable), "legacy": seated.legacy},
    )


def _cmd_lane_add(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]:
    decl = read_doc(Path(a.lane_file), LANE_SCHEMA, "レーンの設定")
    sprint_plan = None if a.sprint_plan_file is None else read_plan_file(Path(a.sprint_plan_file))
    if sprint_plan is not None and sprint_plan.kind != SPRINT_PLAN:
        raise PlanInputError(f"lane add の 3 つ目に渡すのはスプリント実行計画だけ: {sprint_plan.path}")
    tid = add_lane(conn, _pid(conn, repo, a.plan), decl, a.request, sprint_plan, a.replace)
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
    with store.transaction(st) as conn:
        new, in_lane = answer_request(conn, pid, a.request, answer)
    return request, new, in_lane, written


def _evidence_argv(a: argparse.Namespace, request: lane.Request, found: tuple[str, str] | None) -> list[str] | None:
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
    argv = ["answer", found[1], "--gate", a.gate, "--result", a.result, "--reason", a.reason, "--by", BY_HUMAN]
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


def _no_lane_row(sprint_id: str) -> model.Refused:
    """`row end`・`row resumed` に、どのレーンの行にも無い ID が渡されたときの断り（#4558）。"""
    return model.Refused(
        f"スプリント {sprint_id} を持つレーンの行が無い。"
        "スプリントのステートマシンの ID（`sprint:<…>`。`ndf lanes status` の行の `sprint_id`）を渡す"
    )


def _row_end(a: argparse.Namespace, conn: sa.Connection) -> dict[str, Any]:
    found = lane.sprint_row(conn, a.sprint_id)
    if found is None:
        raise _no_lane_row(a.sprint_id)
    nxt = lane.end_found_row(conn, found, a.sprint_id, a.outcome, "conductor")
    return _ok(f"スプリント {a.sprint_id} の行を{model.label(a.outcome)}にした", next_row=nxt)


def _row_resumed(a: argparse.Namespace, conn: sa.Connection) -> dict[str, Any]:
    seq = lane.record_resumed(conn, a.sprint_id, "conductor")
    if seq is None:
        raise _no_lane_row(a.sprint_id)
    return _ok(f"スプリント {a.sprint_id} の回答の後の next を記録した", seq=seq)


def _idle_refresh(a: argparse.Namespace, where: run.Where, pid: str, st: store.Store) -> dict[str, Any]:
    actor = idle.caller_actor(os.environ)
    model.check_writer("plan", "idle_listed", actor)

    def source_of() -> idle.Source:
        # 作り直すときだけ組む。使い回すときに git と gh を起動しない（#4088 の決定 24・I20）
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


ArgMaker = Callable[[argparse.ArgumentParser], Any]


def _replace_ref(value: str) -> tuple[str, str]:
    """`--replace` の値 `<レーン>/<行>` を（レーン, 行）に分ける（argparse の `type`）。"""
    name, _, row = value.partition("/")
    if not name or not row or "/" in row:
        raise argparse.ArgumentTypeError(f"--replace は <レーン>/<行> の形で渡す: {value}")
    return name, row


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


def _idle_parser(sub: Any) -> None:
    idle_sub = sub.add_parser("idle", help="空いた時間にやることの一覧（オーガナイザー）").add_subparsers(dest="idle_action", required=True)
    rf = idle_sub.add_parser("refresh")
    rf.add_argument("plan")
    rf.add_argument("--milestone", type=int, action="append", default=[], help="足して読むマイルストーンの番号")
    st = idle_sub.add_parser("set")
    st.add_argument("plan")
    how = st.add_mutually_exclusive_group(required=True)
    for name in idle.HOWS:
        how.add_argument(f"--{name}", type=int, help="課題の番号")
    st.add_argument("--reason", required=True)
    idle_sub.add_parser("show").add_argument("plan")


# `ndf lanes init`・`start` の計画のファイルの引数の説明（引数のスキーマと commands.md の生成元）
_PLAN_FILE_HELP = "並列開発計画か、単独のスプリント実行計画のファイル"
_SPRINT_PLAN_FILES_HELP = (
    "先頭に並列開発計画を渡すときは、レーンが参照するスプリント実行計画のファイルをすべて続けて渡す。"
    "先頭にスプリント実行計画を渡すときは、追加のファイルを渡さない"
)


def _request_close_args(req: argparse.ArgumentParser) -> None:
    """request close の引数。`_cmd_request_close` が断る同時指定を、引数のスキーマと引数表にも載せる（r5-5）。"""
    for arg in ("plan", "request"):
        req.add_argument(arg)
    req.add_argument("--reason", required=True)
    level = req.add_argument("--level", choices=RELEASE_LEVELS, help="release_ready を閉じて組み直すときに上げる桁（省けば直前の桁を保つ）")
    resume = req.add_argument("--resume-run", type=int, help="取り消された CD の実行で止まった release_stuck を閉じて再開する実行の id")
    level.ndf_excludes, resume.ndf_excludes = ("--resume-run",), ("--level",)


def _start_args(begin: argparse.ArgumentParser) -> None:
    """start の引数。"""
    # 計画のファイルを渡して始めるか、--resume で保存済みの計画を選ぶ。引数のスキーマでもどちらか一方だけを通す（`checks.spec_args`）
    either = ("plan_file", "--resume")
    head = begin.add_argument(
        "plan_file", nargs="?", help=_PLAN_FILE_HELP + "（保存済みの計画を名前で選ぶときは、代わりに --resume を渡す）"
    )
    head.ndf_one_of = either
    rest = begin.add_argument("sprint_plan_files", nargs="*", help=_SPRINT_PLAN_FILES_HELP)
    rest.ndf_requires = ("plan_file",)
    resume = begin.add_argument(
        "--resume",
        metavar="計画",
        help="ファイルを読まずに、保存済みの計画を名前で選んで始めるか再開する。計画のファイルと一緒には渡さない",
    )
    resume.ndf_one_of = either


def _answer_parsers(sub: Any) -> None:
    """answer と answered の引数。answer の承認ゲートの引数は `ndf answer` と同じ名前で受ける。"""
    answered = sub.add_parser("answered")
    answered.add_argument("sprint_id")
    answered.add_argument("--answer", required=True)
    decided = sub.add_parser("decided")
    decided.add_argument("sprint_id")
    decided.add_argument("--questions", required=True, help="AskUserQuestion の questions を書いた JSON のファイル")
    decided.add_argument("--choice", required=True, help="選んだ選択肢（推奨の選択肢）")
    decided.add_argument("--reason", required=True)
    ans = sub.add_parser("answer")
    ans.add_argument("plan")
    ans.add_argument("request", help="開いているリクエストのキー")
    ans.add_argument("--result", required=True, help="回答の語（利用者に問わずに戻すときは returned）")
    ans.add_argument("--reason", required=True)
    ans.add_argument("--by", required=True, choices=(BY_HUMAN, BY_ORGANIZER), help="回答した者。承認は human だけが記録できる")
    ans.add_argument("--gate", help="承認ゲートの質問の id（routes の値）")
    merge_approval.add_seen_arguments(ans)
    ans.add_argument("--notes", help="変更要求（request_changes）の指摘ファイル")
    ans.add_argument("--drop", type=int, nargs="*", default=[], help="設計承認ゲートで外す課題の番号")


def _lane_add_parser(sub: Any) -> None:
    """`lane add` の引数。"""
    add = sub.add_parser("lane").add_subparsers(dest="lane_action", required=True).add_parser("add")
    add.add_argument("plan")
    add.add_argument("lane_file")
    add.add_argument("sprint_plan_file", nargs="?", help="足すレーンが参照するスプリント実行計画のファイル")
    add.add_argument(
        "--replace",
        type=_replace_ref,
        metavar="レーン/行",
        help="作業から作った未着手の行を中止し、足すレーンへ移す（足すレーンは作業 1 つのスプリント実行計画を参照する）",
    )
    add.add_argument("--request")


def _lanes_run_args(rn: argparse.ArgumentParser) -> None:
    """`run` の引数。`--instructed` は `start` が再開の指示を書いてから切り離して打つときに付ける（#4575）。"""
    rn.add_argument("plan")
    rn.add_argument(INSTRUCTED, action="store_true", help="再開の指示を書かない（start が書いてから切り離して打つ）")


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=f"ndf {TOOL}", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init")
    init.add_argument("plan_file", help=_PLAN_FILE_HELP)
    init.add_argument("sprint_plan_files", nargs="*", help=_SPRINT_PLAN_FILES_HELP)
    init.set_defaults(resume=None)
    _start_args(sub.add_parser("start"))
    sub.add_parser("status").add_argument("plan")
    sub.add_parser("report").add_argument("plan")
    sub.add_parser("seats")
    _lanes_run_args(sub.add_parser("run"))
    kp = sub.add_parser("keep")
    kp.add_argument("plan")
    kp.add_argument("--lock-fd", type=int, default=None, help="移行で引き継いだ排他のディスクリプタ（置き換わるときだけ付く）")
    wt = sub.add_parser("wait")
    wt.add_argument("plan")
    wt.add_argument("--after", type=int, default=0, help="計画のステートマシンの事象の番号（前の wait の next が渡す）")
    wt.add_argument("--known-stalls", nargs="*", default=[], help="知らせ済みの止まり（<レーン>/<行>）")
    wt.add_argument(
        "--keeper-down-known", action="store_true", help="見守りプロセスが居ないことを通知済みとする（前の wait の next が渡す）"
    )
    _lane_add_parser(sub)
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
    _request_close_args(sub.add_parser("request").add_subparsers(dest="request_action", required=True).add_parser("close"))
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
    _idle_parser(sub)
    _answer_parsers(sub)
    _row_parser(sub)
    return ap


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
        out["metrics"]["keep_pid"] = None if keep.alive(record) else keep.detach(plan, where.cwd, dict(os.environ))
    except OSError as exc:
        raise KeepStartError(f"見守りプロセスを起動できない（計画 {plan} は始まっている。直して start を打ち直す）: {exc}") from exc


# トランザクションと保存先を閉じた後に打つ、サブコマンドごとの後処理
_AFTER: dict[str, Callable[[argparse.Namespace, dict[str, Any], run.Where], None]] = {"start": _detach_keep}
# トランザクションを開く前に打つ、サブコマンドごとの前処理（設定のファイルを DB のトランザクションの外で読む）
_BEFORE: dict[str, Callable[[argparse.Namespace, Path], None]] = {"release": _read_delivered}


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
        before(a, cwd)
    with store.open_store(where.url, where.root) as st:
        with store.transaction(st) as conn:
            out = COMMANDS[a.action](a, conn, where.repo)
        if st.warnings:
            out.setdefault("warnings", []).extend(st.warnings)
    after = _AFTER.get(a.action)
    if after is not None:
        # 後処理が見守りプロセスを起動した（または既に居ると確かめた）ので、`ensure` で重ねて起動しない
        after(a, out, where)
        return out
    return _ensure_keeper(a, out, where)


def _ensure_keeper(a: argparse.Namespace, out: dict[str, Any], where: run.Where) -> dict[str, Any]:
    """サブコマンドの後に、見守りプロセスが居なければ起動し直す。起動し直せない計画の警告を `warnings` へ足す。"""
    plan = getattr(a, "plan", None)
    if COMMANDS.get(a.action) is _cmd_create or SESSIONS.get(a.action) is _cmd_run or not isinstance(plan, str):
        return out
    pid = plan_id(where.repo, plan)
    with store.open_store(where.url, where.root) as st, store.transaction(st) as conn:
        if store.read_machine(conn, pid) is None:
            return out
        view, _ = lane.read_plan(conn, pid)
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
    summary = f"計画 {a.plan} の耐久ワークフローが終わった（{final['outcome']}・起動した {len(final['launched'])}・起動できなかった {len(final['failed'])}）"
    return result.result(TOOL, result.OK, summary, metrics=final, warnings=final["errors"])


def _cmd_keep(a: argparse.Namespace, where: run.Where) -> dict[str, Any]:
    """見守りプロセス。耐久ワークフローを起動し、異常に終わったら起動し直し、計画が終わるまで見守る（#4304）。

    `--lock-fd` は移行で置き換わるときだけ付く（引き継いだ排他のディスクリプタ）。
    """
    # 耐久ワークフローの目印（#4050 の決定 23）。起動する子が受け継ぐ
    os.environ[identity.env_name("lanes-run")] = a.plan
    final = keep.run(where, a.plan, lock_fd=a.lock_fd)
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

        def read() -> wait.Seen:
            with store.transaction(st) as conn:
                seen = wait.read_seen(conn, pid, a.after, wait.now())
                view, _ = lane.read_plan(conn, pid)
            state, _ = keep.ensure(where, a.plan, view, os.environ)
            return replace(seen, keeper="down" if state == "down" else "up")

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
