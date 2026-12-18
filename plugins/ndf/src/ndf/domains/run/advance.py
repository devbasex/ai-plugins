"""`ndf run` が Issue を並べて進める所: 進める Issue を選び、前の回の残りを片付け、決めた数まで同時に流して、終わるまで待つ。

引数の読み取りは `cli`、進め終えた結果の組み立ては `outcome`、1 つの Issue の工程は `flow` が持つ。
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from ndf.adapters import git
from ndf.core import places
from ndf.domains.run import children, claims, flow, halt, outcome, queued, quickfix, report, restart, steps, stops
from ndf.domains.run.outside import Outside


def say(text: str) -> str:
    """途中の進みを標準エラーへ 1 行で出し、同じ文を返す。"""
    print(text, file=sys.stderr, flush=True)
    return text


def run_all(
    numbers: list[int],
    concurrency: Optional[int],
    main: Path,
    answer: Optional[tuple[bool, Optional[str]]] = None,
    account: Optional[str] = None,
    from_start: bool = False,
) -> list[flow.Job]:
    """Issue を進める。`answer`（承認か・却下の理由）を渡せば、先にどの Issue にも回答を記録する（待っていなければ `flow.NotWaiting`）。

    `account` は AI を起動するアカウントの明示の名前（`--account`）。`from_start`（`--restart`）なら、作業場所・ブランチ・開いた PR を
    片付けて最初の工程から流す。断る Issue（動いている・PR がマージ済み）は流さずに止まりで返す（`restart`。#6481）。"""
    workflow, folder = flow.load(outcome.WORKFLOW), places.prepare("ndf-run", main)
    outside = make_outside(main, account)
    jobs = [_opened(n, folder, main, outside) for n in dict.fromkeys(numbers)]
    if answer is not None:
        _answer_all(jobs, *answer)
    ready = _stop_previous_children(_refuse_busy(jobs), folder)
    for left in children.sweep_scratch(folder):  # 前の回の子を止めた後に、落ちた回の一時領域を消す
        say(f"落ちた実行の一時領域 {left} を消せない")
    _restart_emergency(ready, folder)
    if from_start:
        ready = _restart_all(ready)
    for job in ready:  # もう一度実行した Issue は、前の --stop の求めと止まりの記録を残さない
        halt.withdraw_request(folder, job.number)
    stops.unset(folder, [j.number for j in ready])
    queued.write(folder, [j.number for j in ready])  # スロットが空くまで始めない Issue も `--status` に待機で出す（#6343）
    pool = ThreadPoolExecutor(max_workers=concurrency or workflow["concurrency"])
    with children.handling_signals():  # SIGTERM・SIGHUP を受けたら、起動した子を止めてから終わる
        _advance_all(pool, ready, main)
    return jobs


def make_outside(main: Path, account: Optional[str] = None) -> Outside:
    """`ndf run` の外の口。`account` は AI を起動するアカウントの明示の名前（`--account`）。"""
    return Outside(main, git.Git(main).remote_repo(), flow.load(outcome.WORKFLOW)["tools"], account)


def _opened(number: int, folder: Path, main: Path, outside: Outside) -> flow.Job:
    """記録を読んだ作業。即時修正の記録（番号は PR の番号）なら、PR を Issue の代わりに読み書きする口を持たせる（#6393）。"""
    job = flow.Job.open(number, folder, main, outside)
    if quickfix.is_fix(job.data):
        job.outside = outside.pulls_as_issues()
    return job


def _answer_all(jobs: Sequence[flow.Job], approved: bool, reason: Optional[str]) -> None:
    """どの Issue にも承認の回答を記録する。却下（`--reject`）なら、承認を待っていない止まった Issue は理由を持って実装の工程へ戻す（#6252）。
    回答も戻しもできない Issue が 1 つでもあれば、どれにも書かずに `flow.NotWaiting`。"""
    rebuilt = [j for j in jobs if not approved and not flow.takes_answer(j) and flow.build_step(j) is not None]
    others = [j for j in jobs if not flow.takes_answer(j) and j not in rebuilt]
    if others:
        raise flow.NotWaiting(f"回答で進む承認を待っていない Issue がある: {', '.join(f'#{j.number}' for j in others)}")
    for job in jobs:
        if job in rebuilt:
            flow.redo_build(job, f"利用者がやり直しを求めた: {reason}")
        else:
            flow.answer(job, approved, reason)


def _skip_this_time(job: flow.Job, reason: str) -> None:
    """この回は進めずに止まりとして返す。記録は進めているプロセスのものなので、保存しない。"""
    job.data = {**job.data, "status": flow.STOPPED, "reason": reason}


def _refuse_busy(jobs: Sequence[flow.Job]) -> list[flow.Job]:
    """別のプロセスが進めている Issue を止まりにし、残りを返す（同じ Issue を 2 つのプロセスで進めない）。"""
    ready = []
    for job in jobs:
        if report.busy_elsewhere(job.data):
            _skip_this_time(job, f"別のプロセス（pid {job.data['pid']}）が進めている")
        else:
            ready.append(job)
    return ready


def _stop_previous_children(jobs: Sequence[flow.Job], folder: Path) -> list[flow.Job]:
    """前の回（kill されて落ちた回を含む）の子の組が残っていれば止める。ほかのマシンの記録が残る Issue は止まりにし、残りを返す。

    止まりは Issue の記録に書かない（落ちた `lost` のまま）ので、止まりの記録に残し、`ndf run --status` と `ndf supervisor` が読む（#6184）。"""
    ready = []
    for job in jobs:
        try:
            stopped = children.stop_recorded(folder, job.number)
        except children.Refused as exc:
            _skip_this_time(job, str(exc))
            stops.write(folder, [job.number], stops.foreign_child_note(exc.host), str(exc))
            continue
        if stopped:
            job.say(f"前の回の子のプロセスの組 {', '.join(map(str, stopped))} が残っていたので止めた")
        ready.append(job)
    return ready


def _restart_emergency(jobs: Sequence[flow.Job], folder: Path) -> None:
    """緊急停止（`--stop --now`）で止めた Issue を、止めた工程の頭からやり直す記録にする（#6425）。止まりの記録は呼び手が消す。"""
    notes = stops.read(folder, [j.number for j in jobs])
    for job in jobs:
        note = notes.get(job.number)
        if note is not None and note["kind"] == stops.EMERGENCY:
            flow.after_emergency(job, note)
            job.say(f"緊急停止で止めた工程 {job.data['step']} の頭からやり直す")


def _restart_all(jobs: Sequence[flow.Job]) -> list[flow.Job]:
    """最初からやり直す Issue を片付けて記録を始めからに戻し、残りを返す。断る Issue は理由を持った止まりにする（記録は変えない）。"""
    ready = []
    for job in jobs:
        refused = restart.refused_reason(job)
        if refused is not None:
            _skip_this_time(job, refused)
            job.say(f"止まった: {refused}")
            continue
        restart.start_over(job)
        ready.append(job)
    return ready


def _claim_and_run(job: flow.Job, main: Path) -> None:
    """Issue 1 件を進める。ロックは流し始めるときに掛け、終わったらすぐ外す（順番を待つ Issue には掛けない。#5994）。"""
    outside = job.outside
    queued.dequeue(job.folder, [job.number])  # 流し始めたので待機から外す
    claims.reopen_finished(job, outside)
    if job.data.get("status") != flow.DONE and claims.lock_all([job], main, outside):
        return
    claims.redo_if_edited(job, outside)
    try:
        flow.run(job, steps.choose_mode, quickfix.actions_of(job))
    finally:
        claims.unlock_finished([job], outside)


def _advance_all(pool: ThreadPoolExecutor, jobs: list[flow.Job], main: Path) -> None:
    """止まっていない Issue を並べて進め、すべて終わるまで待つ。Ctrl+C なら起動した子を止め、始めていない Issue へ進まない。

    途中で終わっても、始めなかった Issue を待機のまま残さない。"""
    try:
        futures = [pool.submit(_claim_and_run, job, main) for job in jobs]
        for future in futures:
            future.result()
    except KeyboardInterrupt:  # Ctrl+C は新しい組で動く子に届かないので、止めてから伝える
        children.stop_live()
        raise
    finally:
        pool.shutdown(cancel_futures=True)  # Ctrl+C なら、始めていない Issue へ進まない
        for job in jobs:
            queued.dequeue(job.folder, [job.number])
