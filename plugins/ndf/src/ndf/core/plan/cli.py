"""サブコマンド `plan`: プランの実行の回を流す・待つ・待ちの一覧を出す。

ndf plan next <plan.json> [--from <ステップ>] [--state-dir <保存先>] [--answer <回答> --by <回答した者> [--waiting <待ち>] [--presented <提示>]] [--set <名前>=<値>]... [--fresh] [--rerun-stopped]
    回を始めるか続け、終わるか承認の回答を待つ所まで進める。回答を待つ所では承認ゲートの結果（routes）を出して抜ける。
    `--fresh` は前の回の耐久の記録に戻らず、新しい回で先頭のステップから流す。`--rerun-stopped` は続ける回が停止して
    終わっていれば、保存した停止の結果を返さずに同じ開始点から新しい回で流す（キューが渡す。#2468）
ndf plan queue <plan.json>... [--then <plan.json>...]... [--from <プラン>=<ステップ>]... [--resume [--retry <プラン>]...] [--fresh] [--queue-dir <保存先>]
    ステップ（並びと `--then` の区切り）ごとに、触るファイルの重ならない組でプランを並べて流す。`--fresh` は子の next へ渡す
ndf plan wait <plan.json>... [--state-dir <保存先>] [--timeout <秒>]
    DBOS を開かずに回のバックアップと待ちの目印を見回り、止まり・承認ゲート・終わりを種類つきで返す（next は続きの待ち）。
    `--state-dir` は `next` に渡した保存先（プラン 1 本のときだけ）
ndf plan pending
    チェックアウトの保存先から、待ちを抱えた（PENDING・ENQUEUED・DELAYED）実行を並べる（B5）
ndf plan check <plan.json>...
    プランの形と、キューの組（触るファイルの重なり・前提）を確かめる

結果 JSON を標準出力へ 1 行で出す。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple, NoReturn, Optional

from ndf import identity
from ndf.contracts import causes, exit_codes, internal, limits, result
from ndf.contracts.exit_codes import GATE, OK, STOPPED
from ndf.core import actors, durable
from ndf.core.plan import files, model, queue_decide, queue_run, runner, wait_decide

TOOL = runner.TOOL
# 待ちの上限の既定と、見回りの間隔の方針（contracts/limits/）
WAIT_DEFAULT = "supervise.wait-default"
WAIT_POLL = "durable.wait-from-poll"


def wait_default_seconds() -> float:
    """待ちの上限の既定の秒。"""
    return float(limits.seconds(WAIT_DEFAULT))


def _root() -> Path:
    return durable.store_root(identity.load().name, Path.cwd())


def _url() -> Optional[str]:
    """ステートマシンと同じ DB を使うときの URL（`NDF_PROGRESS_DB`。無ければチェックアウトの保存先の SQLite）。値は秘密として伏せる。"""
    value = os.environ.get("NDF_PROGRESS_DB")
    return value if value else None  # noqa: NDF501 利用者の入力: 空の NDF_PROGRESS_DB は未設定と同じ


def _exit_with(out: dict[str, Any]) -> NoReturn:
    """結果を出し、DBOS を閉じずにプロセスを抜ける（承認の回答を待つ耐久ワークフローをキーのファイルに残す）。"""
    code = result.emit(out)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


def _cmd_next(a: argparse.Namespace) -> int:
    if a.by is not None and not actors.ACTORS.match(a.by):
        return result.emit(result.stopped(TOOL, "invalid", actors.invalid_message(a.by)))
    root = _root()
    cwd = Path.cwd()
    try:
        with runner.plan_lock(runner.state_dir_of(Path(a.plan), a.state_dir, cwd)):
            inv = runner.prepare(
                root, Path(a.plan), a.start, a.state_dir, cwd, runner.RunOptions(_pairs(a.sets, "--set"), a.fresh, a.rerun_stopped)
            )
            reply = runner.Reply(a.answer, a.by, a.waiting, a.presented) if a.answer is not None else None
            return result.emit(runner.advance(root, inv, reply, _exit_with, _url()))
    except model.PlanError as exc:
        return result.emit(result.stopped(TOOL, "invalid", str(exc)))
    except durable.StoreStopped as exc:
        return result.emit(exc.stopped(TOOL, kind="path"))


def _pairs(values: Optional[list[str]], flag: str) -> dict[str, str]:
    """`<名前>=<値>` の並びを辞書にする。形が違えば `model.PlanError`。"""
    out: dict[str, str] = {}
    for value in values if values is not None else []:
        name, sep, rest = value.partition("=")
        if not sep or not name or not rest:
            raise model.PlanError(f"{flag} は <名前>=<値> の形にする: {value}")
        out[name] = rest
    return out


def _stages(a: argparse.Namespace, cwd: Path) -> list[list[queue_run.Entry]]:
    """引数からキューのステップを作る。プランは絶対のパスにし、`--from` の開始点を付ける。"""
    starts = _pairs(a.starts, "--from")
    groups = [a.plans, *(a.then if a.then is not None else [])]
    stages = [[queue_run.Entry((cwd / p).resolve(), model.load(cwd / p)) for p in group] for group in groups]
    names = [e.plan.name for stage in stages for e in stage]
    unknown = sorted(set(starts) - set(names))
    if unknown:
        raise model.PlanError(f"--from のプランがキューに無い: {', '.join(unknown)}")
    if len(set(names)) != len(names):
        raise model.PlanError("キューに同じ名前のプランが 2 本ある")
    # 停止の回数を消す前に確かめる（改名・削除したステップを前の next の --from から受けても、回数を消さずに断る。#2468）
    plans = {e.plan.name: e.plan for stage in stages for e in stage}
    stale = sorted(f"{n}={s}" for n, s in starts.items() if not queue_run.valid_start(plans[n], s))
    if stale:
        raise model.PlanError(f"--from の開始点が今のプランに無い（現在の開始ステップを指定する）: {', '.join(stale)}")
    return [[queue_run.Entry(e.path, e.plan, starts.get(e.plan.name)) for e in stage] for stage in stages]


def _cmd_queue(a: argparse.Namespace) -> int:
    cwd = Path.cwd()
    try:
        stages = _stages(a, cwd)
        qdir = queue_run.queue_dir(stages[0][0].path, a.queue_dir, cwd)
        stable = queue_run.move_to_stable(cwd)
    except model.PlanError as exc:
        return result.emit(result.stopped(TOOL, "invalid", str(exc)))
    except subprocess.CalledProcessError as exc:
        return result.emit(result.stopped(TOOL, "precondition", f"チェックアウトの根を引けない: {exc}"))
    if a.max is not None and a.max < 1:
        return result.emit(result.stopped(TOOL, "invalid", f"--max は 1 以上（入力 {a.max}）"))
    retry = tuple(a.retry) if a.retry is not None else ()
    names = {e.plan.name for stage in stages for e in stage}
    if retry and not a.resume:
        return result.emit(result.stopped(TOOL, "invalid", "--retry は --resume と一緒に渡す"))
    if set(retry) - names:
        return result.emit(result.stopped(TOOL, "invalid", f"--retry のプランがキューに無い: {', '.join(sorted(set(retry) - names))}"))
    outcomes = queue_run.run(stages, qdir, stable, queue_run.QueueOptions(a.resume, a.fresh, a.max, retry))
    return result.emit(queue_run.queue_result(TOOL, outcomes, stages, qdir, a.max))


def _watched(path: Path, state_dir: Optional[str] = None) -> wait_decide.Watched:
    """1 本のプランの回の今を、DBOS を開かずにバックアップと目印から読む。"""
    name = path.stem
    try:
        plan = model.load(path)
    except model.PlanError as exc:
        return wait_decide.Watched(name, STOPPED, "invalid", str(exc))
    sdir = runner.resolve_state_dir(path, state_dir, plan, Path.cwd())
    record = files.read_json(sdir / runner.RUN_FILE)
    if record is None:
        return wait_decide.Watched(plan.name, None)
    run = durable.run_name(record["key"])
    try:
        done = runner.stored_result(sdir, run)
    except internal.InternalError as exc:
        return wait_decide.Watched(plan.name, STOPPED, exc.kind, str(exc))
    if done is not None:
        cause = done.get("cause") if isinstance(done.get("cause"), dict) else {}
        return wait_decide.Watched(plan.name, done["status"], cause.get("kind"), cause.get("detail"), done.get("routes"))
    marker = runner.read_marker(sdir, run)
    if marker is not None:
        # 資料と回答コマンドは、目印に入れた同じ提示の一組から作る（別々に読んだ写しを混ぜない）
        shown = runner.presentation_fields(marker)
        return wait_decide.Watched(plan.name, GATE, routes=runner.presented_routes(marker), shown=shown)
    return wait_decide.Watched(plan.name, None)


class Poll(NamedTuple):
    """待ちの読み直しの時計・待ち方・間隔（秒）。"""

    monotonic: Callable[[], float]
    sleep: Callable[[float], None]
    interval: float


def _poll(read: Callable[[], list[wait_decide.Watched]], timeout: float, again: dict[str, Any], poll: Poll) -> dict[str, Any]:
    """`read` で状態を読み、確定するか `timeout` 秒が過ぎるまで `poll.interval` 秒ごとに読み直して、結果を返す。

    確定の判定を期限の比較より先に行う（期限を過ぎた後の読みでも、確定していれば確定の結果を返す）。
    """
    began = poll.monotonic()
    while True:
        found = read()
        if wait_decide.settled(found):
            return wait_decide.attention(TOOL, found, again)
        waited = poll.monotonic() - began
        if waited >= timeout:
            return wait_decide.timed_out(TOOL, found, waited, again)
        poll.sleep(poll.interval)


def _cmd_wait(a: argparse.Namespace) -> int:
    paths = [Path(p) for p in a.plans]
    if a.state_dir is not None and len(paths) != 1:
        return result.emit(result.stopped(TOOL, "invalid", "--state-dir はプラン 1 本のときだけ渡せる"))
    given = ["--state-dir", a.state_dir] if a.state_dir is not None else []
    again = result.command(TOOL, "wait", *a.plans, *given, "--timeout", str(a.timeout))
    interval = limits.value(WAIT_POLL, "interval")
    poll = Poll(monotonic=time.monotonic, sleep=time.sleep, interval=interval)
    return result.emit(_poll(lambda: [_watched(p, a.state_dir) for p in paths], a.timeout, again, poll))


def _cmd_pending(_: argparse.Namespace) -> int:
    url = _url()
    try:
        found = durable.pending(url if url is not None else _root())
    except durable.StoreStopped as exc:
        return result.emit(exc.stopped(TOOL, kind="path"))
    items = [
        {
            "kind": "run",
            "run": r.run_name,
            "workflow": r.workflow_id,
            "status": r.status,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        }
        for r in found
    ]
    return result.emit(result.result(TOOL, OK, f"待ちを抱えた実行が {len(items)} 件ある", items, {"pending": len(items)}))


def _cmd_check(a: argparse.Namespace) -> int:
    plans, errs = [], []
    for p in a.plans:
        try:
            plans.append(model.load(Path(p)))
        except model.PlanError as exc:
            errs.append({"kind": "violation", "reason": str(exc)})
    if errs:
        return result.emit(result.stopped(TOOL, "invalid", f"プランの誤りが {len(errs)} 件ある", items=errs))
    waves = queue_decide.waves([queue_decide.Queued(p.name, p.touches, p.needs) for p in plans])
    items = [{"kind": "wave", "plans": w} for w in waves]
    return result.emit(
        result.result(TOOL, OK, f"{len(plans)} 本のプランを {len(waves)} 組で流せる", items, {"plans": len(plans), "waves": len(waves)})
    )


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=TOOL, description="プランの実行の回を流す・待つ")
    sub = p.add_subparsers(dest="cmd", required=True)
    nx = sub.add_parser("next", help="回を始めるか続ける")
    nx.add_argument("plan")
    nx.add_argument("--from", dest="start")
    nx.add_argument("--state-dir")
    nx.add_argument("--answer")
    nx.add_argument("--by", help="回答した者（human・conductor・organizer か service:<主体>）。--answer と組で渡す")
    nx.add_argument(runner.WAITING_FLAG, help="回答する待ち（<ステップ>:<待ちの番号>）。返された routes が持つ。今の待ちと違えば記録しない")
    nx.add_argument(runner.PRESENTED_FLAG, help="回答する提示の識別子。返された routes が持つ。今の提示と違えば記録しない")
    nx.add_argument("--set", dest="sets", action="append")
    nx.add_argument("--fresh", action="store_true")
    nx.add_argument(
        "--rerun-stopped",
        action="store_true",
        help="続ける回が停止して終わっていれば、保存した停止の結果を返さずに、同じ開始点から新しい回で流す（ndf plan queue が子へ渡す）",
    )
    nx.set_defaults(fn=_cmd_next)
    qu = sub.add_parser("queue", help="ステップごとにプランを並べて流す")
    qu.add_argument("plans", nargs="+")
    qu.add_argument("--then", action="append", nargs="+")
    qu.add_argument("--from", dest="starts", action="append")
    qu.add_argument("--resume", action="store_true")
    qu.add_argument("--fresh", action="store_true")
    qu.add_argument(
        "--retry",
        action="append",
        help="停止したプランの `name` を指定すると、停止回数をリセットして再実行する。`--resume` と併用し、複数指定するときは `--retry` を繰り返す",
    )
    qu.add_argument("--max", type=int, help="同時に流すプランの本数の上限（無ければ触るファイルの重ならない組の本数まで）")
    qu.add_argument("--queue-dir")
    qu.set_defaults(fn=_cmd_queue)
    wt = sub.add_parser("wait", help="流れている回を見回る")
    wt.add_argument("plans", nargs="+")
    wt.add_argument("--state-dir")
    wt.add_argument("--timeout", type=float, default=wait_default_seconds())
    wt.set_defaults(fn=_cmd_wait)
    pd = sub.add_parser("pending", help="待ちを抱えた実行を並べる")
    pd.set_defaults(fn=_cmd_pending)
    ck = sub.add_parser("check", help="プランの形とキューの組を確かめる")
    ck.add_argument("plans", nargs="+")
    ck.set_defaults(fn=_cmd_check)
    return p


def main(argv: list[str]) -> int:
    try:
        a = _parser().parse_args(argv)
    except SystemExit as exc:
        return causes.exit_code("invalid") if exc.code else exit_codes.code_of("ok")
    return a.fn(a)
