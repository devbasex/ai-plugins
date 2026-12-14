"""このマシンが持つ Issue のロックを、延ばすか外す: 計画が持つ Issue のロックは延ばし、閉じた Issue のロックは外す（#5994）。

1 件の失敗は知らせて、残りのロックを続ける（1 件の失敗で、ほかのロックの期限を切らさない）。
"""

from __future__ import annotations

import sys
from collections.abc import Collection, Mapping
from dataclasses import replace

from ndf.adapters import git, github
from ndf.domains.run import issues, lock


def tend_locks(
    repo_git: git.Git, hub: github.GitHub, remote: str, own: Mapping[int, lock.Lock], renewed: Collection[int], active: Collection[int]
) -> None:
    """`own`（このマシンのロック）のうち、閉じた Issue のものを外し、`renewed` の Issue のものを延ばす。

    `active`（今動いている `ndf run`）の Issue は、自分の PR のマージで閉じて片付けの途中のことがあるので、閉じていても外さない。
    動いていない Issue のマージの順番の押さえは、ほかのマシンが待ち続けないように消す（#6083）。"""
    for number, held in own.items():
        try:
            if number not in active and _is_closed(hub, number):
                _drop_lock(repo_git, hub, remote, held)
            elif number in renewed:
                lock.renew(repo_git, remote, held if number in active else replace(held, turn=None))
        except git.GitError as exc:
            print(f"#{number} のロックを延ばせない・外せない: {exc}", file=sys.stderr, flush=True)


def _is_closed(hub: github.GitHub, number: int) -> bool:
    """Issue が閉じているか。読めなければ開いているとみなす（止まった Issue のロックを失わない）。"""
    try:
        return issues.is_closed(hub, number)
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、ロックを延ばして次の周で読み直す
        print(f"#{number} の状態を読めないので、開いているとみなす: {exc}", file=sys.stderr, flush=True)
        return False


def _drop_lock(repo_git: git.Git, hub: github.GitHub, remote: str, held: lock.Lock) -> None:
    if not lock.unlock(repo_git, remote, held):
        return  # 外せなければ次の周でやり直す
    print(f"#{held.number} は閉じているのでロックを外した", file=sys.stderr, flush=True)
    try:
        lock.mark_issue(hub, held.number, held.machine, False)
    except Exception as exc:  # noqa: BLE001 外部コマンド: ラベルは補助なので、外せなくても続ける
        print(f"#{held.number} のラベルを外せない: {exc}", file=sys.stderr, flush=True)
