"""用語集のストアの書き込み（#2884）。一時ファイルを作って名前を変え、アクセス権を保ち、残りを片付ける。"""

from __future__ import annotations

import errno
import json
import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.domains.records import glossary_access as acc
from ndf.domains.records import glossary_temps as temps
from ndf.domains.records import glossary_write as gw


@pytest.fixture(autouse=True)
def _state_outside_the_work_tree(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """一時ファイルの記録を `tmp_path` の外に置き、`os` を差し替える前に保存先を用意する。"""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))
    temps._write_log_dir(prepare=True)


@pytest.mark.skipif(os.name == "nt", reason="POSIX のモードビット")
def test_replace_files_keeps_the_mode_of_an_existing_file_and_follows_umask_for_a_new_one(tmp_path: Path) -> None:
    old = tmp_path / "old.json"
    old.write_text("x", encoding="utf-8")
    old.chmod(0o640)
    new = tmp_path / "new.json"
    previous = os.umask(0o027)
    try:
        gw.replace_files([(old, "a"), (new, "b")])
    finally:
        os.umask(previous)
    assert stat_mode(old) == 0o640
    assert stat_mode(new) == 0o640  # 0o666 & ~0o027
    assert old.read_text(encoding="utf-8") == "a"
    assert [p.name for p in tmp_path.iterdir() if temps.is_temp(p.name)] == []


def stat_mode(path: Path) -> int:
    return os.stat(path).st_mode & 0o7777


@pytest.mark.skipif(os.name == "nt", reason="POSIX のモードビット")
def test_replace_files_private_writes_only_for_the_owner(tmp_path: Path) -> None:
    target = tmp_path / "log.json"
    target.write_text("x", encoding="utf-8")
    target.chmod(0o644)
    gw.replace_files([(target, "a")], private=True)
    assert stat_mode(target) == 0o600


@pytest.mark.skipif(os.name == "nt" or len(os.getgroups()) < 2, reason="別のグループへ属している利用者だけ")
def test_replace_files_keeps_the_group_of_an_existing_file(tmp_path: Path) -> None:
    target = tmp_path / "f.json"
    target.write_text("x", encoding="utf-8")
    other = next(g for g in os.getgroups() if g != os.stat(target).st_gid)
    os.chown(target, -1, other)
    gw.replace_files([(target, "a")])
    assert os.stat(target).st_gid == other


def test_replace_files_copies_access_before_the_body_is_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "f.json"
    target.write_text("x", encoding="utf-8")
    seen = []

    def fake(src: Path, dst: Path) -> None:
        seen.append((src, dst.stat().st_size))

    monkeypatch.setattr(acc, "copy_access", fake)
    gw.replace_files([(target, "body")])
    assert seen == [(target, 0)]


def test_replace_files_does_not_copy_access_for_a_new_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(acc, "copy_access", lambda s, d: pytest.fail("呼ばない"))
    gw.replace_files([(tmp_path / "new.json", "a")])


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="Linux の ACL")
def test_copy_access_linux_copies_the_acl_bytes_or_removes_the_inherited_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.write_text("", encoding="utf-8")
    dst.write_text("", encoding="utf-8")
    acls: dict[str, bytes] = {}
    removed = []

    def getx(p, name):
        if str(p) not in acls:
            raise OSError(61, "no data")
        return acls[str(p)]

    monkeypatch.setattr(os, "getxattr", getx, raising=False)
    monkeypatch.setattr(os, "setxattr", lambda p, n, v: acls.__setitem__(str(p), v), raising=False)
    monkeypatch.setattr(os, "removexattr", lambda p, n: (removed.append(str(p)), acls.pop(str(p)))[0], raising=False)
    acls[str(src)] = b"ACL-BYTES"
    acc.copy_access(src, dst)
    assert acls[str(dst)] == b"ACL-BYTES" and not removed
    del acls[str(src)]  # 元に ACL が無く、一時ファイルには引き継いだ ACL がある
    acc.copy_access(src, dst)
    assert removed == [str(dst)] and str(dst) not in acls


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="Linux の ACL")
def test_copy_access_linux_stops_when_the_acl_cannot_be_matched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.write_text("", encoding="utf-8")
    dst.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        os, "getxattr", lambda p, n: b"A" if str(p) == str(src) else (_ for _ in ()).throw(OSError(61, "no data")), raising=False
    )
    monkeypatch.setattr(os, "setxattr", lambda p, n, v: None, raising=False)  # 写したつもりで写っていない
    with pytest.raises(OSError):
        acc.copy_access(src, dst)


def two_files(tmp_path: Path) -> tuple[Path, Path]:
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text("a0", encoding="utf-8")
    b.write_text("b0", encoding="utf-8")
    return a, b


def no_temps(tmp_path: Path) -> bool:
    return not [p for p in tmp_path.iterdir() if temps.is_temp(p.name)]


@pytest.mark.parametrize("failing", ["copy_access", "chown"])
def test_replace_files_changes_nothing_when_the_access_cannot_be_matched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    a, b = two_files(tmp_path)
    calls = []

    def fail_second(*args):
        calls.append(1)
        if len(calls) == 2:
            raise OSError(1, "cannot")

    if failing == "copy_access":
        monkeypatch.setattr(acc, "copy_access", fail_second)
    else:
        monkeypatch.setattr(os, "chown", fail_second, raising=False)
        monkeypatch.setattr(acc, "copy_access", lambda s, d: None)
        real_stat = os.stat
        monkeypatch.setattr(
            os,
            "stat",
            lambda p, *a, **k: (
                os.stat_result((*real_stat(p, *a, **k)[:4], 99999, 99999, *real_stat(p, *a, **k)[6:]))
                if str(p).endswith(".tmp")
                else real_stat(p, *a, **k)
            ),
        )
    with pytest.raises(OSError):
        gw.replace_files([(a, "a1"), (b, "b1")])
    assert (a.read_text(encoding="utf-8"), b.read_text(encoding="utf-8")) == ("a0", "b0")
    assert no_temps(tmp_path)


def test_replace_files_reports_the_failed_rename_and_keeps_the_renamed_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = two_files(tmp_path)
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda s, d: real(s, d) if Path(d) == a else (_ for _ in ()).throw(PermissionError("busy")))
    with pytest.raises(gw.ReplaceError) as err:
        gw.replace_files([(a, "a1"), (b, "b1")])
    assert (err.value.replaced, err.value.failed) == ([a], b)
    assert (a.read_text(encoding="utf-8"), b.read_text(encoding="utf-8")) == ("a1", "b0")
    assert no_temps(tmp_path)


def test_replace_files_stops_when_the_target_changed_after_the_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import hashlib

    a, b = two_files(tmp_path)
    digest = lambda t: hashlib.sha256(t.encode()).hexdigest()  # noqa: E731
    real = os.replace

    def replace(s, d):
        real(s, d)
        if Path(d) == a:
            b.write_text("edited", encoding="utf-8")

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(gw.ReplaceError) as err:
        gw.replace_files([(a, "a1"), (b, "b1")], expected={a: digest("a0"), b: digest("b0")})
    assert err.value.changed and err.value.failed == b and err.value.replaced == [a]
    assert b.read_text(encoding="utf-8") == "edited"
    assert no_temps(tmp_path)


def test_make_private_on_windows_is_called_before_the_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []
    monkeypatch.setattr(acc, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(acc, "_open_restricted_windows", lambda p: os.open(p, acc.CREATE_FLAGS, 0o600))
    monkeypatch.setattr(acc, "_make_private_windows", lambda p: seen.append(p.stat().st_size))
    # 記録の保存先（fixture で用意済み）と実体の識別は、Linux の上では Windows の API を呼べないので POSIX の値で代える
    monkeypatch.setattr(acc, "make_private_dir", lambda p: None)
    monkeypatch.setattr(acc, "open_private_dir", lambda p: None)  # 記録は書かない
    monkeypatch.setattr(
        acc,
        "entry_identity",
        lambda fd: {"dev": os.fstat(fd).st_dev, "ino": os.fstat(fd).st_ino, "birth": None, "uid": os.fstat(fd).st_uid},
    )
    gw.replace_files([(tmp_path / "log.json", "body")], private=True)
    assert seen == [0]


def test_make_private_stops_when_it_cannot_be_done(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(path: Path) -> None:
        raise OSError(5, "denied")

    monkeypatch.setattr(acc, "make_private", fail)
    with pytest.raises(OSError):
        gw.replace_files([(tmp_path / "log.json", "body")], private=True)
    assert list(tmp_path.iterdir()) == []


def test_is_temp_matches_only_the_name_replace_files_makes() -> None:
    assert temps.is_temp(temps.temp_name())
    for name in ("a.tmp", ".tmp-1-0123abcd.tmp", f".tmp-1-{'X' * 32}.tmp", "x.json"):
        assert not temps.is_temp(name)


def records() -> list[Path]:
    """残っている記録とロックのファイル。"""
    base = temps._write_log_dir(prepare=True)
    return [base / name for name in os.listdir(base)]


def killed(dest: Path, body: bytes = b"half", scope: str = "gone", start: str | None = None) -> Path:
    """`dest` の一時ファイルを書いている途中で強制終了した状態を作り、残った一時ファイルを返す。"""
    log = temps.WriteLog().__enter__()
    fd, tmp = log.create(dest, False)
    os.write(fd, body)
    os.close(fd)
    log._file.close()
    log._close(finished=False)  # プロセスが終わると OS がロックを放す
    _, *rest = log._path.read_text(encoding="ascii").splitlines(keepends=True)
    log._path.write_text(json.dumps({"pid": 111, "scope": scope, "start": start}) + "\n" + "".join(rest), encoding="ascii")
    return tmp


def sweep(directory: Path) -> None:
    temps.sweep_temps([(os.listdir(directory), directory)])


def test_a_finished_write_leaves_no_record(tmp_path: Path) -> None:
    gw.replace_files([(tmp_path / "a.json", "a")])
    assert records() == []


def test_sweep_temps_removes_what_a_killed_write_left_after_a_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(temps, "_pid_state", lambda pid: pytest.fail("別の範囲の pid は調べない"))
    killed(tmp_path / "a.json", scope="前の起動か別のコンテナ")
    sweep(tmp_path)
    assert list(tmp_path.glob(".tmp-*")) == [] and records() == []


def test_sweep_temps_keeps_the_files_of_a_writer_that_holds_the_lock(tmp_path: Path) -> None:
    with temps.WriteLog() as log:
        fd, tmp = log.create(tmp_path / "a.json", False)
        os.close(fd)
        sweep(tmp_path)
        assert tmp.exists()
        tmp.unlink()
    assert records() == []


@pytest.mark.parametrize(("state", "left"), [("dead", False), ("alive", True), ("unknown", True)])
def test_sweep_temps_also_checks_the_pid_in_the_same_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str, left: bool) -> None:
    tmp = killed(tmp_path / "a.json", scope="here")
    monkeypatch.setattr(temps, "_pid_scope", lambda: "here")
    monkeypatch.setattr(temps, "_pid_state", lambda pid: state)
    sweep(tmp_path)
    assert tmp.exists() is left and bool(records()) is left


def test_sweep_temps_keeps_files_that_no_record_proves(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    users = tmp_path / temps.temp_name()
    users.write_text("mine", encoding="utf-8")
    replaced = killed(tmp_path / "a.json")
    other = tmp_path / "other"
    other.write_text("mine", encoding="utf-8")
    os.replace(other, replaced)  # 同じ名前だが、NDF が作った実体ではない
    linked = killed(tmp_path / "b.json")
    linked.unlink()
    linked.symlink_to(users)
    sweep(tmp_path)
    assert users.exists() and replaced.read_text(encoding="utf-8") == "mine" and linked.is_symlink()


@pytest.mark.parametrize("body", ["", "mine"])
def test_sweep_temps_keeps_a_file_and_its_record_when_the_kill_came_before_the_creation_was_recorded(tmp_path: Path, body: str) -> None:
    """作れたと記録できなかったものは、空でも消さない。記録は期限まで残す。"""
    tmp = killed(tmp_path / "a.json", b"")
    record = next(p for p in records() if p.suffix == ".jsonl")
    record.write_text("".join(record.read_text().splitlines(keepends=True)[:-1]), encoding="ascii")
    tmp.write_text(body, encoding="utf-8")
    sweep(tmp_path)
    assert tmp.exists() and len(records()) == 2
    for path in records():
        os.utime(path, (time.time() - 40 * 86400,) * 2)
    sweep(tmp_path)
    assert tmp.exists() and records() == []


def test_sweep_temps_drops_a_record_whose_directory_is_gone_only_after_a_while(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gone = tmp_path / "worktree"
    gone.mkdir()
    killed(gone / "a.json").unlink()
    gone.rmdir()
    sweep(tmp_path)
    assert len(records()) == 2
    for path in records():
        os.utime(path, (time.time() - 40 * 86400,) * 2)
    sweep(tmp_path)
    assert records() == []


def test_create_keeps_an_existing_file_of_the_same_name_and_takes_another(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    names = [temps.temp_name() for _ in range(2)]
    (tmp_path / names[0]).write_text("", encoding="utf-8")
    queue = iter(names)
    monkeypatch.setattr(temps, "temp_name", lambda: next(queue))
    with temps.WriteLog() as log:
        fd, tmp = log.create(tmp_path / "a.json", False)
        os.close(fd)
        assert tmp.name == names[1] and names[0] not in {name for _, name in log._made}
        tmp.unlink()


def test_macos_does_not_overwrite_a_file_at_the_temporary_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    as_macos(monkeypatch)
    monkeypatch.setattr(acc, "set_acl_darwin", lambda dst, src: None)
    users, *_ = names = [temps.temp_name() for _ in range(4)]  # 一時ファイル・入れるディレクトリの順に使う
    (tmp_path / users).write_text("mine", encoding="utf-8")
    queue = iter(names)
    monkeypatch.setattr(temps, "temp_name", lambda: next(queue))
    with temps.WriteLog() as log:
        fd, tmp = log.create(tmp_path / "a.json", True)
        os.close(fd)
        assert tmp.name == names[2] and (tmp_path / users).read_text(encoding="utf-8") == "mine"
        tmp.unlink()
    assert [p.name for p in tmp_path.iterdir()] == [users]


@pytest.mark.parametrize("step", ["empty", "inside", "linked"])
def test_sweep_temps_removes_the_macos_directory_left_at_any_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str) -> None:
    def stop(*args: object) -> None:
        raise KeyboardInterrupt

    # 作った時（macOS の扱い）と片付ける時（Linux の扱い）で、世代の値の取り方をそろえる
    monkeypatch.setattr(acc, "_birth", lambda *a: 1)
    with monkeypatch.context() as m:
        as_macos(m)
        m.setattr(acc, "set_acl_darwin", stop if step == "empty" else lambda dst, src: None)
        if step == "inside":
            m.setattr(os, "link", stop)
        # 強制終了では、後始末が 1 つも動かない
        m.setattr(temps, "remove_temps", lambda paths: None)
        m.setattr(temps, "_remove_dir", lambda path: None)
        m.setattr(temps, "_pid_scope", lambda: "gone")
        log = temps.WriteLog().__enter__()
        if step == "linked":
            os.close(log.create(tmp_path / "a.json", True)[0])
        else:
            with pytest.raises(KeyboardInterrupt):
                log.create(tmp_path / "a.json", True)
    log._file.close()
    log._close(finished=False)
    assert any(p.is_dir() for p in tmp_path.iterdir())
    sweep(tmp_path)
    assert list(tmp_path.iterdir()) == [] and records() == []


def test_read_beneath_reads_a_file_but_no_link_on_the_way(tmp_path: Path) -> None:
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f").write_bytes(b"x")
    (tmp_path / "ld").symlink_to(tmp_path / "d")
    (tmp_path / "d" / "lf").symlink_to(tmp_path / "d" / "f")
    assert acc.read_beneath(tmp_path, "d/f") == b"x"
    for rel in ("ld/f", "d/lf"):
        with pytest.raises(OSError) as err:
            acc.read_beneath(tmp_path, rel)
        assert err.value.errno in (errno.ELOOP, errno.ENOTDIR)


@pytest.mark.parametrize(("tags", "opened"), [({"d": 0xA000000C}, ["d"]), ({"f": 0xA000000C}, ["d", "f"]), ({"d": 0x9000001A}, None)])
def test_read_beneath_on_windows_refuses_a_link_on_the_way_and_reads_from_the_checked_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tags: dict[str, int], opened: list[str] | None
) -> None:
    """親から順に開き、名前を置き換える再解析ポイント（シンボリックリンク 0xA000000C）なら読まない。クラウド同期のものは読む。"""
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f").write_bytes(b"x")
    seen: list[str] = []
    k32 = SimpleNamespace(CloseHandle=lambda h: None)
    monkeypatch.setattr(acc, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(acc, "_win_kernel32", lambda: k32)
    monkeypatch.setattr(acc, "_win_open", lambda k, path, desired: seen.append(Path(path).name) or len(seen))
    monkeypatch.setattr(acc, "_win_attrs", lambda k, h: (0x10 if seen[h - 1] == "d" else 0, tags.get(seen[h - 1], 0)))
    monkeypatch.setattr(acc, "_fd_from_handle", lambda h: os.open(tmp_path / "d" / "f", os.O_RDONLY))
    if opened is None:
        assert acc.read_beneath(tmp_path, "d/f") == b"x" and seen == ["d", "f"]
        return
    with pytest.raises(OSError) as err:
        acc.read_beneath(tmp_path, "d/f")
    assert err.value.errno == errno.ELOOP and seen == opened


class FakeKernel32:
    def __init__(self, handle: int, exit_code: int = 259) -> None:
        self.handle, self.exit_code, self.closed = handle, exit_code, False

    def OpenProcess(self, access: int, inherit: bool, pid: int) -> int:  # noqa: N802
        return self.handle

    def GetExitCodeProcess(self, handle: int, ref: object) -> int:  # noqa: N802
        ref._obj.value = self.exit_code  # type: ignore[attr-defined]
        return 1

    def CloseHandle(self, handle: int) -> None:  # noqa: N802
        self.closed = True


@pytest.mark.parametrize(
    ("handle", "error", "code", "state"),
    [(0, 87, 0, "dead"), (0, 5, 0, "unknown"), (7, 0, 259, "alive"), (7, 0, 0, "dead")],
)
def test_pid_state_on_windows_reads_the_exit_code_and_never_uses_os_kill(
    monkeypatch: pytest.MonkeyPatch, handle: int, error: int, code: int, state: str
) -> None:
    monkeypatch.setattr(os, "kill", lambda *a: pytest.fail("os.kill を使わない"))
    k32 = FakeKernel32(handle, code)
    assert temps._pid_state_windows(4321, k32, lambda: error) == state
    assert k32.closed == bool(handle)


def test_pid_state_takes_the_windows_route_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(temps, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(temps, "_pid_state_windows", lambda pid: "dead")
    monkeypatch.setattr(os, "kill", lambda *a: pytest.fail("os.kill を使わない"))
    assert temps._pid_state(1) == "dead"


def test_pid_state_on_posix_distinguishes_dead_and_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    assert temps._pid_state(os.getpid()) == "alive"

    def kill(pid: int, sig: int) -> None:
        raise {1: ProcessLookupError, 2: PermissionError}[pid]()

    monkeypatch.setattr(os, "kill", kill)
    assert (temps._pid_state(1), temps._pid_state(2)) == ("dead", "alive")


@pytest.mark.parametrize("private", [False, True])
def test_replace_files_does_not_replace_a_link(tmp_path: Path, private: bool) -> None:
    a, _ = two_files(tmp_path)
    link = tmp_path / "link.json"
    link.symlink_to(a)
    with pytest.raises(OSError):
        gw.replace_files([(link, "new")], private=private)
    assert link.is_symlink() and a.read_text(encoding="utf-8") == "a0" and no_temps(tmp_path)


def test_replace_files_does_not_follow_a_link_when_checking_the_expected_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = two_files(tmp_path)
    digest = gw._file_digest(a)
    real = gw._stage_file

    def stage(log, dest, text, private):
        tmp = real(log, dest, text, private)
        b.unlink()
        b.symlink_to(a)  # 一時ファイルを作った後でリンクに替わり、リンク先の本文は前提と同じ
        return tmp

    monkeypatch.setattr(gw, "_stage_file", stage)
    with pytest.raises(gw.ReplaceError) as err:
        gw.replace_files([(b, "b1")], expected={b: digest})
    assert err.value.changed and b.is_symlink()


@pytest.mark.skipif(os.name == "nt", reason="POSIX のモードビット")
@pytest.mark.parametrize("sticks", [True, False])
def test_replace_files_confirms_the_set_id_bit_after_the_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sticks: bool) -> None:
    target = tmp_path / "f.json"
    target.write_text("x", encoding="utf-8")
    target.chmod(0o2755)
    if stat_mode(target) != 0o2755:
        pytest.skip("set-ID ビットを付けられない環境")
    real = os.chmod
    monkeypatch.setattr(os, "chmod", lambda p, m: real(p, m if sticks else m & 0o777))
    if sticks:
        gw.replace_files([(target, "new")])
    else:
        with pytest.raises(OSError):
            gw.replace_files([(target, "new")])
    assert stat_mode(target) == 0o2755
    assert target.read_text(encoding="utf-8") == ("new" if sticks else "x") and no_temps(tmp_path)


def test_a_failed_cleanup_keeps_the_original_error_and_removes_the_rest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = two_files(tmp_path)
    c = tmp_path / "c.json"
    real_replace, real_unlink = os.replace, Path.unlink
    stuck = []

    def replace(src, dst):
        if Path(dst) == b:
            stuck.append(Path(src))
            raise PermissionError("busy")
        real_replace(src, dst)

    def unlink(self, missing_ok=False):
        if self in stuck:
            raise PermissionError("busy")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(gw.ReplaceError) as err:
        gw.replace_files([(a, "a1"), (b, "b1"), (c, "c1")])
    assert (err.value.replaced, err.value.failed) == ([a], b)
    assert [p for p in tmp_path.iterdir() if temps.is_temp(p.name)] == stuck


def as_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (acc, temps):
        monkeypatch.setattr(module, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(acc, "has_acl", lambda fd: False)  # Linux の上では macOS の ACL を読めない
    monkeypatch.setattr(temps, "_process_start", lambda pid: None)  # Linux では macOS の sysctl を呼べない


@pytest.mark.skipif(os.name == "nt", reason="POSIX のモードビット")
def test_restricted_files_on_macos_are_born_in_a_directory_without_an_acl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    as_macos(monkeypatch)
    cleared = []

    def set_acl(dst: Path, src: Path | None) -> None:
        cleared.append((stat.S_ISDIR(os.stat(dst).st_mode), stat_mode(dst), src, list(dst.iterdir()) if dst.is_dir() else None))

    monkeypatch.setattr(acc, "set_acl_darwin", set_acl)
    gw.replace_files([(tmp_path / "log.json", "body")], private=True)
    assert cleared[0] == (True, 0o700, None, [])  # ファイルを作る前に、入れるディレクトリの ACL を外す
    assert [p.name for p in tmp_path.iterdir()] == ["log.json"]


@pytest.mark.parametrize(("ok", "present", "dacl"), [(0, 1, 5), (1, 0, 5), (1, 1, None)])
def test_owner_only_dacl_stops_when_it_cannot_be_taken_out(ok: int, present: int, dacl: int | None) -> None:
    def get(sd, present_ref, dacl_ref, defaulted_ref):
        present_ref._obj.value, dacl_ref._obj.value = present, dacl
        return ok

    with pytest.raises(OSError):
        acc._descriptor_dacl(SimpleNamespace(GetSecurityDescriptorDacl=get), None)


def test_comparable_sddl_keeps_what_decides_the_access() -> None:
    same = acc._comparable_sddl
    assert same("O:BAG:DUD:AI(A;ID;FA;;;SY)") == same("O:BAG:DUD:(A;ID;FA;;;SY)")
    assert same("O:BAG:DUD:PARAI(A;;FA;;;SY)") == "O:BAG:DUD:P(A;;FA;;;SY)"
    assert same("O:BAG:DUD:AI(A;ID;FA;;;SY)") != same("O:BAG:DUD:AI(A;ID;FA;;;SY)(A;ID;FR;;;WD)")


@pytest.mark.parametrize("after", ["same", "wider"])
def test_copy_access_windows_reads_back_and_stops_on_a_difference(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after: str) -> None:
    import ctypes

    adv = SimpleNamespace(GetNamedSecurityInfoW=lambda *a: 0, GetSecurityDescriptorControl=lambda *a: 1, SetNamedSecurityInfoW=lambda *a: 0)
    freed = []
    libs = {"advapi32": adv, "kernel32": SimpleNamespace(LocalFree=freed.append)}
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, use_last_error: libs[name], raising=False)
    answers = iter(["same", after])
    monkeypatch.setattr(acc, "_access_sddl", lambda *a: next(answers))
    if after == "same":
        acc._copy_access_windows(tmp_path / "src", tmp_path / "dst")
    else:
        with pytest.raises(OSError):
            acc._copy_access_windows(tmp_path / "src", tmp_path / "dst")
    assert len(freed) == 2


def test_sweep_temps_removes_only_in_the_directory_the_record_names(tmp_path: Path) -> None:
    """同じ名前・同じ番号でも、記録したディレクトリの実体と違う場所にあれば消さない。"""
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    tmp = killed(a / "x.json")
    moved = b / tmp.name
    os.rename(tmp, moved)  # 番号は変わらない
    sweep(b)
    assert moved.exists()


@pytest.mark.parametrize("birth", [7, None])
def test_sweep_temps_keeps_a_file_born_at_another_time_or_without_a_birth_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, birth: int | None
) -> None:
    """番号が再利用された別の実体（作成時刻が違う）と、作成時刻を持たないファイルシステムのものは消さない。"""
    if birth is None:
        monkeypatch.setattr(acc, "_birth", lambda *a: None)
    tmp = killed(tmp_path / "x.json")
    if birth is not None:
        monkeypatch.setattr(acc, "_birth", lambda *a: birth)
    sweep(tmp_path)
    assert tmp.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX のモードビット")
def test_sweep_temps_does_not_trust_records_others_could_write(tmp_path: Path) -> None:
    tmp = killed(tmp_path / "x.json")
    own = temps._write_log_dir(prepare=True)
    own.chmod(0o770)
    sweep(tmp_path)
    assert tmp.exists() and records()
    own.chmod(0o700)
    sweep(tmp_path)
    assert not tmp.exists() and records() == []


def test_sweep_temps_tells_a_reused_pid_by_the_start_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    left = killed(tmp_path / "a.json", scope="here", start="100")
    gone = killed(tmp_path / "b.json", scope="here", start="200")
    monkeypatch.setattr(temps, "_pid_scope", lambda: "here")
    monkeypatch.setattr(temps, "_pid_state", lambda pid: "alive")
    monkeypatch.setattr(temps, "_process_start", lambda pid: "100")
    sweep(tmp_path)
    assert left.exists() and not gone.exists()


def test_sweep_temps_reads_the_records_once_for_many_directories(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dirs = [tmp_path / name for name in "abc"]
    for d in dirs:
        d.mkdir()
    tmps = [killed(d / "x.json") for d in dirs]
    real, calls = acc.PrivateDir.listdir, []
    monkeypatch.setattr(acc.PrivateDir, "listdir", lambda own: (calls.append(own), real(own))[1])
    temps.sweep_temps([(os.listdir(d), d) for d in dirs])
    assert len(calls) == 1 and not any(t.exists() for t in tmps)


def test_macos_keeps_a_file_that_another_user_put_in_the_directory_before_the_acl_was_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    as_macos(monkeypatch)
    names = [temps.temp_name() for _ in range(4)]  # 一時ファイル・入れるディレクトリの順に使う
    put: list[Path] = []

    def set_acl(dst: Path, src: Path | None) -> None:
        if not put:  # ACL を外す前に、ほかの利用者が中に同じ名前のファイルを置いた
            put.append(dst / names[0])
            put[0].write_text("theirs", encoding="utf-8")

    monkeypatch.setattr(acc, "set_acl_darwin", set_acl)
    queue = iter(names)
    monkeypatch.setattr(temps, "temp_name", lambda: next(queue))
    with temps.WriteLog() as log:
        fd, tmp = log.create(tmp_path / "a.json", True)
        os.close(fd)
        tmp.unlink()
    assert tmp.name == names[2] and put[0].read_text(encoding="utf-8") == "theirs"


@pytest.mark.skipif(os.name == "nt", reason="POSIX のモードビット")
@pytest.mark.parametrize(("mode", "left"), [(0o777, True), (0o1777, False), (0o755, False)])
def test_sweep_temps_removes_only_where_others_cannot_rename_the_name(tmp_path: Path, mode: int, left: bool) -> None:
    """ほかの利用者が名前を差し替えられるディレクトリでは、確かめた後に名前を替えられるので消さない（sticky なら消す）。"""
    shared = tmp_path / "shared"
    shared.mkdir()
    tmp = killed(shared / "x.json")
    shared.chmod(mode)
    sweep(shared)
    assert tmp.exists() is left


@pytest.mark.skipif(os.name == "nt", reason="POSIX のモードビット")
def test_sweep_temps_removes_a_temporary_file_it_cannot_read(tmp_path: Path) -> None:
    """既存のファイルに合わせて読む権限の無いモードになった一時ファイルも、開かずに確かめて消す。"""
    tmp = killed(tmp_path / "x.json")
    tmp.chmod(0o200)
    sweep(tmp_path)
    assert not tmp.exists() and records() == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX のモードビット")
def test_write_log_writes_no_record_where_others_could_write(tmp_path: Path) -> None:
    own = temps._write_log_dir(prepare=True)
    own.chmod(0o770)
    with temps.WriteLog() as log:
        assert log._file is None
    assert [p for p in own.iterdir() if p.suffix == ".jsonl"] == []
    own.chmod(0o700)


def test_read_dir_beneath_on_windows_opens_the_parents_once_for_many_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "d").mkdir()
    for name in ("f", "g"):
        (tmp_path / "d" / name).write_bytes(name.encode())
    seen: list[str] = []
    monkeypatch.setattr(acc, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(acc, "_win_kernel32", lambda: SimpleNamespace(CloseHandle=lambda h: None))
    monkeypatch.setattr(acc, "_win_open", lambda k, path, desired: seen.append(path) or len(seen))
    monkeypatch.setattr(acc, "_win_attrs", lambda k, h: (0x10 if h == 1 else 0, 0))
    monkeypatch.setattr(acc, "_fd_from_handle", lambda h: os.open(seen[h - 1], os.O_RDONLY))
    got: list[bytes] = []
    acc.read_dir_beneath(tmp_path, "d", ["f", "g"], got.append)
    assert got == [b"f", b"g"]
    assert [Path(p).name for p in seen] == ["d", "f", "g"]


def test_sweep_temps_keeps_reading_the_records_it_checked_even_if_the_directory_is_swapped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """確かめた後に記録の保存先の名前を差し替えられても、確かめた実体の記録だけを読む。"""
    other = tmp_path / "other"
    other.mkdir()
    killed(other / "x.json")
    victim = tmp_path / temps.temp_name()
    victim.write_text("mine", encoding="utf-8")
    own = temps._write_log_dir(prepare=True)
    (name,) = [p.name for p in own.iterdir() if p.suffix == ".jsonl"]
    dfd = os.open(tmp_path, os.O_RDONLY)
    try:
        ident = {k: v for k, v in acc.temp_identity_at(dfd, victim.name).items() if k != "mode"}
    finally:
        os.close(dfd)
    forged = json.dumps({"pid": 1, "scope": None}) + "\n"
    forged += json.dumps({"dir": str(tmp_path), "key": list(temps._dir_key(tmp_path)), "name": victim.name, "id": ident}) + "\n"
    real = temps._lock_record

    def swap_then_lock(pinned: acc.PrivateDir, lock: str) -> int | None:
        if not (own.parent / "moved").exists():
            own.rename(own.parent / "moved")
            own.mkdir(mode=0o700)
            (own / name).write_text(forged, encoding="ascii")
        return real(pinned, lock)

    monkeypatch.setattr(temps, "_lock_record", swap_then_lock)
    sweep(tmp_path)
    assert victim.read_text(encoding="utf-8") == "mine"


def test_sweep_temps_keeps_files_of_a_record_written_before_the_birth_time_was_recorded(tmp_path: Path) -> None:
    """作成時刻を書く前の形の記録（`gen` を持ち `birth` を持たない）は、止まらずに読み、削除の根拠にしない。"""
    tmp = killed(tmp_path / "x.json")
    record = next(p for p in records() if p.suffix == ".jsonl")
    lines = [json.loads(line) for line in record.read_text(encoding="ascii").splitlines()]
    for line in lines[1:]:
        if line.get("id"):
            line["id"] = {"dev": line["id"]["dev"], "ino": line["id"]["ino"], "gen": None, "uid": line["id"]["uid"]}
    record.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="ascii")
    sweep(tmp_path)
    assert tmp.exists() and records()


class FakeVolume:
    """`_win_identity` が呼ぶ kernel32 の関数の代わり。"""

    def __init__(self, fs: str) -> None:
        self.fs = fs

    def GetVolumeInformationByHandleW(self, handle, name, size, serial, length, flags, fs, fs_size) -> int:  # noqa: N802
        fs.value = self.fs
        return 1

    def GetFileInformationByHandle(self, handle, info) -> int:  # noqa: N802
        info[7], info[11], info[12] = 5, 1, 2
        return 1


@pytest.mark.parametrize(("fs", "ino"), [("NTFS", (1 << 32) | 2), ("FAT32", None), ("exFAT", None)])
def test_win_identity_gives_no_identity_on_a_file_system_that_reuses_file_ids(fs: str, ino: int | None) -> None:
    got = acc._win_identity(FakeVolume(fs), 1)
    assert (got and got["ino"]) == ino


@pytest.mark.parametrize("ident", [None, {"dev": 5, "ino": 7, "gen": None, "uid": None}])
def test_check_windows_does_not_trust_a_record_without_the_file_system(monkeypatch: pytest.MonkeyPatch, ident) -> None:
    """作れたと記録できなかったものと、旧い形の記録（`fs` が無い）は、止まらずに `unknown` にして消さない。"""
    monkeypatch.setattr(acc, "_win_kernel32", lambda: SimpleNamespace(CloseHandle=lambda h: None))
    monkeypatch.setattr(acc, "_win_open", lambda k, path, desired: 1)
    monkeypatch.setattr(acc, "_win_attrs", lambda k, h: (0, 0))
    monkeypatch.setattr(acc, "_win_identity", lambda k, h: {"fs": "NTFS", "dev": 5, "ino": 7, "birth": None, "uid": None})
    assert acc.check_windows(Path("x"), ident, delete=True) == "unknown"
