"""プロセスの情報の読み取り（`procinfo`）。読めない理由ごとの扱いを確かめる（#5138）。

macOS の経路は psutil の返りを差し替え、Linux の経路は一時ディレクトリに `/proc` と同じ形のファイルを置いて確かめる。
"""

from __future__ import annotations

import ctypes
import errno
import os
import struct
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


@pytest.fixture
def fake(monkeypatch):
    """`procinfo.psutil` の `Process`・`process_iter`・`pids` を pid ごとの `FakeProc` へ差し替える。"""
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


def test_5138_parent_and_claude_does_not_read_exe_when_the_name_is_claude(fake):
    fake(10, ppid=5, name="claude", exe=AssertionError)  # 実行ファイルを読めば失敗する
    assert procinfo.parent_and_claude(10) == (5, True)


def test_5138_parent_and_claude_judges_by_name(fake):
    fake(10, ppid=5, name="claude", exe="/usr/local/bin/claude")
    fake(11, ppid=5, name="bash", exe="/bin/bash")
    assert procinfo.parent_and_claude(10) == (5, True)
    assert procinfo.parent_and_claude(11) == (5, False)
    assert procinfo.is_claude(11) is False


@pytest.mark.parametrize("error", [psutil.AccessDenied, psutil.ZombieProcess])
def test_5138_parent_and_claude_falls_back_to_name_when_exe_is_unreadable(fake, error):
    fake(11, ppid=5, name="2.1.332", exe=error)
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


# --- Linux の経路（/proc を直に読む）-----------------------------------------------------------------


@pytest.fixture
def proc(tmp_path, monkeypatch):
    """`procinfo.PROC` を一時ディレクトリへ向け、Linux の経路を通す。`add` は `stat` と `cmdline` を置く（None なら置かない）。"""
    monkeypatch.setattr(procinfo.sys, "platform", "linux")
    monkeypatch.setattr(procinfo, "PROC", tmp_path)

    def add(pid, ppid=1, cmdline=b"", comm="x"):
        d = tmp_path / str(pid)
        d.mkdir()
        if ppid is not None:
            (d / "stat").write_bytes(f"{pid} ({comm}) S {ppid} 0 0".encode())
        if cmdline is not None:
            (d / "cmdline").write_bytes(cmdline)
        return d

    return add


def _unreadable(d, name):
    """`d/name` を読めない形（ディレクトリ）にする。読むと `IsADirectoryError`（権限の拒否と同じく、終わった以外の `OSError`）。"""
    target = d / name
    if target.exists():
        target.unlink()
    target.mkdir()


def test_5138_children_map_groups_pids_by_parent_in_ascending_order_on_linux(proc):
    proc(30, ppid=1)
    proc(12, ppid=30, comm="a) S 99 (b")  # comm の括弧と空白に惑わされない
    proc(11, ppid=30)
    proc(20, ppid=12)
    proc(100, ppid=30)  # 文字列の順なら 11 より先に来る
    assert procinfo.children_map() == {1: [30], 30: [11, 12, 100], 12: [20]}


def test_5138_children_map_skips_a_process_whose_stat_is_unreadable_on_linux(proc):
    proc(30, ppid=1)
    proc(12, ppid=None)  # 読む間に終わった
    _unreadable(proc(13, ppid=30), "stat")  # 他のユーザーのプロセス（hidepid）
    assert procinfo.children_map() == {1: [30]}


def test_5138_children_map_is_none_when_proc_is_missing_on_linux(proc, monkeypatch, tmp_path):
    monkeypatch.setattr(procinfo, "PROC", tmp_path / "missing")
    assert procinfo.children_map() is None


def test_5138_args_returns_the_command_line_on_linux(proc):
    proc(10, cmdline=b"/bin/bash\0-c\0x\0")
    assert procinfo.args(10) == ["/bin/bash", "-c", "x"]


def test_5138_args_is_empty_when_the_process_ended_on_linux(proc):
    proc(10, cmdline=None)
    assert procinfo.args(10) == []
    assert procinfo.args(99) == []
    proc(11, cmdline=b"")  # ゾンビ
    assert procinfo.args(11) == []


def test_5138_args_is_none_when_unreadable_on_linux(proc):
    _unreadable(proc(10), "cmdline")
    assert procinfo.args(10) is None


def test_5138_sweep_keeps_a_carriage_return_in_a_path_on_linux(proc):
    """r1-2: psutil はテキストで読んで CR を LF に変える。掃除はパスの文字列をそのまま突き合わせられなければならない。"""
    proc(10, cmdline=b"claude\0--settings\0/state/a\rb/settings.json\0")
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([["claude", "--settings", "/state/a\rb/settings.json"]], None)
    assert procinfo.args(10) == ["claude", "--settings", "/state/a\rb/settings.json"]


def test_5138_sweep_keeps_undecodable_bytes_of_a_path_on_linux(proc):
    proc(10, cmdline=b"claude\0/state/\xff/x\0")
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([["claude", os.fsdecode(b"/state/\xff/x")]], None)


def test_5138_sweep_collects_every_command_line_on_linux(proc):
    proc(10, cmdline=b"a\0b\0")
    proc(11, cmdline=b"c\0")
    proc(12, cmdline=None)  # 読む間に終わった
    got = procinfo.sweep_cmdlines()
    assert got is not None and got.blind_since is None
    assert sorted(got.cmdlines) == [[], ["a", "b"], ["c"]]  # 掃除は参照の有無だけを見るので、順を決めない


def test_5138_sweep_is_none_for_an_unreadable_process_on_linux(proc):
    proc(10, cmdline=b"a\0")
    _unreadable(proc(11), "cmdline")
    assert procinfo.sweep_cmdlines() is None


def test_5138_sweep_is_none_when_proc_is_missing_on_linux(proc, monkeypatch, tmp_path):
    monkeypatch.setattr(procinfo, "PROC", tmp_path / "missing")
    assert procinfo.sweep_cmdlines() is None


# --- macOS の経路（psutil）-------------------------------------------------------------------------


@pytest.fixture
def mac(fake, monkeypatch):
    monkeypatch.setattr(procinfo.sys, "platform", "darwin")
    return fake


def test_5138_children_map_groups_pids_by_parent_in_ascending_order(mac):
    mac(30, ppid=1)
    mac(12, ppid=30)
    mac(11, ppid=30)
    mac(20, ppid=12)
    assert procinfo.children_map() == {1: [30], 30: [11, 12], 12: [20]}


def test_5138_children_map_skips_a_process_whose_parent_is_unreadable(mac):
    mac(30, ppid=1)
    mac(12, ppid=None)  # process_iter が読めなかった属性は None になる
    assert procinfo.children_map() == {1: [30]}


def test_5138_children_map_is_none_when_listing_fails(mac, monkeypatch):
    def broken(attrs=None):
        raise OSError("列挙できない")

    monkeypatch.setattr(procinfo.psutil, "process_iter", broken)
    assert procinfo.children_map() is None


def test_5138_children_map_is_none_when_listing_fails_midway(mac, monkeypatch):
    def broken(attrs=None):
        yield FakeProc(5, ppid=1)
        raise psutil.Error("途中で失敗")

    monkeypatch.setattr(procinfo.psutil, "process_iter", broken)
    assert procinfo.children_map() is None


def test_5138_args_returns_the_command_line(mac):
    mac(10, cmdline=["/bin/bash", "-c", "x"])
    assert procinfo.args(10) == ["/bin/bash", "-c", "x"]


@pytest.mark.parametrize("error", [psutil.NoSuchProcess, psutil.ZombieProcess])
def test_5138_args_is_empty_when_the_process_ended(mac, error):
    mac(10, cmdline=error)
    assert procinfo.args(10) == []
    assert procinfo.args(99) == []


@pytest.mark.parametrize("error", [psutil.AccessDenied, PermissionError, OSError])
def test_5138_args_is_none_when_unreadable(mac, error):
    mac(10, cmdline=error)
    assert procinfo.args(10) is None


@pytest.mark.parametrize("errno_name", ["ENOENT", "ESRCH"])
def test_5138_args_is_empty_when_the_process_ended_during_the_read(mac, errno_name):
    import errno

    mac(10, cmdline=OSError(getattr(errno, errno_name), "終わった"))
    assert procinfo.args(10) == []


def test_5138_sweep_collects_every_command_line(mac):
    mac(10, cmdline=["a", "b"])
    mac(11, cmdline=["c"])
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([["a", "b"], ["c"]], None)


@pytest.mark.parametrize("error", [psutil.NoSuchProcess, psutil.ZombieProcess])
def test_5138_sweep_counts_an_ended_process_as_empty(mac, error):
    mac(10, cmdline=error)
    mac(11, cmdline=["c"])
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([[], ["c"]], None)


def test_5138_sweep_counts_a_process_that_ended_during_the_read_as_empty(mac):
    import errno

    mac(10, cmdline=OSError(errno.ESRCH, "終わった"))
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([[]], None)


def test_5138_sweep_counts_a_process_that_ended_after_listing_as_empty(mac, monkeypatch):
    mac(11, cmdline=["c"])
    monkeypatch.setattr(procinfo.psutil, "pids", lambda: [10, 11])  # 10 は列挙の後に終わった
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([[], ["c"]], None)


def test_5138_sweep_drops_an_unreadable_process_of_another_uid_on_macos(mac):
    mac(10, cmdline=["a"])
    mac(11, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=100.004)
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([["a"]], 100.0)


@pytest.mark.parametrize("ids", [{"euid": MY_UID}, {"suid": MY_UID}])
def test_5138_sweep_is_none_when_another_real_uid_can_act_as_me_on_macos(mac, ids):
    """r7-6: ファイルの権限は実効 UID で決まり、保存 UID へは戻れる。どちらかが自分なら外さない。"""
    mac(11, cmdline=psutil.AccessDenied, uid=OTHER_UID, **ids)
    assert procinfo.sweep_cmdlines() is None


def test_5138_sweep_blind_since_is_the_latest_start_time_rounded_like_proc_start(mac):
    mac(11, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=100.126)
    mac(12, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=300.987)
    mac(13, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=200.5)
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([], 300.99)


def test_5138_sweep_reads_the_current_process_of_a_reused_pid_on_macos(mac):
    """r1-1: 掃除ごとにプロセスを引き直し、前回の掃除の開始時刻を使い回さない。"""
    mac(11, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=100.0)
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([], 100.0)
    mac(11, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=300.0)  # 同じ pid が別のプロセスへ
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([], 300.0)


def test_5138_sweep_is_none_when_the_pid_is_reused_while_reading_on_macos(mac):
    """r1-1: UID と開始時刻を読んだ後に pid が別のプロセスへ移れば、同じプロセスのものと確かめられないので何も消さない。"""

    def reuse():
        mac(11, cmdline=["new"], uid=MY_UID, create_time=300.0)
        return 100.0

    mac(11, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=reuse)
    assert procinfo.sweep_cmdlines() is None


def test_5138_sweep_treats_a_dropped_process_that_ended_before_the_identity_check_as_empty(mac):
    def end():
        del mac.procs[11]
        return 100.0

    mac(11, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=end)
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([], None)


def test_5138_sweep_is_none_when_the_start_time_of_a_dropped_process_is_unreadable_on_macos(mac):
    mac(11, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=psutil.AccessDenied)
    assert procinfo.sweep_cmdlines() is None


def test_5138_sweep_is_none_for_an_unreadable_process_of_another_uid_off_macos(fake, monkeypatch):
    monkeypatch.setattr(procinfo.sys, "platform", "freebsd")  # psutil の経路でも、外すのは macOS だけ
    fake(11, cmdline=psutil.AccessDenied, uid=OTHER_UID)
    assert procinfo.sweep_cmdlines() is None


def test_5138_sweep_is_none_for_an_unreadable_process_of_my_uid(mac):
    mac(11, cmdline=psutil.AccessDenied, uid=MY_UID)
    assert procinfo.sweep_cmdlines() is None


@pytest.mark.parametrize("error", [psutil.AccessDenied, psutil.Error, OSError])
def test_5138_sweep_is_none_when_the_owner_is_unknown(mac, error):
    mac(11, cmdline=psutil.AccessDenied, uid=error)
    assert procinfo.sweep_cmdlines() is None


def test_5138_sweep_treats_a_process_that_ended_while_reading_its_owner_as_empty(mac):
    mac(11, cmdline=psutil.AccessDenied, uid=psutil.NoSuchProcess)
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([], None)


def test_5138_sweep_treats_a_dropped_process_that_ended_before_its_start_time_as_empty(mac):
    mac(11, cmdline=psutil.AccessDenied, uid=OTHER_UID, create_time=psutil.NoSuchProcess)
    assert procinfo.sweep_cmdlines() == procinfo.Sweep([], None)


def test_5138_sweep_is_none_when_listing_fails(mac, monkeypatch):
    def broken():
        raise OSError("列挙できない")

    monkeypatch.setattr(procinfo.psutil, "pids", broken)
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


# --- settings を別の UID が辿れないことの確かめ（shuts_out_others。設計書の決定 3） ---


class FakeLibc:
    """macOS の libc の差し替え。`acl` は `filesec_get_property` の結果（"none" は ENOENT、"present" は 0、ほかの errno の数）。"""

    def __init__(self, acl="none", statx=0, statfs=0, flags=0, missing=()):
        self.acl, self.statx, self.statfs, self.flags, self.missing = acl, statx, statfs, flags, set(missing)
        self.calls: list[str] = []
        self.freed: list[str] = []
        self.looked: list[str] = []

    def __getattr__(self, name):
        if name in self.missing or name.startswith("_"):
            raise AttributeError(name)
        self.looked.append(name)
        method = getattr(self, "_" + name.removesuffix("$INODE64"))
        return lambda *a: method(*a)  # ctypes の関数と同じく argtypes・restype を付けられる関数で返す

    def _filesec_init(self, *a):
        return 1

    def _filesec_free(self, fsec):
        self.freed.append("filesec")

    def _acl_free(self, acl):
        self.freed.append("acl")

    def _fstatx_np(self, fd, buf, fsec):
        self.calls.append("fstatx_np")
        return self.statx

    def _filesec_get_property(self, fsec, prop, out):
        assert prop == procinfo.FILESEC_ACL
        if self.acl == "present":
            return 0
        ctypes.set_errno(errno.ENOENT if self.acl == "none" else self.acl)
        return -1

    def _fstatfs(self, fd, buf):
        self.calls.append("fstatfs")
        struct.pack_into("=I", buf, procinfo.STATFS_FLAGS_OFFSET, self.flags)
        return self.statfs


@pytest.fixture
def darwin_dir(tmp_path, monkeypatch):
    """macOS として振る舞う、自分の 0700 のディレクトリを開いた記述子と、差し替えた libc を組む関数。"""
    monkeypatch.setattr(procinfo.sys, "platform", "darwin")
    monkeypatch.setattr(procinfo.platform, "machine", lambda: "arm64")
    d = tmp_path / "settings"
    d.mkdir(mode=0o700)
    os.chmod(d, 0o700)
    fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY)

    def use(**kw):
        lib = FakeLibc(**kw)
        monkeypatch.setattr(procinfo, "_libc", lambda: lib)
        return lib

    yield SimpleNamespace(fd=fd, path=d, use=use)
    os.close(fd)


def test_5138_shuts_out_others_is_true_without_checking_off_macos(tmp_path, monkeypatch):
    monkeypatch.setattr(procinfo.sys, "platform", "linux")
    monkeypatch.setattr(procinfo, "_libc", lambda: pytest.fail("Linux では libc を呼ばない"))
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.chmod(tmp_path, 0o777)
        assert procinfo.shuts_out_others(fd) is True
    finally:
        os.close(fd)


def test_5138_shuts_out_others_is_true_for_my_0700_dir_without_acl_on_an_owned_volume(darwin_dir):
    lib = darwin_dir.use()
    assert procinfo.shuts_out_others(darwin_dir.fd) is True
    assert lib.calls == ["fstatx_np", "fstatfs"] and lib.freed == ["filesec"]


@pytest.mark.parametrize("machine", ["arm64", "x86_64"])
def test_5138_shuts_out_others_picks_the_symbols_of_the_architecture(darwin_dir, monkeypatch, machine):
    monkeypatch.setattr(procinfo.platform, "machine", lambda: machine)
    lib = darwin_dir.use()
    assert procinfo.shuts_out_others(darwin_dir.fd) is True
    suffix = "" if machine == "arm64" else "$INODE64"
    assert {f"fstatfs{suffix}", f"fstatx_np{suffix}"} <= set(lib.looked)
    assert not {n for n in lib.looked if n.startswith(("fstatfs", "fstatx_np"))} - {f"fstatfs{suffix}", f"fstatx_np{suffix}"}


@pytest.mark.parametrize(
    "kw",
    [
        {"acl": "present"},  # 項目が 0 件の ACL も有るとみなす
        {"acl": errno.EACCES},
        {"statx": -1},
        {"statfs": -1},
        {"flags": procinfo.MNT_IGNORE_OWNERSHIP},
        {"missing": ["fstatfs"]},
        {"missing": ["filesec_get_property"]},
    ],
)
def test_5138_shuts_out_others_is_false_when_any_check_fails(darwin_dir, kw):
    darwin_dir.use(**kw)
    assert procinfo.shuts_out_others(darwin_dir.fd) is False


def test_5138_shuts_out_others_frees_the_acl_it_was_given(darwin_dir):
    lib = darwin_dir.use(acl="present")
    procinfo.shuts_out_others(darwin_dir.fd)
    assert sorted(lib.freed) == ["acl", "filesec"]


def test_5138_shuts_out_others_is_false_on_another_architecture(darwin_dir, monkeypatch):
    monkeypatch.setattr(procinfo.platform, "machine", lambda: "ppc")
    darwin_dir.use()
    assert procinfo.shuts_out_others(darwin_dir.fd) is False


@pytest.mark.parametrize("mode", [0o750, 0o701, 0o710])
def test_5138_shuts_out_others_is_false_when_group_or_others_have_bits(darwin_dir, mode):
    darwin_dir.use()
    os.chmod(darwin_dir.path, mode)
    assert procinfo.shuts_out_others(darwin_dir.fd) is False


def test_5138_shuts_out_others_is_false_for_a_dir_of_another_owner(darwin_dir, monkeypatch):
    darwin_dir.use()
    other = os.getuid() + 1
    monkeypatch.setattr(procinfo.os, "getuid", lambda: other)
    assert procinfo.shuts_out_others(darwin_dir.fd) is False
