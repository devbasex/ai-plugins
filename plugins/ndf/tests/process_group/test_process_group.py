from __future__ import annotations

import errno
import os
import signal
import subprocess
import sys
from types import SimpleNamespace

import psutil
import pytest

from ndf import process_group
from ndf.contracts import ContractError


def test_finished_group_is_a_no_op():
    proc = subprocess.Popen(["true"], start_new_session=True)
    proc.wait()
    process_group.stop_group(proc)
    process_group.stop_group(proc, send_first=False)
    assert not process_group.alive(proc, proc.pid)


def test_unknown_grace_key_is_a_contract_error():
    proc = subprocess.Popen(["true"], start_new_session=True)
    proc.wait()
    with pytest.raises(ContractError):
        process_group.stop_group(proc, grace_key="procs.no-such-key")


def test_alive_counts_members_without_permission(monkeypatch):
    proc = subprocess.Popen(["true"])
    proc.wait()

    def refuse(pgid, sig):
        raise PermissionError(1, "送れない")

    monkeypatch.setattr(os, "killpg", refuse)
    assert process_group.alive(proc, 12345)


def test_stopping_a_finished_detached_group_does_nothing():
    proc = subprocess.Popen(["true"], start_new_session=True)
    proc.wait()
    process_group.stop_detached_group(proc.pid)
    assert not process_group.group_alive(proc.pid)


def test_tree_cpu_seconds_sums_descendants_and_skips_the_finished(monkeypatch):
    class Member:
        def __init__(self, used):
            self.used = used

        def children(self, recursive):
            assert recursive
            return [Member((1.0, 0.5, 0.0, 0.0)), Member(None)]

        def cpu_times(self):
            if self.used is None:
                raise psutil.NoSuchProcess(2)
            return SimpleNamespace(**dict(zip(("user", "system", "children_user", "children_system"), self.used)))

    monkeypatch.setattr(psutil, "Process", lambda pid: Member((2.0, 0.25, 4.0, 0.25)))
    assert process_group.tree_cpu_seconds(1) == 8.0


def test_tree_cpu_seconds_of_a_finished_process_is_zero(monkeypatch):
    def gone(pid):
        raise psutil.NoSuchProcess(pid)

    monkeypatch.setattr(psutil, "Process", gone)
    assert process_group.tree_cpu_seconds(1) == 0.0


def test_a_second_interrupt_while_stopping_still_kills_and_reaps(monkeypatch):
    """止める猶予の間に 2 度目の中断（Ctrl+C）が届いても、組へ SIGKILL を送って直接の子を回収してから伝える（#5215。PR 5235 の r3-1）。"""
    sent, waited = [], []

    class Proc:
        pid = 424242

        def poll(self):
            return None

        def wait(self, timeout=None):
            waited.append(timeout)
            return -9

    def killpg(pgid, sig):
        if sig == 0:
            raise KeyboardInterrupt  # 猶予の間に終わったかを見るところへ届いた 2 度目の Ctrl+C
        sent.append((pgid, sig))

    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(os, "killpg", killpg)
    with pytest.raises(KeyboardInterrupt):
        process_group.stop_group(Proc())
    assert sent == [(424242, signal.SIGTERM), (424242, signal.SIGKILL)] and len(waited) == 1


@pytest.mark.parametrize("reused", [False, True], ids=["待てない子が生きている", "待てない子の番号が使い回された"])
def test_a_process_that_cannot_be_waited_does_not_stop_the_kill(monkeypatch, reused):
    """待つ間に子の 1 つで OSError が起きても、残りと子孫の組へ SIGKILL を送る。番号を使い回した別のプロセスへは送らない（#7082）。"""
    code = (
        "import signal, subprocess, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "print(subprocess.Popen(['sleep', '600'], start_new_session=True).pid, subprocess.Popen(['sleep', '600']).pid, flush=True)\n"
        "time.sleep(600)\n"
    )
    top = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    leader, broken = map(int, top.stdout.readline().split())
    wait, is_running, kill, killpg = psutil.Process.wait, psutil.Process.is_running, os.kill, os.killpg
    killed, killed_groups = set(), set()

    def broken_wait(self, timeout=None):
        if self.pid == broken:
            raise OSError(errno.EINVAL, "Invalid argument")
        return wait(self, timeout)

    def record_kill(pid, sig):
        if sig == signal.SIGKILL:
            killed.add(pid)
        kill(pid, sig)

    def record_killpg(pgid, sig):
        if sig == signal.SIGKILL:
            killed_groups.add(pgid)
        killpg(pgid, sig)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(psutil.Process, "wait", broken_wait)
            patch.setattr(psutil.Process, "is_running", lambda self: not (reused and self.pid == broken) and is_running(self))
            patch.setattr(os, "kill", record_kill)
            patch.setattr(os, "killpg", record_killpg)
            stopped = process_group.stop_process_tree(top.pid, 0.0)
    finally:
        for pid in (leader, broken):
            process_group.signal_process(pid, signal.SIGKILL)
        top.kill()
        top.wait()
        top.stdout.close()
    assert set(stopped) == {top.pid, leader, broken}
    assert killed == {top.pid, leader} | (set() if reused else {broken})
    assert killed_groups == {leader}


@pytest.mark.parametrize("ends_by", [signal.SIGTERM, signal.SIGKILL], ids=["SIGTERM で終わる", "SIGKILL で終わる"])
def test_a_process_that_cannot_be_waited_has_ended_when_the_stop_returns(monkeypatch, ends_by):
    """終わりを待てないプロセスは、シグナルの後すぐには終わらなくても、終わったのを状態で見てから戻る（#7163 の CI の失敗）。"""
    clock, sent, ends_at = [0.0], [], []

    class Unwaitable:
        def __init__(self, pid):
            self.pid = pid

        def children(self, recursive=False):
            return []

        def wait(self, timeout=None):
            raise OSError(errno.EINVAL, "Invalid argument")

        def is_running(self):
            return True

        def status(self):
            return psutil.STATUS_ZOMBIE if ends_at and clock[0] >= ends_at[0] else psutil.STATUS_SLEEPING

    def kill(pid, sig):
        sent.append(sig)
        if sig == ends_by:
            ends_at.append(clock[0] + 1.0)  # シグナルから終わるまでの遅れ

    with monkeypatch.context() as patch:
        patch.setattr(psutil, "Process", Unwaitable)
        patch.setattr(os, "kill", kill)
        patch.setattr(process_group.time, "monotonic", lambda: clock[0])
        patch.setattr(process_group.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
        process_group.stop_process_tree(424242, 3.0)
        assert Unwaitable(424242).status() == psutil.STATUS_ZOMBIE
    assert sent == ([signal.SIGTERM] if ends_by == signal.SIGTERM else [signal.SIGTERM, signal.SIGKILL])
