"""サブコマンド `ndf run`: Issue の番号を渡すと、実装からマージ・Issue のクローズまでを進める。

    ndf run <Issue の番号>... [--concurrency <数>] [--account <名前>] [--release <patch|minor|major>] [--approve | --reject <理由>]
    ndf run --report [<Issue の番号>...]
    ndf run --status [<Issue の番号>...]
    ndf run <Issue の番号>... --detach   # 会話と分離した tmux のセッションの中で動かし、すぐに戻る（#5855）
    ndf run --stop <Issue の番号>...      # 流している Issue を止める（#5874）

AI は起動するたびに中継のアカウントの登録簿から起動先を選び直し、利用上限に当たれば替え先で実行し直す（`--account` で明示の名前を先に置く。#5857）。
始めに Issue ごとにモード（利用者・影響・説明責任・仕様の変化・時期の 5 つの軸の値の組）を決め、値から組み立てた工程で進める（#6033）。
途中で止まっても落ちても、同じコマンドをもう一度実行すれば続きから進む（記録は耐久ワークフロー。`record`）。
AI が満たせなかった受け入れ条件を返すと、PR はマージしても Issue は閉じず、結果の `items` は `partial` で残りを `unmet` に出す（#5834）。
承認の工程（影響が通常・重大の設計の承認と、初期開発でないフェーズの本番へのマージの承認）では止まり、結果の `items` の `approval` に
何を承認するかと読む材料を返す。利用者が回答した後にだけ `--approve`（却下なら `--reject <理由>`）を添えて実行し直すと、回答を記録に残して続きから進む。
運用中のフェーズで `merge_base_branch`・`release_branch` の版上げの PR は、マージの前に承認で止まり、材料を結果の `metrics.release.approval` に返す。
利用者が承認した後にだけ、Issue の番号を省いた `--release <幅> --approve` で続きから進む（#5851）。途中の進みは標準エラーに 1 行ずつ、結果は最後に結果 JSON で出す。
始めに毎回、マージ・クローズの後に残ったブランチ・worktree・退避先を片付ける（`ndf worktree sweep` と同じ。残して知らせるものは `warnings`）。
続けて、期間を過ぎて終わった Issue の記録を退避して消す（`retention`。`--report` の値は変わらない。#5889）。
`--report` は何も進めず、書き込みの排他を取らずに記録から Issue ごとの着手からマージまでの時間・工程ごとの時間・費用・直した回数と、手戻り率（マージした PR のうち原因の PR を書いたものの割合）を集計して出す（端末なら表）。
`--status` は何も進めず、AI も呼ばず、書き込みの排他も取らずに、記録から Issue ごとの進み具合（状態・今の工程・停止理由・PR・費用・時刻）を出す。流している途中に別のプロセスから打てる（#5864）。
`--detach` で動かしている Issue には、tmux のサーバー・セッションの名前と、つなぐコマンドを `tmux` に添える。
止まりの記録（`stops`。ログインが無い・利用上限・端末の入力待ち・起動し直しの上限）のある Issue には、種類の値つきで `stop` に添える。
Issue の記録が無い（始める前に止まった）Issue も、止まりの記録があれば `stopped` の行で出す（#5875）。
`--detach` は、打つごとに専用の tmux のサーバーを起動し、その中のシェルの繰り返しで同じ引数の `ndf run` を動かして、すぐに戻る（`detach`）。
承認の回答（`--approve`・`--reject`）は最初の 1 回だけに付け、起動し直しには付けない（次の承認を人が読まずに通さない。#5876）。
別のプロセスが進めている Issue（記録が進行中で、進めていたプロセスが動いている）は進めず、止まりとして返す。
工程を始める Issue にはマシン間のロック（`lock`。git ref `refs/ndf/lock/<番号>`）を掛け、他のマシンが流している Issue は進めず、
その理由で止まりとして返す。期限の切れたロックは取り直し、push 済みのブランチがあればそこから続ける。done・partial で外し、止まった
Issue は掛けたままにする（#5926）。ロックを取った後に Issue が閉じていれば、流さずにロックを外して `skipped_closed` で返す（#5979）。
工程の境目で NDF の導入に新しいバージョンがあれば、新しい工程を始めずに止まり、終了コードの表の `relaunch` で終わる（#5856）。
結果は `stopped`（`cause.kind` が `relaunch`）で、バージョンと新しい `bin/ndf` を `metrics.relaunch` に返す。`--detach` の繰り返しは
その `bin/ndf` で同じ引数で起動し直し、外から直接打った `ndf run` では、起動し直すかを呼んだ側が決める。
`--stop` は、別のプロセスが流している Issue に止める求めを書いてその子の組を止め、流している側が止まりを記録するのを待って返す（`stop`・`halt`）。
止めた Issue の記録は `stopped_by_user` で、同じプロセスのほかの Issue は続く。`--detach` のセッションからは番号を外し、Issue が残らなければ閉じる。
動いていない番号には何もせず、items の `result` の `not_running` で知らせる。同じ番号でもう一度実行すると、止まった工程から続く。
"""

from __future__ import annotations

import argparse
import functools
import importlib
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

from ndf import cli, identity
from ndf.adapters import git, github
from ndf.contracts import result
from ndf.core import places
from ndf.domains.run import (
    children,
    claims,
    destination,
    detach,
    flow,
    gate,
    halt,
    login,
    procedures,
    record,
    report,
    retention,
    steps,
    stop,
    stops,
    switch,
)
from ndf.domains.run.outside import Outside
from ndf.domains.worktree import sweep

TOOL = cli.tool_of(__name__)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=f"ndf {TOOL}", description="Issue の番号を渡すと、実装からマージまでを進める。もう一度実行すると続きから進む"
    )
    p.add_argument("issues", type=int, nargs="*", help="Issue の番号")
    p.add_argument("--concurrency", type=int, help="同時に進める Issue の数。省けば工程の定義の concurrency")
    p.add_argument("--account", metavar="名前", help="AI を起動する中継の登録済みアカウント。省けば起動ごとに登録簿から選ぶ")
    p.add_argument(
        "--release",
        choices=["patch", "minor", "major"],
        help="すべての Issue が終わったら、この幅でバージョンを上げて出す。Issue を省けばリリースだけを行う",
    )
    answer = p.add_mutually_exclusive_group()
    answer.add_argument(
        "--approve", action="store_true",
        help="承認を待つ Issue（Issue を省いて --release と添えれば版上げの PR）を承認して続きから進む。利用者が回答した後にだけ打つ",
    )  # fmt: skip
    answer.add_argument("--reject", metavar="理由", help="承認を待つ Issue を却下し、理由を渡して設計からやり直す")
    p.add_argument("--report", action="store_true", help="何も進めず、記録から Issue ごとの時間と費用を集計して出す。Issue を省けば全件")
    p.add_argument(
        "--status", action="store_true",
        help="何も進めず、記録から Issue ごとの進み具合を出す。流している途中に別のプロセスから打てる。Issue を省けば全件",
    )  # fmt: skip
    p.add_argument(
        "--stop", action="store_true",
        help="別のプロセスが流している Issue の AI・検査・起動し直しを止める。同じ番号でもう一度実行すると止まった工程から続く",
    )  # fmt: skip
    p.add_argument("--detach", action="store_true", help="会話と分離した tmux のセッションの中で動かし、すぐに戻る。tmux が必要")
    # --detach の tmux の中の繰り返しが、繰り返しのマーカーのファイルを添えて打つ
    p.add_argument("--detached", metavar="マーカー", help=argparse.SUPPRESS)
    return p


def _approver(job: flow.Job, outside: Outside) -> Optional[str]:
    """承認を渡した GitHub の利用者を、設定したサービスの責任者と照らす（`gate.check_approver`）。

    当たらなければ、理由を記録の承認の材料に残してから `flow.NotApprover` を上げる。`ndf queue` が代わりに打った承認は
    queue のプロセスの token で照らすので、責任者でなければ弾かれ、材料に載った理由で人へ届く（責任者が自分で実行する）。"""
    try:
        return gate.check_approver(destination.project(job), outside.login)
    except flow.NotApprover as exc:
        flow.refuse_approval(job, f"{exc}。サービスの責任者が自分の GitHub の token で `ndf run {job.number} --approve` を打つ")
        raise


def _run_all(
    numbers: list[int],
    concurrency: Optional[int],
    main: Path,
    answer: Optional[tuple[bool, Optional[str]]] = None,
    account: Optional[str] = None,
) -> list[flow.Job]:
    """Issue を進める。`answer`（承認か・却下の理由）を渡せば、先にどの Issue にも回答を記録する（待っていなければ `flow.NotWaiting`、
    承認を渡したのが設定したサービスの責任者でなければ `flow.NotApprover`）。

    `account` は AI を起動するアカウントの明示の名前（`--account`）。"""
    workflow, folder = procedures.all_steps(), places.prepare("ndf-run", main)
    outside = Outside(main, git.Git(main).remote_repo(), workflow["tools"], account)
    jobs = [flow.Job.open(n, folder, main, outside) for n in dict.fromkeys(numbers)]
    if answer is not None:
        waiting = [j for j in jobs if j.data.get("status") != flow.WAITING]
        if waiting:
            raise flow.NotWaiting(f"承認を待っていない Issue がある: {', '.join(f'#{j.number}' for j in waiting)}")
        by = [_approver(j, outside) if answer[0] else None for j in jobs]
        for job, who in zip(jobs, by):
            flow.answer(job, *answer, who)
    busy = {j.number for j in jobs if report.busy_elsewhere(j.data)}
    for job in (j for j in jobs if j.number in busy):  # 同じ Issue を 2 つのプロセスで進めない
        job.data = {**job.data, "status": flow.STOPPED, "reason": f"別のプロセス（pid {job.data['pid']}）が進めている"}
    busy |= _stop_previous_children([j for j in jobs if j.number not in busy], folder)
    for left in children.sweep_scratch(folder):  # 前の回の子を止めた後に、落ちた回の一時領域を消す
        print(f"落ちた実行の一時領域 {left} を消せない", file=sys.stderr, flush=True)
    for job in (j for j in jobs if j.number not in busy):  # もう一度実行した Issue は、前の --stop の求めと止まりの記録を残さない
        halt.withdraw_request(folder, job.number)
    stops.unset(folder, [j.number for j in jobs if j.number not in busy])
    pool = ThreadPoolExecutor(max_workers=concurrency or workflow["concurrency"])
    with children.handling_signals():  # SIGTERM・SIGHUP を受けたら、起動した子を止めてから終わる
        _advance_all(pool, [j for j in jobs if j.number not in busy], main, outside)
    return jobs


def _claim_and_run(job: flow.Job, main: Path, outside: Outside) -> None:
    """Issue 1 件を進める。ロックは流し始めるときに掛け、終わったらすぐ外す（順番を待つ Issue には掛けない。#5994）。"""
    if job.data.get("status") != flow.DONE and claims.lock_all([job], main, outside):
        return
    try:
        flow.run(job, switch.choose_mode, steps.ACTIONS, destination.base_phase)
    finally:
        claims.unlock_finished([job], outside)


def _advance_all(pool: ThreadPoolExecutor, jobs: list[flow.Job], main: Path, outside: Outside) -> None:
    """止まっていない Issue を並べて進め、すべて終わるまで待つ。Ctrl+C なら起動した子を止め、始めていない Issue へ進まない。"""
    try:
        futures = [pool.submit(_claim_and_run, job, main, outside) for job in jobs]
        for future in futures:
            future.result()
    except KeyboardInterrupt:  # Ctrl+C は新しい組で動く子に届かないので、止めてから伝える
        children.stop_live()
        raise
    finally:
        pool.shutdown(cancel_futures=True)  # Ctrl+C なら、始めていない Issue へ進まない


def _stop_previous_children(jobs: list[flow.Job], folder: Path) -> set[int]:
    """前の回（kill されて落ちた回を含む）の子の組が残っていれば止める。別のホストの記録が残る Issue は止まりにして番号を返す。"""
    refused: set[int] = set()
    for job in jobs:
        try:
            stopped = children.stop_recorded(folder, job.number)
        except children.Refused as exc:
            job.data = {**job.data, "status": flow.STOPPED, "reason": str(exc)}
            refused.add(job.number)
            continue
        if stopped:
            job.say(f"前の回の子のプロセスの組 {', '.join(map(str, stopped))} が残っていたので止めた")
    return refused


def _sweep(main: Path) -> list[str]:
    """マージ・クローズの後に残ったものを片付け、消さずに残したものを知らせる文を返す。片付けに失敗しても Issue は進める。"""
    try:
        in_use = functools.partial(report.branch_in_use, places.resolve("ndf-run", main))
        rec = sweep.sweep(main, github.GitHub(git.Git(main).remote_repo(), github.client()), in_use, Path.cwd())
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、Issue の作業は止めずに知らせる
        print(f"片付けに失敗した: {exc}", file=sys.stderr, flush=True)
        return [f"片付けに失敗した: {exc}"]
    print(f"片付け: {len(rec.items)} 件（消さずに知らせるものは結果の warnings）", file=sys.stderr, flush=True)
    return sweep.kept_notes(rec)


def _prune(main: Path) -> list[str]:
    """期間を過ぎた Issue の記録を退避して消す（`retention`）。失敗しても Issue は進め、知らせる文を返す。"""
    try:
        gone = retention.prune(places.prepare("ndf-run", main))
    except Exception as exc:  # noqa: BLE001 ファイル: 記録の DB のどの失敗でも、Issue の作業は止めずに知らせる
        print(f"記録の退避に失敗した: {exc}", file=sys.stderr, flush=True)
        return [f"記録の退避に失敗した: {exc}"]
    if gone:
        print(f"期間を過ぎた {len(gone)} 件の Issue の記録を退避した", file=sys.stderr, flush=True)
    return []


def _item(job: flow.Job) -> dict[str, Any]:
    data = job.data
    done = data["status"] == flow.DONE
    row = {"kind": "issue", "name": f"#{job.number}", "result": data["status"], "pr": data.get("pr"), "usd": data["usd"]}
    row["docs"], row["mode"] = data.get("docs"), data.get("mode")
    if done and data.get("unmet"):
        return {**row, "result": flow.PARTIAL, "unmet": data["unmet"]}
    if done or data["status"] == flow.CLOSED:
        return row
    stopped = {**row, "step": data["step"], "reason": data["reason"], "worktree": data.get("worktree")}
    if data["status"] == flow.WAITING:
        return {**stopped, "approval": data["approval"]}
    return {**stopped, "disk": data["disk"]} if "disk" in data else stopped


def _finished_summary(merged: int, partial: int, closed: int) -> str:
    """止まった Issue が無いときの要約の文。"""
    summary = f"{merged} 件の Issue をマージした"
    if partial:
        summary += f"（うち {partial} 件は満たしていない受け入れ条件が残り、Issue を開いたまま残した。残りは items の unmet）"
    if closed:
        summary += f"（ほかに {closed} 件は Issue が閉じているので流していない）"
    return summary


def _release(level: str, main: Path, jobs: list[flow.Job], approve: bool = False) -> dict[str, Any]:
    """バージョンを上げて出す。出した後は記録に残し、同じ Issue でもう一度実行しても 2 度出さない。"""
    rows = report.rows(places.prepare("ndf-run", main), procedures.all_steps()["lead_until"])
    out = importlib.import_module("ndf.domains.run.release").release(level, main, rows, approve)
    for job in jobs:
        job.save(released=True)
        flow.keep(job)
    return out


def _report(numbers: list[int], main: Path) -> int:
    items = report.rows(places.prepare("ndf-run", main), procedures.all_steps()["lead_until"], numbers)
    metrics = {**report.medians(items), "issues": len(items), "usd": round(sum(i["usd"] for i in items), 4)}
    summary = f"{len(items)} 件の Issue の時間と費用と手戻り率を集計した"
    return result.emit(result.result(TOOL, result.OK, summary, items=items, metrics=metrics), columns=report.COLUMNS)


def _progress(numbers: list[int], main: Path) -> int:
    folder = places.resolve("ndf-run", main)
    items = report.progress_rows(folder, numbers, stops.read(folder, numbers))
    attached = {n: s for s in detach.sessions(folder, os.environ) for n in s.issues}
    for item in items:
        if int(item["name"][1:]) in attached:  # --detach で動かしている。人が tmux につないで画面を見る・入力に回答する
            item["tmux"] = attached[int(item["name"][1:])].fields()
    metrics = {"status_version": report.STATUS_VERSION, "issues": len(items)}
    summary = f"{len(items)} 件の Issue の進み具合を出した"
    return result.emit(result.result(TOOL, result.OK, summary, items=items, metrics=metrics), columns=report.STATUS_COLUMNS)


def _stop_issues(numbers: list[int], main: Path) -> int:
    """別のプロセスが流している Issue を止める（`stop`）。動いていない番号には何もせず、結果の items で知らせる。"""
    items, notes = stop.stop_issues(places.resolve("ndf-run", main), numbers, os.environ)
    done = sum(1 for i in items if i["result"] == halt.USER_STOP)
    summary = f"{len(items)} 件のうち {done} 件を止めた"
    metrics = {"issues": len(items), halt.USER_STOP: done}
    if any(i["result"] == halt.REFUSED for i in items):
        return result.emit(result.stopped(TOOL, "precondition", summary, items=items, metrics=metrics, warnings=notes))
    return result.emit(result.result(TOOL, result.OK, summary, items=items, metrics=metrics, warnings=notes))


def _detach(argv: list[str], numbers: list[int], main: Path) -> int:
    """会話と分離した専用の tmux のサーバーの中の繰り返しで `ndf run <argv>`（`--detach` を除く）を動かし、すぐに戻る。"""
    missing = detach.tmux_missing(os.environ)
    if missing is not None:
        return result.emit(result.deps_missing(TOOL, missing))
    rest = [a for a in argv if a != "--detach"]
    got = detach.start_detached(rest, numbers, main, places.prepare("ndf-run", main), os.environ)
    if got.session is None:
        return result.emit(result.stopped(TOOL, "precondition", got.detail))
    items = [{"kind": "session", "name": got.session.name, "result": "started", **got.session.fields()}]
    return result.emit(result.result(TOOL, result.OK, got.detail, items=items, metrics={"issues": len(numbers)}))


def _relaunch_stop(
    jobs: list[flow.Job], items: list[dict[str, Any]], metrics: dict[str, Any], notes: list[str], mark: Optional[str]
) -> Optional[int]:
    """NDF の新しいバージョンのために止まった Issue があれば、終了コードの表の `relaunch` で終える。無ければ None。

    `--detached` のマーカー `mark` があれば、繰り返しが次に打つ新しいバージョンの `bin/ndf` をその隣へ書く（#5856）。"""
    moved = next((m for j in jobs if (m := detach.relaunching(j.data)) is not None), None)
    if moved is None:
        return None
    detail = (
        f"NDF の新しいバージョン {moved['to']} がある（動いているのは {moved['from']}）。"
        f"{moved['entrypoint']} で同じ引数で実行すると、新しいバージョンで続きから進む"
    )
    fields = {"items": items, "metrics": dict(metrics, relaunch=moved), "warnings": notes}
    return result.emit(detach.relaunch_result(TOOL, detail, moved["entrypoint"], mark, **fields))


def _inside_detached(args: argparse.Namespace) -> Optional[int]:
    """`--detach` の繰り返しが起動した回: `--stop` でマーカーから外した Issue を進めず、ログインを確かめる。進めてよければ None。"""
    listed = detach.still_listed(Path(args.detached), args.issues)
    if args.issues and not listed:
        return result.emit(result.stopped(TOOL, "incomplete", "--stop で止めた Issue だけが残り、進める Issue が無い"))
    args.issues = listed
    return _login_stop(args.issues, args.account)


def _login_stop(numbers: list[int], wanted: Optional[str]) -> Optional[int]:
    """tmux の中の claude が、AI の起動で使うつもりのアカウント（`--account` の `wanted` か登録簿から選んだもの。登録簿が無ければ
    起動したときの環境）でログインしていなければ、どの Issue も始めずに止まる。していれば None。

    Issue の記録はまだ無く tmux のサーバーも閉じるので、理由は Issue ごとの止まりの記録に残し、`--status` で読めるようにする（#5875）。"""
    problem = login.account_login_problem(os.environ, Path.cwd(), wanted)
    if problem is None:
        return None
    detail = f"どの Issue も始めずに止まった: {problem}"
    folder = places.prepare("ndf-run", places.main_dir(Path.cwd()))
    stops.write(folder, numbers, stops.login_note(identity.claude_config_root(os.environ)), detail)
    return result.emit(result.stopped(TOOL, "precondition", detail))


def main(argv: list[str]) -> int:
    try:
        return _main_body(argv)
    finally:
        record.stop_dbos()  # 記録の DB を閉じる（走っている実行が記録を終えるのを待つ）


def _answer_of(parser: argparse.ArgumentParser, args: argparse.Namespace) -> Optional[tuple[bool, Optional[str]]]:
    """引数の組み合わせを確かめ、承認の回答（承認か・却下の理由）を返す。回答が無ければ None。"""
    if not args.issues and args.release is None:
        parser.error("Issue の番号か --release を渡す")
    answer = (True, None) if args.approve else (False, args.reject) if args.reject is not None else None
    if answer is not None and not args.issues and not (args.approve and args.release is not None):
        parser.error("--reject には Issue の番号を、--approve には Issue の番号か --release を渡す")
    return answer


def _aside(parser: argparse.ArgumentParser, args: argparse.Namespace) -> Optional[int]:
    """Issue を進めない口（`--status`・`--report`・`--stop`）なら行って終了コードを返す。どれでもなければ None。"""
    if args.status or args.report:
        return (_progress if args.status else _report)(args.issues, places.main_dir(Path.cwd()))
    if not args.stop:
        return None
    if not args.issues:
        parser.error("--stop には止める Issue の番号を渡す")
    return _stop_issues(args.issues, places.main_dir(Path.cwd()))


def _main_body(argv: list[str]) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    aside = _aside(parser, args)
    if aside is not None:
        return aside
    answer = _answer_of(parser, args)
    main_dir = places.main_dir(Path.cwd())
    # 分離して動かす（--detach）か、その tmux の中で止めた Issue を外してログインを確かめる（--detached）
    early = _detach(argv, args.issues, main_dir) if args.detach else _inside_detached(args) if args.detached else None
    if early is not None:
        return early
    notes = _sweep(main_dir) + _prune(main_dir)
    try:
        jobs = _run_all(args.issues, args.concurrency, main_dir, answer, args.account) if args.issues else []
    except (flow.NotWaiting, flow.NotApprover) as exc:
        parser.error(str(exc))
    items = [_item(j) for j in jobs]
    left = [i for i in items if i["result"] not in (flow.DONE, flow.PARTIAL, flow.CLOSED)]
    closed = sum(1 for i in items if i["result"] == flow.CLOSED)
    metrics: dict[str, Any] = {
        "done": len(items) - len(left) - closed, "stopped": len(left), flow.CLOSED: closed, "usd": round(sum(i["usd"] for i in items), 4),
    }  # fmt: skip
    relaunched = _relaunch_stop(jobs, items, metrics, notes, args.detached)
    if relaunched is not None:
        return relaunched
    if left:
        gaps = [{"kind": i["step"], "name": i["name"], "reason": i["reason"]} for i in left]
        detail = f"{len(items)} 件のうち {len(left)} 件が止まった。理由を直して（承認待ちなら、{flow.ANSWER_HINT}）同じコマンドをもう一度実行すると続きから進む"
        return result.emit(result.stopped(TOOL, "incomplete", detail, items=items, metrics=metrics, gaps=gaps, warnings=notes))
    partial = sum(1 for i in items if i["result"] == flow.PARTIAL)
    metrics["partial"] = partial
    summary = _finished_summary(len(items) - closed, partial, closed) if items else "リリースした"
    if args.release is not None and (not jobs or not all(j.data.get("released") for j in jobs)):
        try:
            metrics["release"] = _release(args.release, main_dir, jobs, args.approve and not args.issues)
        except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、マージした Issue の結果を添えて止まる
            if hasattr(exc, "approval"):  # 版上げの PR の承認を待つ（release.ApprovalWaiting）
                metrics["release"] = {"approval": exc.approval}
                detail = f"{exc}。利用者が承認した後にだけ --release {args.release} --approve（Issue の番号は省く）を添えてもう一度実行すると続きから進む"
                gaps = [{"kind": "release", "name": exc.approval["pr"], "reason": str(exc)}]
                return result.emit(result.stopped(TOOL, "incomplete", detail, items=items, metrics=metrics, gaps=gaps, warnings=notes))
            detail = f"{summary}が、リリースに失敗した: {exc}" if items else f"リリースに失敗した: {exc}"
            return result.emit(result.stopped(TOOL, "unknown", detail, items=items, metrics=metrics, warnings=notes))
    return result.emit(result.result(TOOL, result.OK, summary, items=items, metrics=metrics, warnings=notes))
