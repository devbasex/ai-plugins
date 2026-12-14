"""`ndf run` が進める Issue にマシン間のロック（`lock`）を掛け、終わったら外す（#5926）。

保存先に届かない・ラベルや本文を書けないといった失敗では Issue の作業を止めず、知らせて進める。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from ndf.adapters import git
from ndf.domains.run import flow, lock
from ndf.domains.run.outside import Outside


def _say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def lock_all(jobs: list[flow.Job], main: Path, outside: Outside) -> set[int]:
    """工程を始める Issue にマシン間のロックを掛け（`lock`）、進めない Issue の番号を返す（#5926）。

    他のマシンが流している Issue は止まりにする。ロックを取った後に Issue を読み直し、別のマシンが流し終えるなどして閉じていれば、
    ロックを外して流さない（#5979）。このマシンの PR がマージされて閉じた Issue は、残りの工程（片付け）へ進める。

    期限の切れたロックは取り直し、取り直したことを Issue の本文に書く。保存先に届かなければ、ロックを掛けずに進めて知らせる。"""
    refused: set[int] = set()
    try:
        repo_git = git.Git(main)
        remote = repo_git.remote()
    except git.GitError as exc:
        _say(f"ロックの保存先が分からないので、ロックを掛けずに進める: {exc}")
        return refused
    who = lock.machine()
    for job in jobs:
        try:
            got = lock.take_lock(repo_git, remote, job.number, who)
        except (lock.LockError, git.GitError) as exc:
            job.say(f"ロックを掛けられないので、ロックを掛けずに進める: {exc}")
            continue
        if got.lock is None:
            holder = got.holder
            reason = f"他のマシン {holder.machine} が流している（ロックの期限 {holder.expires}）" if holder else "他のマシンが流している"
            job.data = {**job.data, "status": flow.STOPPED, "reason": reason}
            job.say(f"止まった: {reason}")
            refused.add(job.number)
            continue
        job.held = lock.Held(repo_git, remote, got.lock)
        closed = _is_closed(job, outside)
        if closed and not _own_pull_merged(job, outside):
            _release_lock(job, outside, marked="status" in job.data)  # 初めて流す Issue には、まだラベルを付けていない
            flow.skip_closed(job)
            refused.add(job.number)
            continue
        if not closed:
            _best_effort(job, "ラベルを付けられない", lambda n=job.number: outside.mark_running(n, who, True))
        if got.took_over is not None:
            old = got.took_over
            job.data = {**job.data, "took_over": {"machine": old.machine, "at": old.at, "expires": old.expires}}
            job.say(f"期限の切れた {old.machine} のロックを取り直した")
            _best_effort(
                job, "取り直したことを本文に書けない", lambda n=job.number, o=old: outside.append_to_issue(n, lock.took_over_text(o, who))
            )
    return refused


def unlock_finished(jobs: list[flow.Job], outside: Outside) -> None:
    """終わった（done・partial）Issue のロックを外す。止まった Issue は掛けたままにする（同じマシンで続ける）。"""
    for job in jobs:
        if job.data.get("status") == flow.DONE:
            _release_lock(job, outside)


def _release_lock(job: flow.Job, outside: Outside, marked: bool = True) -> None:
    """掛けているロックを外す。`marked` なら補助のラベルも外す。"""
    held = job.held
    if held is None:
        return
    try:
        lock.unlock(held.g, held.remote, held.lock)
    except git.GitError as exc:
        job.say(f"ロックを外せない（期限で外れる）: {exc}")
    job.held = None
    if marked:
        _best_effort(job, "ラベルを外せない", lambda: outside.mark_running(job.number, held.lock.machine, False))


def _is_closed(job: flow.Job, outside: Outside) -> bool:
    """Issue が閉じているか。読めなければ開いているとみなして進める。"""
    try:
        return outside.issue_closed(job.number)
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、Issue の作業は止めずに知らせる
        job.say(f"Issue の状態を読めないので、開いているとみなして進める: {exc}")
        return False


def _own_pull_merged(job: flow.Job, outside: Outside) -> bool:
    """このマシンの記録の PR がマージされているか。読めなければ偽（閉じた Issue は流さない）。"""
    if not job.data.get("pr"):
        return False
    try:
        return outside.pull_merged(job.data["pr"])
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、閉じた Issue は流さない側に倒す
        job.say(f"PR #{job.data['pr']} の状態を読めない: {exc}")
        return False


def _best_effort(job: flow.Job, what: str, call: Any) -> None:
    try:
        call()
    except Exception as exc:  # noqa: BLE001 外部コマンド: 補助のラベル・本文の追記の失敗では止めない
        job.say(f"{what}: {exc}")
