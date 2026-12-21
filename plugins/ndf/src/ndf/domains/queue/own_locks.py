"""このマシンが持つ Issue のロックを、延ばすか外す: `ndf run` が動いている Issue のロックは延ばし、閉じた Issue のロックは外す（#5994）。

止まった・人の回答を待つ・並べただけの Issue のロックは延ばさず、期限で外れるのに任せる。流していない Issue を、空きのある別のマシンから塞がない（#6127）。

1 件の失敗は知らせて、残りのロックを続ける（1 件の失敗で、ほかのロックの期限を切らさない）。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git
from ndf.domains.run import flow, lock, order
from ndf.domains.run.outside import Outside
from ndf.domains.run.trackers import Tracker


def tend_locks(
    repo_git: git.Git, issues: Tracker, remote: str, own: Mapping[int, lock.Lock], active: Mapping[int, Mapping[str, Any]]
) -> None:
    """`own`（このマシンのロック）のうち、`active`（今動いている `ndf run` の Issue → 進み具合の行。記録がまだ無ければ空）のものだけを延ばし、
    今の工程と最後に進んだ時刻を書く。

    動いている Issue は、自分の PR のマージで閉じて片付けの途中のことがあるので、閉じていても外さない。
    動いていない Issue のマージの順番の押さえは、ほかのマシンが待ち続けないように、期限を延ばさずに消す（#6083）。"""
    for number, held in own.items():
        try:
            if number in active:
                lock.renew(repo_git, remote, _with_progress(held, active[number]))
            elif _is_closed(issues, number):
                _drop_lock(repo_git, issues, remote, held)
            elif held.turn is not None:
                lock.clear_turn(repo_git, remote, held)
        except (git.GitError, lock.LockError) as exc:
            print(f"#{number} のロックを延ばせない・外せない: {exc}", file=sys.stderr, flush=True)


def move_issue_first(repo_git: git.Git, folder: Path, main: Path, number: int) -> Optional[str]:
    """Issue `number` をマージの列の先頭へ移す。移せなければ理由（`order.move_first`。ほかのマシンの押さえはロックから読む。#6790）。"""
    remote = repo_git.remote()
    found = lock.read_locks(repo_git, remote)
    job = flow.Job.open(number, folder, main, Outside(main, repo_git.remote_repo(), ""))
    job.held = lock.Held(repo_git, remote, found[number]) if number in found else None
    return order.move_first(job)


def _with_progress(held: lock.Lock, row: Mapping[str, Any]) -> lock.Lock:
    """記録の進み具合を写したロック。記録にまだ無ければロックの値のまま。"""
    return replace(held, step=row.get("step") or held.step, progressed_at=row.get("updated_at") or held.progressed_at)


def _is_closed(issues: Tracker, number: int) -> bool:
    """Issue が閉じているか。読めなければ開いているとみなす（開いている Issue のロックを、期限より前に外さない）。"""
    try:
        return issues.is_closed(number)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 管理先のどの失敗でも、ロックを残して次の周で読み直す
        print(f"#{number} の状態を読めないので、開いているとみなす: {exc}", file=sys.stderr, flush=True)
        return False


def _drop_lock(repo_git: git.Git, issues: Tracker, remote: str, held: lock.Lock) -> None:
    if not lock.unlock(repo_git, remote, held):
        return  # 外せなければ次の周でやり直す
    print(f"#{held.number} は閉じているのでロックを外した", file=sys.stderr, flush=True)
    try:
        issues.mark_running(held.number, held.machine, False)
    except Exception as exc:  # noqa: BLE001 外部コマンド: ラベルは補助なので、外せなくても続ける
        print(f"#{held.number} のラベルを外せない: {exc}", file=sys.stderr, flush=True)
