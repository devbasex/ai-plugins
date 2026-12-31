"""この計画が持つ Issue のロックを、延ばすか外す: `ndf run` が動いている Issue のロックは延ばし、閉じた Issue のロックは外す（#5994）。

運用の Issue は `ndf run` が動かないので、オーガナイザーへ渡すときにこの計画が受け持ってロックを取り、渡している間だけ延ばす（`LockOps`。#7175）。
止まった・人の回答を待つ・並べただけの Issue のロックは延ばさず、期限で外れるのに任せる。流していない Issue を、空きのある別のマシンから塞がない（#6127）。

1 件の失敗は知らせて、残りのロックを続ける（1 件の失敗で、ほかのロックの期限を切らさない）。
"""

from __future__ import annotations

import sys
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf.adapters import git
from ndf.domains.queue import run_progress
from ndf.domains.queue.shape import HANDED, handed_issues
from ndf.domains.run import flow, lock, order, owners, plan_identity
from ndf.domains.run.outside import Outside
from ndf.domains.run.trackers import Tracker


class Reader(Protocol):
    """マシン間のロックを読む外の口（`LockOps`）。"""

    def locks(self, main: str, handed: Sequence[int] = ()) -> dict[int, lock.Lock]: ...


class LockOps:
    """外の口（`world.World`）のうち、マシン間のロックを読み書きする口。`World` が継ぐ。"""

    def locks(self: Any, main: str, handed: Sequence[int] = ()) -> dict[int, lock.Lock]:
        """ほかの計画が流している Issue → そのロック。この計画が受け持つ Issue のロックは、`ndf run` が動いて進んでいる Issue と、オーガナイザーへ
        渡している運用の Issue（`handed`）のものだけを延ばし、閉じた Issue と渡すのをやめた Issue のものを外す。
        記録が長く変わらないもの（`run_progress.stalled_reason`）は延ばさない。
        この周に受け持ちと一緒に読んだ記録（`owned.OwnerOps`）があれば、読み直さない。"""
        repo_git, me = self._git(main), plan_identity.current(Path(main))
        remote = repo_git.remote()
        book = self._books[main] if main in self._books else owners.read_owners(repo_git, remote)
        found = book.locks
        others = {n for n, owner in book.owners.items() if owner.plan != me.id}
        own = {n: held for n, held in found.items() if held.held_by(me.machine, me.id) and n not in others}
        if own:
            tend_locks(repo_git, self._issues(main), remote, own, {**{n: {} for n in own if n in handed}, **self._active_rows(main, own)})
        for number in (n for n in handed if n not in found):  # 計画が止まっている間に、別のマシンが取り直して外した
            _take_handed(repo_git, remote, number, me)
        return lock.running_elsewhere(found, me.machine, plan=me.id)

    def _active_rows(self: Any, main: str, own: Collection[int]) -> dict[int, Mapping[str, Any]]:
        """`own` のうち、`ndf run` が動いて進んでいる Issue → 進み具合の行（記録がまだ無ければ空）。"""
        rows = self._rows(main, list(own))
        states = run_progress.read_states(rows, list(own), **self._watch(main))
        return {n: next((r for r in rows if int(r["name"][1:]) == n), {}) for n in own if states[n][0] == flow.RUNNING}

    def lock_operation(self: Any, main: str, number: int) -> bool:
        """運用の Issue `number` をオーガナイザーへ渡す前に、ロックを取る。取れなければ偽。
        ロックの工程に `handed` と書き、渡すのをやめたロックを見分けて外せるようにする（`tend_locks`）。"""
        repo_git = self._git(main)
        return _take_handed(repo_git, repo_git.remote(), number, plan_identity.current(Path(main)))


def locked_rows(world: Reader, main: str, entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """計画の `locked` の行: ほかの計画が流している Issue。読むついでに、この計画のロックを延ばすか外す（`LockOps.locks`）。"""
    others = sorted(world.locks(main, handed_issues(entry)).items())
    return [{"issue": n, "machine": lk.machine, "step": lk.step, "progressed_at": lk.progressed_at} for n, lk in others]


def _take_handed(repo_git: git.Git, remote: str, number: int, me: plan_identity.Plan) -> bool:
    """渡す運用の Issue を受け持ち、ロックを取る。別の計画が受け持っているか、保存先に届かなければ、知らせて偽。"""
    try:
        if not owners.claim_issue(repo_git, remote, number, me).mine:
            return False
        got = lock.take_lock(repo_git, remote, number, me.machine, mark=lock.Mark(HANDED, me.id))
    except (git.GitError, lock.LockError) as exc:
        print(f"運用の Issue #{number} のロックを取れない: {exc}", file=sys.stderr, flush=True)
        return False
    return got.lock is not None


def tend_locks(
    repo_git: git.Git, issues: Tracker, remote: str, own: Mapping[int, lock.Lock], active: Mapping[int, Mapping[str, Any]]
) -> None:
    """`own`（このマシンのロック）のうち、`active`（今動いている `ndf run` の Issue → 進み具合の行。記録がまだ無いものと、渡している運用の Issue は空）のものだけを延ばし、
    今の工程と最後に進んだ時刻を書く。

    動いている Issue は、自分の PR のマージで閉じて片付けの途中のことがあるので、閉じていても外さない。
    渡すのをやめた運用の Issue（後回し・済み・ラベルが外れた・計画から外した）のロックは、期限を待たずに外す（#7175）。
    動いていない Issue のマージの順番の押さえは、ほかのマシンが待ち続けないように、期限を延ばさずに消す（#6083）。"""
    for number, held in own.items():
        try:
            if number in active:
                lock.renew(repo_git, remote, _with_progress(held, active[number]))
            elif held.step == HANDED:
                lock.unlock(repo_git, remote, held)  # 外せなければ次の周でやり直す
            elif is_issue_closed(issues, number):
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
    job.held = lock.Held(repo_git, remote, found[number], job.name) if number in found else None
    return order.move_first(job)


def _with_progress(held: lock.Lock, row: Mapping[str, Any]) -> lock.Lock:
    """記録の進み具合を写したロック。記録にまだ無ければロックの値のまま。"""
    return replace(held, step=row.get("step") or held.step, progressed_at=row.get("updated_at") or held.progressed_at)


def is_issue_closed(issues: Tracker, number: int) -> bool:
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
