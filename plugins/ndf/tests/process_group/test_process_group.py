from __future__ import annotations

import os
import signal
import subprocess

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


def test_the_grace_of_a_detached_group_is_cut_to_the_time_left(monkeypatch):
    """残り時間が無ければ、猶予を待たずに SIGKILL まで送る。"""
    sent: list[int] = []
    monkeypatch.setattr(process_group, "group_alive", lambda _pgid: True)
    monkeypatch.setattr(process_group, "signal_group", lambda _pgid, sig: sent.append(sig))
    monkeypatch.setattr(process_group.time, "sleep", lambda _s: pytest.fail("待たない"))
    process_group.stop_detached_group(424242, within=0.0)
    assert sent == [signal.SIGTERM, signal.SIGKILL]
