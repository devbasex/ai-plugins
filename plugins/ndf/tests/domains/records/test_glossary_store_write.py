"""用語集のストアの書き込み（#2884）。一時ファイルを作って名前を変え、アクセス権を保ち、残りを片付ける。"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.domains.records import glossary_store as gs


@pytest.mark.skipif(os.name == "nt", reason="POSIX のモードビット")
def test_replace_files_keeps_the_mode_of_an_existing_file_and_follows_umask_for_a_new_one(tmp_path: Path) -> None:
    old = tmp_path / "old.json"
    old.write_text("x", encoding="utf-8")
    old.chmod(0o640)
    new = tmp_path / "new.json"
    previous = os.umask(0o027)
    try:
        gs.replace_files([(old, "a"), (new, "b")])
    finally:
        os.umask(previous)
    assert stat_mode(old) == 0o640
    assert stat_mode(new) == 0o640  # 0o666 & ~0o027
    assert old.read_text(encoding="utf-8") == "a"
    assert [p.name for p in tmp_path.iterdir() if gs.is_temp(p.name)] == []


def stat_mode(path: Path) -> int:
    return os.stat(path).st_mode & 0o7777


@pytest.mark.skipif(os.name == "nt", reason="POSIX のモードビット")
def test_replace_files_private_writes_only_for_the_owner(tmp_path: Path) -> None:
    target = tmp_path / "log.json"
    target.write_text("x", encoding="utf-8")
    target.chmod(0o644)
    gs.replace_files([(target, "a")], private=True)
    assert stat_mode(target) == 0o600


@pytest.mark.skipif(os.name == "nt" or len(os.getgroups()) < 2, reason="別のグループへ属している利用者だけ")
def test_replace_files_keeps_the_group_of_an_existing_file(tmp_path: Path) -> None:
    target = tmp_path / "f.json"
    target.write_text("x", encoding="utf-8")
    other = next(g for g in os.getgroups() if g != os.stat(target).st_gid)
    os.chown(target, -1, other)
    gs.replace_files([(target, "a")])
    assert os.stat(target).st_gid == other


def test_replace_files_copies_access_before_the_body_is_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "f.json"
    target.write_text("x", encoding="utf-8")
    seen = []

    def fake(src: Path, dst: Path) -> None:
        seen.append((src, dst.stat().st_size))

    monkeypatch.setattr(gs, "_copy_access", fake)
    gs.replace_files([(target, "body")])
    assert seen == [(target, 0)]


def test_replace_files_does_not_copy_access_for_a_new_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gs, "_copy_access", lambda s, d: pytest.fail("呼ばない"))
    gs.replace_files([(tmp_path / "new.json", "a")])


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
    gs._copy_access(src, dst)
    assert acls[str(dst)] == b"ACL-BYTES" and not removed
    del acls[str(src)]  # 元に ACL が無く、一時ファイルには引き継いだ ACL がある
    gs._copy_access(src, dst)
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
        gs._copy_access(src, dst)


def two_files(tmp_path: Path) -> tuple[Path, Path]:
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text("a0", encoding="utf-8")
    b.write_text("b0", encoding="utf-8")
    return a, b


def no_temps(tmp_path: Path) -> bool:
    return not [p for p in tmp_path.iterdir() if gs.is_temp(p.name)]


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
        monkeypatch.setattr(gs, "_copy_access", fail_second)
    else:
        monkeypatch.setattr(os, "chown", fail_second, raising=False)
        monkeypatch.setattr(gs, "_copy_access", lambda s, d: None)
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
        gs.replace_files([(a, "a1"), (b, "b1")])
    assert (a.read_text(encoding="utf-8"), b.read_text(encoding="utf-8")) == ("a0", "b0")
    assert no_temps(tmp_path)


def test_replace_files_reports_the_failed_rename_and_keeps_the_renamed_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = two_files(tmp_path)
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda s, d: real(s, d) if Path(d) == a else (_ for _ in ()).throw(PermissionError("busy")))
    with pytest.raises(gs.ReplaceError) as err:
        gs.replace_files([(a, "a1"), (b, "b1")])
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
    with pytest.raises(gs.ReplaceError) as err:
        gs.replace_files([(a, "a1"), (b, "b1")], expected={a: digest("a0"), b: digest("b0")})
    assert err.value.changed and err.value.failed == b and err.value.replaced == [a]
    assert b.read_text(encoding="utf-8") == "edited"
    assert no_temps(tmp_path)


def test_make_private_on_windows_is_called_before_the_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(gs, "_open_restricted_windows", lambda p: os.open(p, gs._CREATE_FLAGS, 0o600))
    monkeypatch.setattr(gs, "_make_private_windows", lambda p: seen.append(p.stat().st_size))
    gs.replace_files([(tmp_path / "log.json", "body")], private=True)
    assert seen == [0]


def test_make_private_stops_when_it_cannot_be_done(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(path: Path) -> None:
        raise OSError(5, "denied")

    monkeypatch.setattr(gs, "_make_private", fail)
    with pytest.raises(OSError):
        gs.replace_files([(tmp_path / "log.json", "body")], private=True)
    assert list(tmp_path.iterdir()) == []


def test_is_temp_matches_only_the_name_replace_files_makes() -> None:
    assert gs.is_temp(gs.temp_name())
    assert gs.is_temp(".tmp-1234567-0123abcd-0123456789abcdef.tmp")
    for name in ("a.tmp", ".tmp-1-0123abcd.tmp", ".tmp-1-XYZ-0123456789abcdef.tmp", "x.json"):
        assert not gs.is_temp(name)


def name_of(pid: int, monkeypatch: pytest.MonkeyPatch) -> str:
    with monkeypatch.context() as m:
        m.setattr(os, "getpid", lambda: pid)
        return gs.temp_name()


def test_sweep_temps_removes_only_the_files_of_dead_processes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    states = {111: "dead", 222: "alive", 333: "unknown", os.getpid(): "dead"}
    monkeypatch.setattr(gs, "_pid_scope", lambda: "here")
    monkeypatch.setattr(gs, "_pid_state", lambda pid: states[pid])
    dead, *kept = [name_of(pid, monkeypatch) for pid in states]
    kept += ["keep.json", ".tmp-111-zz.tmp"]
    for n in [dead, *kept]:
        (tmp_path / n).write_text("", encoding="utf-8")
    gs.sweep_temps([dead, *kept], tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(kept)


@pytest.mark.parametrize("scopes", [("other-container", "here"), (None, None), (None, "here"), ("here", None)])
def test_sweep_temps_keeps_files_made_in_another_or_unknown_pid_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scopes: tuple[str | None, str | None]
) -> None:
    monkeypatch.setattr(gs, "_pid_state", lambda pid: "dead")
    monkeypatch.setattr(gs, "_pid_scope", lambda: scopes[0])
    name = name_of(111, monkeypatch)
    monkeypatch.setattr(gs, "_pid_scope", lambda: scopes[1])
    (tmp_path / name).write_text("", encoding="utf-8")
    gs.sweep_temps([name], tmp_path)
    assert (tmp_path / name).exists()


def test_sweep_temps_keeps_a_users_file_of_the_same_shape_and_anything_but_a_regular_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gs, "_pid_state", lambda pid: "dead")
    monkeypatch.setattr(gs, "_pid_scope", lambda: "here")
    users, link = ".tmp-111-0123abcd-0123456789abcdef.tmp", name_of(111, monkeypatch)
    (tmp_path / users).write_text("mine", encoding="utf-8")
    (tmp_path / link).symlink_to(tmp_path / users)
    gs.sweep_temps([users, link], tmp_path)
    assert (tmp_path / users).exists() and (tmp_path / link).is_symlink()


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
    assert gs._pid_state_windows(4321, k32, lambda: error) == state
    assert k32.closed == bool(handle)


def test_pid_state_takes_the_windows_route_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(gs, "_pid_state_windows", lambda pid: "dead")
    monkeypatch.setattr(os, "kill", lambda *a: pytest.fail("os.kill を使わない"))
    assert gs._pid_state(1) == "dead"


def test_pid_state_on_posix_distinguishes_dead_and_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    assert gs._pid_state(os.getpid()) == "alive"

    def kill(pid: int, sig: int) -> None:
        raise {1: ProcessLookupError, 2: PermissionError}[pid]()

    monkeypatch.setattr(os, "kill", kill)
    assert (gs._pid_state(1), gs._pid_state(2)) == ("dead", "alive")


@pytest.mark.parametrize("private", [False, True])
def test_replace_files_does_not_replace_a_link(tmp_path: Path, private: bool) -> None:
    a, _ = two_files(tmp_path)
    link = tmp_path / "link.json"
    link.symlink_to(a)
    with pytest.raises(OSError):
        gs.replace_files([(link, "new")], private=private)
    assert link.is_symlink() and a.read_text(encoding="utf-8") == "a0" and no_temps(tmp_path)


def test_replace_files_does_not_follow_a_link_when_checking_the_expected_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = two_files(tmp_path)
    digest = gs._file_digest(a)
    real = gs._stage_file

    def stage(dest, text, private):
        tmp = real(dest, text, private)
        b.unlink()
        b.symlink_to(a)  # 一時ファイルを作った後でリンクに替わり、リンク先の本文は前提と同じ
        return tmp

    monkeypatch.setattr(gs, "_stage_file", stage)
    with pytest.raises(gs.ReplaceError) as err:
        gs.replace_files([(b, "b1")], expected={b: digest})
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
        gs.replace_files([(target, "new")])
    else:
        with pytest.raises(OSError):
            gs.replace_files([(target, "new")])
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
    with pytest.raises(gs.ReplaceError) as err:
        gs.replace_files([(a, "a1"), (b, "b1"), (c, "c1")])
    assert (err.value.replaced, err.value.failed) == ([a], b)
    assert [p for p in tmp_path.iterdir() if gs.is_temp(p.name)] == stuck


@pytest.mark.skipif(os.name == "nt", reason="POSIX のモードビット")
def test_restricted_files_on_macos_are_born_in_a_directory_without_an_acl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    cleared = []

    def set_acl(dst: Path, src: Path | None) -> None:
        cleared.append((stat.S_ISDIR(os.stat(dst).st_mode), stat_mode(dst), src, list(dst.iterdir()) if dst.is_dir() else None))

    monkeypatch.setattr(gs, "_set_acl_darwin", set_acl)
    gs.replace_files([(tmp_path / "log.json", "body")], private=True)
    assert cleared[0] == (True, 0o700, None, [])  # ファイルを作る前に、入れるディレクトリの ACL を外す
    assert [p.name for p in tmp_path.iterdir()] == ["log.json"]


@pytest.mark.parametrize(("ok", "present", "dacl"), [(0, 1, 5), (1, 0, 5), (1, 1, None)])
def test_owner_only_dacl_stops_when_it_cannot_be_taken_out(ok: int, present: int, dacl: int | None) -> None:
    def get(sd, present_ref, dacl_ref, defaulted_ref):
        present_ref._obj.value, dacl_ref._obj.value = present, dacl
        return ok

    with pytest.raises(OSError):
        gs._descriptor_dacl(SimpleNamespace(GetSecurityDescriptorDacl=get), None)


def test_comparable_sddl_keeps_what_decides_the_access() -> None:
    same = gs._comparable_sddl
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
    monkeypatch.setattr(gs, "_access_sddl", lambda *a: next(answers))
    if after == "same":
        gs._copy_access_windows(tmp_path / "src", tmp_path / "dst")
    else:
        with pytest.raises(OSError):
            gs._copy_access_windows(tmp_path / "src", tmp_path / "dst")
    assert len(freed) == 2
