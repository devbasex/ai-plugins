"""`start_new_session` で起動したプロセスの組を止める（#3394 の 3394-9）。

テストのスロット（`testing/`）と外部との接続（`adapters/`）の両方が読む下の層で、どちらも import しない。
猶予の秒と終わりを見る間隔は `contracts/limits/` の方針（既定 `procs.stop-tree`）から読む。
"""

from __future__ import annotations

import logging
import os
import select
import signal
import subprocess
import time
from collections.abc import Callable
from typing import Optional

import psutil
from ndf.contracts import limits

log = logging.getLogger(__name__)

STOP_TREE = "procs.stop-tree"


class MeasuredPopen(subprocess.Popen):
    """使った CPU の秒を測る `Popen`。終わった子と、子が終わりを待った子孫の分を `cpu_seconds` に入れる（回収する前と、測れないときは None）。

    `getrusage` の子の合計は、同時に動くほかの子の分も足すので使わない。
    """

    cpu_seconds: float | None = None

    def _try_wait(self, wait_flags: int) -> tuple[int, int]:
        """`wait`・`communicate` が子を回収する所（CPython の `Popen` の内側の関数）。この関数を呼ばないバージョンでも、値が測れないだけで動く。"""
        try:
            pid, status, usage = os.wait4(self.pid, wait_flags)
        except ChildProcessError:  # ほかで回収された子は、元の関数と同じく終了コード 0 とみなす
            return self.pid, 0
        if pid == self.pid:
            self.cpu_seconds = round(usage.ru_utime + usage.ru_stime, 1)
        return pid, status


def read_status(fd: int, seconds: float) -> Optional[bytes]:
    """関所の起動の知らせを EOF まで読む。何も読まずに EOF なら b""（claude になった）、待ち切れたら None。"""
    deadline, got = time.monotonic() + seconds, b""
    while True:
        ready, _, _ = select.select([fd], [], [], max(deadline - time.monotonic(), 0.0))
        if not ready:
            return None
        data = os.read(fd, 64)
        if not data:
            return got
        got += data


def alive(proc: subprocess.Popen, pgid: int) -> bool:
    """組 `pgid` に生きた成員が残るか。直接の子は先に回収し、終わった子（ゾンビ）を成員に数えない。"""
    proc.poll()
    return group_alive(pgid)


def group_alive(pgid: int) -> bool:
    """組 `pgid` に成員が残るか（自分の子でない組にも使う。回収されていない終わった成員も数える）。"""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:  # noqa: NDF401 外部コマンド: 組の成員が残っていない
        return False
    except PermissionError:  # noqa: NDF401 外部コマンド: 送る権限の無い成員が残っている（生きている）
        return True
    return True


def tree_cpu_seconds(pid: int) -> float:
    """プロセス `pid` と子孫が使った CPU 時間の合計の秒（回収した子の分を含む）。読む間に終わったものは数えない。"""
    try:
        top = psutil.Process(pid)
        tree = [top, *top.children(recursive=True)]
    except psutil.Error:  # noqa: NDF401 外部コマンド: 読む前に終わった
        return 0.0
    total = 0.0
    for proc in tree:
        try:
            used = proc.cpu_times()
        except psutil.Error:  # noqa: S112 外部コマンド: 読む間に終わった
            continue
        total += used.user + used.system + used.children_user + used.children_system
    return total


def signal_group(pgid: int, sig: int) -> None:
    """組 `pgid` へ `sig` を送る。組が既に終わっていれば何もしない。"""
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:  # noqa: S110 外部コマンド: 組が既に終わっていれば送る先が無い
        pass


def stop_group(proc: subprocess.Popen, *, grace_key: str = STOP_TREE, send_first: bool = True) -> None:
    """組を SIGTERM から猶予の後の SIGKILL まで 1 つの手順で止める。

    組が自分と同じなら、組でなく `proc` へだけ送る。`send_first` が偽なら SIGTERM を送らずに猶予から始める
    （シグナルを組へ転送した後に呼ぶ形。先頭が回収された後でも、組の番号＝先頭の pid で残りを見る）。
    猶予の間に終わったかは組全体で見る（SIGTERM を無視する子孫が残れば SIGKILL を送る）。
    猶予の間に中断（2 度目の Ctrl+C など）が届いても後始末を抜けず、待たずに SIGKILL を送って直接の子を回収してから伝える
    （SIGTERM で終わらない子を残さない。#5215 の PR 5235 の r3-1）。
    """
    grace, interval = _grace(grace_key)
    pgid = _target_group(proc, send_first)
    if pgid is None:
        return
    own_group = pgid == os.getpgrp()

    def send(sig: int) -> None:
        if not own_group:
            signal_group(pgid, sig)
            return
        try:
            proc.send_signal(sig)
        except ProcessLookupError:  # noqa: S110 外部コマンド: 子が既に終わっていれば送る先が無い
            pass

    def remaining_members() -> bool:
        return proc.poll() is None if own_group else alive(proc, pgid)

    if send_first:
        send(signal.SIGTERM)
    try:
        killed = _wait_or_kill(pgid, remaining_members, send, grace, interval)
    except BaseException:  # 猶予の間の中断: 残りを待たずに止めて回収してから、同じ中断を伝える
        send(signal.SIGKILL)
        _reap(proc, grace)
        raise
    if killed:
        _reap(proc, grace)


def stop_detached_group(pgid: int, *, grace_key: str = STOP_TREE) -> None:
    """自分の子でない組（前の回の親が落ちて残した組）を、`stop_group` と同じ SIGTERM から SIGKILL までの手順で止める。

    先頭は自分の子でないので回収しない（回収は引き取った親が行う）。組が既に終わっていれば何もしない。
    """
    if not group_alive(pgid):
        return
    signal_group(pgid, signal.SIGTERM)
    grace, interval = _grace(grace_key)
    _wait_or_kill(
        pgid,
        lambda: group_alive(pgid),
        lambda sig: signal_group(pgid, sig),
        grace,
        interval,
    )


def stop_process_tree(pid: int, grace: float) -> list[int]:
    """自分の子でないプロセス `pid` と、その子孫（新しい組で起動した子の組を含む）を止め、止めたプロセスの番号を返す（#6425）。

    `pid` へ SIGTERM を送り、猶予 `grace` の秒の間にプロセスと子孫が終わらなければ、残りと子孫が先頭の組へ SIGKILL を送る。
    `pid` の組（tmux の中の繰り返しのシェルと同じことがある）へは送らない。プロセスが無ければ何もせず空を返す。
    """
    try:
        top = psutil.Process(pid)
        tree = [top, *top.children(recursive=True)]
    except psutil.Error:  # 外部コマンド: 読む前に終わった
        return []
    leaders = [p.pid for p in tree[1:] if _leads_group(p.pid)]
    signal_process(pid, signal.SIGTERM)
    left = _kill_unfinished(tree, grace)
    for leader in leaders:
        signal_group(leader, signal.SIGKILL)
    _wait_processes(left, grace)
    return [p.pid for p in tree]


def stop_processes(procs: list[psutil.Process]) -> None:
    """自分の子でないプロセス `procs` を、組を見ずに 1 つずつ、SIGTERM から猶予の後の SIGKILL までの手順で止める（#7213）。"""
    grace, _ = _grace(STOP_TREE)
    for proc in procs:
        signal_process(proc.pid, signal.SIGTERM)
    _wait_processes(_kill_unfinished(procs, grace), grace)


def _kill_unfinished(procs: list[psutil.Process], grace: float) -> list[psutil.Process]:
    """`procs` のうち猶予 `grace` の秒の間に終わらないものへ SIGKILL を送り、送ったものを返す。"""
    left = _wait_processes(procs, grace)
    if left:
        log.warning("猶予の間に終わらないプロセスへ SIGKILL を送る", extra={"pids": [p.pid for p in left], "grace_seconds": grace})
    for proc in left:
        signal_process(proc.pid, signal.SIGKILL)
    return left


def _wait_processes(procs: list[psutil.Process], grace: float) -> list[psutil.Process]:
    """`procs` が終わるのを猶予 `grace` の秒まで待ち、残ったものを返す。

    待つ間に終わったプロセスの番号が別のプロセスのスレッドに使い回されると、`pidfd_open` が `OSError`（EINVAL）を投げる（#7082）。
    まとめての待ちが投げたら、同じ期限の中で 1 つずつ待ち直す。待てないものは、元のプロセスの状態を期限まで間隔ごとに見て、
    生きているときだけ残りに数える（番号を使い回した別のプロセスへ SIGKILL を送らず、終わる前に戻らない）。
    """
    deadline = time.monotonic() + grace
    try:
        return psutil.wait_procs(procs, timeout=grace)[1]
    except OSError as exc:  # 外部コマンド: 待てないプロセスが混じる。1 つずつ待ち直す
        log.warning("プロセスの終わりをまとめて待てないので 1 つずつ待つ", extra={"pids": [p.pid for p in procs], "error": str(exc)})
    left: list[psutil.Process] = []
    for proc in procs:
        try:
            left += psutil.wait_procs([proc], timeout=max(deadline - time.monotonic(), 0.0))[1]
        except OSError:  # 外部コマンド: このプロセスだけ待てない
            if not _ends_by(proc, deadline):
                left.append(proc)
    return left


def _ends_by(proc: psutil.Process, deadline: float) -> bool:
    """終わりを待てない `proc` の状態を `deadline` まで間隔ごとに見て、終わったか（回収されていないものも終わりに数える）を返す。"""
    _, interval = _grace(STOP_TREE)
    while _original_running(proc):
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        time.sleep(min(interval, left))
    return True


def _original_running(proc: psutil.Process) -> bool:
    """`proc` が元のプロセスのまま動いているか。番号が使い回されたか、終わっていれば偽。"""
    try:
        return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:  # noqa: NDF401 外部コマンド: 見る間に終わった
        return False


def signal_process(pid: int, sig: int) -> None:
    """プロセス `pid` へだけ `sig` を送る。既に終わっていれば何もしない。"""
    try:
        os.kill(pid, sig)
    except ProcessLookupError:  # noqa: S110 外部コマンド: 既に終わっていれば送る先が無い
        pass


def _leads_group(pid: int) -> bool:
    """プロセス `pid` が自分の組の先頭か（新しいセッションで起動した子）。終わっていれば偽。"""
    try:
        return os.getpgid(pid) == pid
    except ProcessLookupError:  # noqa: NDF401 外部コマンド: 既に終わった
        return False


def _grace(grace_key: str) -> tuple[float, float]:
    """上限の表の `grace_key` の猶予の秒と、終わったかを見る間隔。"""
    return limits.seconds(grace_key), limits.value(grace_key, "interval")


def _wait_or_kill(pgid: int, remaining: Callable[[], bool], send: Callable[[int], None], grace: float, interval: float) -> bool:
    """猶予の間 `remaining` が偽になるのを待ち、残れば SIGKILL を送る。SIGKILL を送ったかを返す。"""
    deadline = time.monotonic() + grace
    while remaining():
        left = deadline - time.monotonic()
        if left <= 0:
            log.warning("猶予の間に終わらないプロセスの組へ SIGKILL を送る", extra={"pgid": pgid, "grace_seconds": grace})
            send(signal.SIGKILL)
            return True
        time.sleep(min(interval, left))
    return False


def _target_group(proc: subprocess.Popen, send_first: bool) -> int | None:
    """止める組の番号。`send_first` なら `proc` の今の組、偽なら組の番号＝先頭の pid。

    先頭が終わって回収された後でも、組に子孫が残れば組の番号＝先頭の pid で止める（CLI が自力で終えて
    子孫だけが残る形）。組全体が終わっていれば回収して None。
    """
    if not send_first:
        return proc.pid
    try:
        return os.getpgid(proc.pid)
    except ProcessLookupError:  # 外部コマンド: 先頭は終わった。残りの成員は組の番号で見る
        proc.poll()
        return proc.pid if group_alive(proc.pid) else None


def _reap(proc: subprocess.Popen, grace: float) -> None:
    """SIGKILL の後に直接の子を回収する。回収できなければ待たずに戻る（呼んだ側の次の `poll` が回収する）。"""
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:  # noqa: S110 外部コマンド: カーネルの待ちで回収できなければ待たずに戻る
        pass
