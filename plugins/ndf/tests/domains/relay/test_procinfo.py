"""プロセスの情報の読み取り（`procinfo`）。psutil の返りを差し替えて、読めない理由ごとの扱いを確かめる（#5138）。"""

from __future__ import annotations

import os
from types import SimpleNamespace

import psutil
import pytest

from ndf.domains.relay import procinfo

MY_UID = 1000
OTHER_UID = 2000


class FakeProc:
    """psutil.Process の差し替え。値が例外のクラスか例外なら、その呼び出しで投げる。"""

    def __init__(self, pid=1, **fields):
        self.pid = pid
        self.fields = fields
        self.info = {"ppid": fields.get("ppid")}

    def _get(self, key, default=None):
        value = self.fields.get(key, default)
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
        return SimpleNamespace(real=self._get("uid", MY_UID))


@pytest.fixture
def fake(monkeypatch):
    """`procinfo.psutil` の `Process`・`process_iter` を pid ごとの `FakeProc` へ差し替える。"""
    procs: dict[int, FakeProc] = {}

    def process(pid=None):
        if pid is None:
            pid = os.getpid()
        if pid not in procs:
            raise psutil.NoSuchProcess(pid)
        return procs[pid]

    def process_iter(attrs=None):
        return iter(list(procs.values()))

    monkeypatch.setattr(procinfo.psutil, "Process", process)
    monkeypatch.setattr(procinfo.psutil, "process_iter", process_iter)
    monkeypatch.setattr(procinfo.os, "getuid", lambda: MY_UID)

    def add(pid, **fields):
        procs[pid] = FakeProc(pid, **fields)
        return procs[pid]

    return add


# --- is_claude_name -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, exe, expected",
    [
        ("claude", "", True),
        ("claude", "/usr/bin/node", True),
        ("2.1.332", "/Users/u/.local/share/claude/versions/2.1.332", True),
        ("2.1.332", "/home/u/.local/share/claude/versions/2.1.332", True),
        ("2.1.332", "/Users/u/.local/share/other/versions/2.1.332", False),
        ("2.1.332", "/Users/u/versions/2.1.332", False),
        ("2.1.332", "", False),
        ("bash", "/bin/bash", False),
    ],
)
def test_5138_is_claude_name(name, exe, expected):
    assert procinfo.is_claude_name(name, exe) is expected


# --- parent_and_claude・is_claude -----------------------------------------------------------------


def test_5138_parent_and_claude_judges_by_exe(fake):
    fake(10, ppid=5, name="2.1.332", exe="/Users/u/.local/share/claude/versions/2.1.332")
    assert procinfo.parent_and_claude(10) == (5, True)
    assert procinfo.is_claude(10) is True


def test_5138_parent_and_claude_judges_by_name(fake):
    fake(10, ppid=5, name="claude", exe="/usr/local/bin/claude")
    fake(11, ppid=5, name="bash", exe="/bin/bash")
    assert procinfo.parent_and_claude(10) == (5, True)
    assert procinfo.parent_and_claude(11) == (5, False)
    assert procinfo.is_claude(11) is False


@pytest.mark.parametrize("error", [psutil.AccessDenied, psutil.ZombieProcess])
def test_5138_parent_and_claude_falls_back_to_name_when_exe_is_unreadable(fake, error):
    fake(10, ppid=5, name="claude", exe=error)
    fake(11, ppid=5, name="2.1.332", exe=error)
    assert procinfo.parent_and_claude(10) == (5, True)
    assert procinfo.parent_and_claude(11) == (5, False)


def test_5138_parent_and_claude_treats_empty_exe_as_missing(fake):
    fake(10, ppid=5, name="2.1.332", exe="")
    assert procinfo.parent_and_claude(10) == (5, False)


@pytest.mark.parametrize("error", [psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess])
def test_5138_parent_and_claude_is_none_when_parent_or_name_is_unreadable(fake, error):
    fake(10, ppid=error, name="claude")
    fake(11, ppid=5, name=error)
    assert procinfo.parent_and_claude(10) is None
    assert procinfo.parent_and_claude(11) is None
    assert procinfo.parent_and_claude(99) is None  # プロセスが無い
    assert procinfo.is_claude(10) is False
    assert procinfo.is_claude(99) is False


# --- children_map ---------------------------------------------------------------------------------


def test_5138_children_map_groups_pids_by_parent_in_ascending_order(fake):
    fake(30, ppid=1)
    fake(12, ppid=30)
    fake(11, ppid=30)
    fake(20, ppid=12)
    assert procinfo.children_map() == {1: [30], 30: [11, 12], 12: [20]}


def test_5138_children_map_skips_a_process_whose_parent_is_unreadable(fake):
    fake(30, ppid=1)
    fake(12, ppid=None)  # process_iter が読めなかった属性は None になる
    assert procinfo.children_map() == {1: [30]}


def test_5138_children_map_is_none_when_listing_fails(monkeypatch):
    def broken(attrs=None):
        raise OSError("列挙できない")

    monkeypatch.setattr(procinfo.psutil, "process_iter", broken)
    assert procinfo.children_map() is None


def test_5138_children_map_is_none_when_listing_fails_midway(monkeypatch):
    def broken(attrs=None):
        yield FakeProc(5, ppid=1)
        raise psutil.Error("途中で失敗")

    monkeypatch.setattr(procinfo.psutil, "process_iter", broken)
    assert procinfo.children_map() is None


# --- args -----------------------------------------------------------------------------------------


def test_5138_args_returns_the_command_line(fake):
    fake(10, cmdline=["/bin/bash", "-c", "x"])
    assert procinfo.args(10) == ["/bin/bash", "-c", "x"]


@pytest.mark.parametrize("error", [psutil.NoSuchProcess, psutil.ZombieProcess])
def test_5138_args_is_empty_when_the_process_ended(fake, error):
    fake(10, cmdline=error)
    assert procinfo.args(10) == []
    assert procinfo.args(99) == []


@pytest.mark.parametrize("error", [psutil.AccessDenied, PermissionError, OSError])
def test_5138_args_is_none_when_unreadable(fake, error):
    fake(10, cmdline=error)
    assert procinfo.args(10) is None


@pytest.mark.parametrize("errno_name", ["ENOENT", "ESRCH"])
def test_5138_args_is_empty_when_the_process_ended_during_the_read(fake, errno_name):
    import errno

    fake(10, cmdline=OSError(getattr(errno, errno_name), "終わった"))
    assert procinfo.args(10) == []


# --- cwd_label ------------------------------------------------------------------------------------


def test_5138_cwd_label_strips_the_deleted_suffix(fake):
    fake(os.getpid(), cwd="/work/gone (deleted)")
    assert procinfo.cwd_label() == "/work/gone"


def test_5138_cwd_label_returns_the_path(fake):
    fake(os.getpid(), cwd="/work/here")
    assert procinfo.cwd_label() == "/work/here"


@pytest.mark.parametrize("value", ["", " (deleted)"])
def test_5138_cwd_label_is_none_when_empty(fake, value):
    fake(os.getpid(), cwd=value)
    assert procinfo.cwd_label() is None


@pytest.mark.parametrize("error", [psutil.AccessDenied, psutil.NoSuchProcess, OSError])
def test_5138_cwd_label_is_none_when_unreadable(fake, error):
    fake(os.getpid(), cwd=error)
    assert procinfo.cwd_label() is None


# --- sweep_cmdlines -------------------------------------------------------------------------------


def _darwin(monkeypatch):
    monkeypatch.setattr(procinfo.sys, "platform", "darwin")


def _linux(monkeypatch):
    monkeypatch.setattr(procinfo.sys, "platform", "linux")


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_5138_sweep_collects_every_command_line(fake, monkeypatch, platform):
    monkeypatch.setattr(procinfo.sys, "platform", platform)
    fake(10, cmdline=["a", "b"])
    fake(11, cmdline=["c"])
    got = procinfo.sweep_cmdlines()
    assert got == procinfo.Sweep([["a", "b"], ["c"]], None)


@pytest.mark.parametrize("error", [psutil.NoSuchProcess, psutil.ZombieProcess])
def test_5138_sweep_counts_an_ended_process_as_empty(fake, monkeypatch, error):
    _linux(monkeypatch)
    fake(10, cmdline=error)
    fake(11, cmdline=["c"])
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([[], ["c"]], None)


def test_5138_sweep_counts_a_process_that_ended_during_the_read_as_empty(fake, monkeypatch):
    import errno

    _linux(monkeypatch)
    fake(10, cmdline=OSError(errno.ESRCH, "終わった"))
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([[]], None)


def test_5138_sweep_drops_an_unreadable_process_of_another_uid_on_macos(fake, monkeypatch):
    _darwin(monkeypatch)
    fake(10, cmdline=["a"])
    fake(11, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=100.004)
    got = procinfo.sweep_cmdlines()
    assert got == procinfo.Sweep([["a"]], 100.0)


def test_5138_sweep_blind_since_is_the_latest_start_time_rounded_like_proc_start(fake, monkeypatch):
    _darwin(monkeypatch)
    fake(11, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=100.126)
    fake(12, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=300.987)
    fake(13, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=200.5)
    got = procinfo.sweep_cmdlines()
    assert got == procinfo.Sweep([], 300.99)


def test_5138_sweep_is_none_when_the_start_time_of_a_dropped_process_is_unreadable_on_macos(fake, monkeypatch):
    _darwin(monkeypatch)
    fake(11, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=psutil.AccessDenied)
    assert procinfo.sweep_cmdlines() is None


def test_5138_sweep_is_none_for_an_unreadable_process_of_another_uid_on_linux(fake, monkeypatch):
    _linux(monkeypatch)
    fake(11, cmdline=psutil.AccessDenied, uid=OTHER_UID)
    assert procinfo.sweep_cmdlines() is None


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_5138_sweep_is_none_for_an_unreadable_process_of_my_uid(fake, monkeypatch, platform):
    monkeypatch.setattr(procinfo.sys, "platform", platform)
    fake(11, cmdline=psutil.AccessDenied, uid=MY_UID)
    assert procinfo.sweep_cmdlines() is None


@pytest.mark.parametrize("platform", ["linux", "darwin"])
@pytest.mark.parametrize("error", [psutil.AccessDenied, psutil.Error, OSError])
def test_5138_sweep_is_none_when_the_owner_is_unknown(fake, monkeypatch, platform, error):
    monkeypatch.setattr(procinfo.sys, "platform", platform)
    fake(11, cmdline=psutil.AccessDenied, uid=error)
    assert procinfo.sweep_cmdlines() is None


def test_5138_sweep_treats_a_process_that_ended_while_reading_its_owner_as_empty(fake, monkeypatch):
    _darwin(monkeypatch)
    fake(11, cmdline=psutil.AccessDenied, uid=psutil.NoSuchProcess)
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([], None)


def test_5138_sweep_treats_a_dropped_process_that_ended_before_its_start_time_as_empty(fake, monkeypatch):
    _darwin(monkeypatch)
    fake(11, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=psutil.NoSuchProcess)
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([], None)


def test_5138_sweep_is_none_when_listing_fails(monkeypatch):
    def broken(attrs=None):
        raise OSError("列挙できない")

    monkeypatch.setattr(procinfo.psutil, "process_iter", broken)
    assert procinfo.sweep_cmdlines() is None


def test_5138_sweep_is_none_when_listing_fails_midway(monkeypatch):
    def broken(attrs=None):
        yield FakeProc(5, cmdline=["a"])
        raise psutil.Error("途中で失敗")

    monkeypatch.setattr(procinfo.psutil, "process_iter", broken)
    assert procinfo.sweep_cmdlines() is None


# --- 実物（Linux の今の振る舞い。差し替えない）-----------------------------------------------------


def test_5138_real_process_reads_match_the_os():
    pid = os.getpid()
    got = procinfo.parent_and_claude(pid)
    assert got is not None and got[0] == os.getppid()
    assert procinfo.args(pid) == psutil.Process(pid).cmdline()
    children = procinfo.children_map()
    assert children is not None and pid in children[os.getppid()]
    assert procinfo.cwd_label() == os.getcwd()
