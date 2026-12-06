"""プロセスの情報（`procinfo`）の psutil の返りを差し替える補助（#5138）。

test_procinfo.py・test_relay_observe.py・test_plan_run_stall.py が共有する。`/proc` の無い macOS の経路は、
`sys.platform` を `darwin` にし、psutil の `Process`・`process_iter`・`pids` を pid ごとの `FakeProc` へ替えて通す。
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import psutil

from ndf.domains.relay import procinfo

MY_UID = 1000


class FakeProc:
    """psutil.Process の差し替え。値が例外のクラスか例外なら、その呼び出しで投げる。"""

    def __init__(self, pid=1, **fields):
        self.pid = pid
        self.fields = fields
        self.info = {"ppid": fields.get("ppid")}

    def _get(self, key, default=None):
        value = self.fields.get(key, default)
        if callable(value) and not isinstance(value, type):  # 呼ばれた時の副作用（PID の再利用など）を再現する
            value = value()
        if isinstance(value, type) and issubclass(value, psutil.Error) and value is not psutil.Error:
            raise value(self.pid)  # psutil の例外は pid を要る
        if isinstance(value, BaseException) or (isinstance(value, type) and issubclass(value, BaseException)):
            raise value
        return value

    def ppid(self):
        return self._get("ppid", 1)

    def name(self):
        return self._get("name", "")

    def exe(self):
        return self._get("exe", "")

    def cmdline(self):
        return self._get("cmdline", [])

    def cwd(self):
        return self._get("cwd", "/")

    def create_time(self):
        return self._get("create_time", 100.0)

    def uids(self):
        uid = self._get("uid", MY_UID)
        return SimpleNamespace(real=uid, effective=self.fields.get("euid", uid), saved=self.fields.get("suid", uid))


def fake_psutil(monkeypatch):
    """`procinfo.psutil` を pid ごとの `FakeProc` へ差し替え、プロセスを足す関数を返す（`add(pid, **fields)`。`add.procs` が一覧）。"""
    procs: dict[int, FakeProc] = {}

    def process(pid=None):
        if pid is None:
            pid = os.getpid()
        if pid not in procs:
            raise psutil.NoSuchProcess(pid)
        return procs[pid]

    def process_iter(attrs=None):
        return iter([procs[pid] for pid in sorted(procs)])  # psutil と同じく pid の小さい順

    monkeypatch.setattr(procinfo.psutil, "Process", process)
    monkeypatch.setattr(procinfo.psutil, "process_iter", process_iter)
    monkeypatch.setattr(procinfo.psutil, "pids", lambda: sorted(procs))
    monkeypatch.setattr(procinfo.os, "getuid", lambda: MY_UID)

    def add(pid, **fields):
        procs[pid] = FakeProc(pid, **fields)
        return procs[pid]

    add.procs = procs
    return add


def fake_mac(monkeypatch):
    """`/proc` を読まない macOS の経路にして、`fake_psutil` の関数を返す。"""
    monkeypatch.setattr(procinfo.sys, "platform", "darwin")
    return fake_psutil(monkeypatch)
