"""流れている Issue のロックを持ち続ける・接続が戻るのを待つ・待つ間に止める求めを読む（`flow` が工程の境目と工程の中で使う）。

- 工程の境目（`keep_lock`）: ロックを延ばす。取り直されていれば止まり、管理先に接続できなければ戻るまで待つ（#5926・#7457・#7640）
- 工程の中（`record_progress`・`recheck_lock`）: 動きがあれば待たずに延ばし、外へ書く前に期限を確かめる（#6211・#7019）
- 接続の切れ（`wait_back`）: 相手への接続が戻るまで待つ（#7640）
- 上限と一時の失敗（`rest_unreadable`）: 管理先を読み直すまで、ロックを延ばしながら待つ（#7855）
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Optional, Protocol

from ndf.adapters.git import GitError
from ndf.contracts import limits
from ndf.domains.run import halt, lock, outage, pulse, record
from ndf.domains.run.ai import Failed


class LockedJob(record.Job, Protocol):
    """ロックを持って進める作業（`flow.Job`）。`held` は掛けているロック（無ければ None）、`lock_lost` は別のマシンに取り直されたか。"""

    main: Path
    held: Optional[lock.Held]
    lock_lost: bool

    @property
    def name(self) -> str: ...

    def say(self, text: str) -> None: ...


def check_halt(job: LockedJob) -> None:
    """外から止める求め（`ndf run --stop`）があれば `halt.Halted` を上げる。"""
    if halt.requested(job.folder, job.number):
        raise halt.Halted()


def record_progress(job: LockedJob) -> None:
    """工程の中で動きがあった。記録の最後に変わった時刻を進め、ロックを延ばす（#6211）。

    記録の DB の混雑（`record.write_event`）・期限の中のロックの一時の失敗では工程を止めず、待たずに、次の動きで書き直す。"""
    try:
        job.save()
        _extend_held(job, None)
    except GitError as exc:
        job.say(f"工程の進みを記録できない（次の動きで書き直す）: {exc}")


def recheck_lock(job: LockedJob) -> None:
    """工程の中で外へ書く直前。長く止まって（コンテナの一時停止・PC のスリープ）ロックの期限が過ぎていれば、延ばして確かめ直す（#7019）。

    別のマシンに取り直されていれば `Failed` を上げ、その書き込みを打たせない。工程がその失敗を受け流しても、後の書き込みも止める。"""
    if job.lock_lost or (job.held is not None and job.held.lapsed()):
        keep_lock(job)


def keep_lock(job: LockedJob) -> None:
    """ロックの期限を延ばし、これから行う工程を書く。別のマシンに取り直されていれば、新しい工程を始めずに止まる。
    管理先に接続できなければ、戻るまで待って確かめ直す（#7640）。ほかの一時の失敗なら期限が切れるまでやり直して待つ（#7457）。
    それでも延ばせないか、一時の失敗でなければ、期限の後に別のマシンが同じ Issue を流さないよう、新しい工程を始めずに理由を添えて止まる。"""
    while True:
        try:
            return _extend_held(job, lambda seconds: _nap(job, seconds))
        except Failed as failed:
            place = outage.lost_place(failed)
            if place is None:
                raise
            wait_back(job, place, failed.reason)


def wait_back(job: LockedJob, place: str, reason: str) -> None:
    """接続できない相手 `place` が戻るまで待つ（#7640）。上限の時間は無く、止める求めがあれば `halt.Halted`。

    AI の API だけが切れているなら、待つ間もロックを延ばす。管理先が切れている間は延ばせないので、戻った後に呼び手が `keep_lock` で
    確かめ直す。待つ間は記録を書かない。書いた回数が回ごとに変わると、落ちた実行の回復で工程の呼び出しの順がずれる。"""
    job.say(f"{outage.lost_text(place)}: {reason}")

    def rest(seconds: float) -> None:
        rest_or_halt(job, seconds)
        if place == outage.AI:
            pulse.seen(time.monotonic())

    with outage.noted(job.folder, job.number, place), pulse.watch_step(lambda: _extend_held(job, None)):
        outage.wait_connected(lambda: outage.is_connected(place, job.main), rest)
    job.say(f"{outage.LABELS[place]}への接続が戻ったので続ける")


def rest_unreadable(job: LockedJob, seconds: float) -> None:
    """管理先が上限か一時の失敗で読めない間、`seconds` 秒待つ（#7855）。止める求めがあれば `halt.Halted`。

    着手の前でも工程の中でも呼べるよう、待っているマーカーを置き、自分で見張りを置いてロックを延ばす。"""
    step = limits.value(outage.LIMIT, "interval")
    with outage.noted(job.folder, job.number, outage.UNREADABLE), pulse.watch_step(lambda: record_progress(job)):
        left = seconds
        while left > 0:
            rest_or_halt(job, min(left, step))
            left -= step
            pulse.seen(left)


def _nap(job: LockedJob, seconds: float) -> None:
    """ロックを延ばし直すまで待つ。待つ間も止める求めを読み、止まりとみなされないよう記録の時刻を進める。"""
    job.save()
    rest_or_halt(job, seconds)


def rest_or_halt(job: LockedJob, seconds: float) -> None:
    """`seconds` 秒待つ。待つ間に止める求めがあれば、すぐに `halt.Halted`。"""
    halt.wait_until(lambda: halt.requested(job.folder, job.number), time.monotonic() + seconds)
    check_halt(job)


def _extend_held(job: LockedJob, nap: Optional[Callable[[float], None]]) -> None:
    """`keep_lock` の中身。`nap` が None なら待たず、期限の中の一時の失敗と接続の切れは知らせるだけで返る。"""
    lost = f"{job.name} のロックを別のマシンが取り直した（期限が切れていた）。そのマシンが続きを流す"
    if job.lock_lost:
        raise Failed(lost)
    if job.held is None:
        return
    try:
        kept = job.held.keep(job.data.get("step"), nap, lambda exc: lock.is_passing_failure(exc) and outage.lost_place(exc) is None)
    except (lock.LockError, GitError) as exc:
        # 接続の切れなら、期限が過ぎても工程を捨てない。外へ書く前と次の工程の前に確かめ直す（#7640）
        if nap is None and (outage.lost_place(exc) or (lock.is_passing_failure(exc) and not job.held.lapsed())):
            job.say(f"ロックを延ばせない（期限 {job.held.lock.expires}。次の動きで延ばし直す）: {exc}")
            return
        raise Failed(f"{job.name} のロックを延ばせないので進めない: {exc}") from exc
    if not kept:
        job.held, job.lock_lost = None, True
        raise Failed(lost)
