"""`worker_paths` の作業ディレクトリの中の名前の読み書き（`entry_state`・`read_file`・`write_file`・`staged_write`・`remove_file`）。"""

from __future__ import annotations

import errno
import os
import stat
import struct
from pathlib import Path

import pytest

from ndf.contracts import worker_paths, worker_paths_swap


def test_entry_state_none_for_missing_and_stat_for_regular_file(workdir):
    d, _ = workdir
    (d / "f").write_text("abc", encoding="utf-8")
    (d / "empty").write_text("", encoding="utf-8")
    with worker_paths.open_workdir(d) as wd:
        assert worker_paths.entry_state(wd, "none") is None
        assert worker_paths.entry_state(wd, "f").st_size == 3
        assert worker_paths.entry_state(wd, "empty").st_size == 0


def _make_entries(d: Path, outside: Path) -> None:
    (d / "sym").symlink_to(outside)
    (d / "dangling").symlink_to(d / "nowhere")
    os.link(outside, d / "hard")
    (d / "dir").mkdir()
    os.mkfifo(d / "fifo")


@pytest.mark.parametrize(
    ("name", "kind"),
    [("sym", "symlink"), ("dangling", "symlink"), ("hard", "hardlink"), ("dir", "directory"), ("fifo", "other")],
)
def test_entry_state_rejects_links_and_non_regular_files(workdir, name, kind):
    d, outside = workdir
    _make_entries(d, outside)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnsafe) as e:
        worker_paths.entry_state(wd, name)
    assert (e.value.name, e.value.kind) == (name, kind)
    assert isinstance(e.value, worker_paths.EntryError)


def test_read_file_returns_text_none_or_empty(workdir):
    d, _ = workdir
    (d / "f").write_text("中身", encoding="utf-8")
    (d / "empty").write_text("", encoding="utf-8")
    with worker_paths.open_workdir(d) as wd:
        assert worker_paths.read_file(wd, "f") == "中身"
        assert worker_paths.read_file(wd, "none") is None
        assert worker_paths.read_file(wd, "empty") == ""


@pytest.mark.parametrize(
    ("name", "kind"),
    [("sym", "symlink"), ("dangling", "symlink"), ("hard", "hardlink"), ("dir", "directory"), ("fifo", "other")],
)
def test_read_file_rejects_links_without_returning_target(workdir, name, kind):
    d, outside = workdir
    _make_entries(d, outside)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnsafe) as e:
        worker_paths.read_file(wd, name)
    assert (e.value.name, e.value.kind) == (name, kind)
    assert "利用者の中身" not in str(e.value)


def test_read_file_wraps_bad_utf8_as_unreadable(workdir):
    d, _ = workdir
    (d / "bad").write_bytes(b"\xff\xfe")
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnreadable) as e:
        worker_paths.read_file(wd, "bad")
    assert e.value.name == "bad" and e.value.reason


@pytest.mark.skipif(os.geteuid() == 0, reason="root はアクセス権を無視する")
def test_read_file_wraps_open_error_as_unreadable(workdir):
    d, _ = workdir
    (d / "locked").write_text("x", encoding="utf-8")
    (d / "locked").chmod(0o000)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnreadable) as e:
        worker_paths.read_file(wd, "locked")
    assert e.value.reason == os.strerror(13)


def test_read_file_reads_opened_inode_after_name_swap(workdir, monkeypatch):
    d, outside = workdir
    (d / "f").write_text("開いた中身", encoding="utf-8")
    real_fstat = os.fstat

    def swap_then_fstat(fd):
        if (d / "f").is_file() and not (d / "f").is_symlink():
            (d / "f").rename(d / "kept")
            (d / "f").symlink_to(outside)
        return real_fstat(fd)

    with worker_paths.open_workdir(d) as wd:
        monkeypatch.setattr(os, "fstat", swap_then_fstat)
        text = worker_paths.read_file(wd, "f")
    assert text == "開いた中身"
    assert (d / "f").is_symlink()


def test_write_file_creates_and_replaces_with_new_inode(workdir):
    d, _ = workdir
    (d / "old").write_text("前", encoding="utf-8")
    before = (d / "old").stat().st_ino
    with worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "new", "作った")
        worker_paths.write_file(wd, "old", "後")
        worker_paths.write_file(wd, "empty", "")
    assert (d / "new").read_text(encoding="utf-8") == "作った"
    assert (d / "old").read_text(encoding="utf-8") == "後"
    assert (d / "old").stat().st_ino != before
    assert (d / "empty").stat().st_size == 0
    assert sorted(p.name for p in d.iterdir()) == ["empty", "new", "old"]


def test_write_file_owner_only_places_0600_without_inheriting_the_old_mode(workdir):
    d, _ = workdir
    (d / "old").write_text("前", encoding="utf-8")
    (d / "old").chmod(0o644)
    with worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "old", "後", owner_only=True)
        worker_paths.write_file(wd, "new", "作った", owner_only=True)
    assert [stat.S_IMODE((d / n).stat().st_mode) for n in ("old", "new")] == [0o600, 0o600]
    assert (d / "old").read_text(encoding="utf-8") == "後"


@pytest.mark.parametrize(("name", "kind"), [("sym", "symlink"), ("hard", "hardlink")])
def test_write_file_rejects_links_and_keeps_target(workdir, name, kind):
    d, outside = workdir
    _make_entries(d, outside)
    mtime = outside.stat().st_mtime_ns
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnsafe) as e:
        worker_paths.write_file(wd, name, "書き換え")
    assert e.value.kind == kind
    assert outside.read_text(encoding="utf-8") == "利用者の中身"
    assert outside.stat().st_mtime_ns == mtime


def test_write_file_replaces_name_swapped_to_link_after_check(workdir, monkeypatch):
    d, outside = workdir
    real_entry_state = worker_paths.entry_state

    def check_then_swap(wd, name):
        st = real_entry_state(wd, name)
        (d / name).symlink_to(outside)
        return st

    monkeypatch.setattr(worker_paths, "entry_state", check_then_swap)
    with worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "f", "新")
    assert outside.read_text(encoding="utf-8") == "利用者の中身"
    assert not (d / "f").is_symlink()
    assert (d / "f").read_text(encoding="utf-8") == "新"


def test_write_file_publishes_written_inode_even_if_temp_name_is_swapped(workdir, monkeypatch):
    d, _ = workdir
    real_replace = os.replace

    def swap_then_replace(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
        (tmp,) = (p for p in d.iterdir() if p.name.startswith("."))
        tmp.rename(d / "moved")
        tmp.mkdir()
        (tmp / "data").write_text("差し替え", encoding="utf-8")
        try:
            real_replace(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
        finally:
            (tmp / "data").unlink()
            tmp.rmdir()
            (d / "moved").rename(tmp)

    monkeypatch.setattr(os, "replace", swap_then_replace)
    with worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "f", "書いた")
    assert (d / "f").read_text(encoding="utf-8") == "書いた"
    assert [p.name for p in d.iterdir()] == ["f"]


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="記述子から今の名前を引けない")
def test_write_file_removes_temp_dir_moved_to_another_name(workdir, monkeypatch):
    d, _ = workdir
    real_replace = os.replace

    def move_then_replace(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
        (tmp,) = (p for p in d.iterdir() if p.name.startswith("."))
        tmp.rename(d / "moved")
        real_replace(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(os, "replace", move_then_replace)
    with worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "f", "書いた")
    assert (d / "f").read_text(encoding="utf-8") == "書いた"
    assert [p.name for p in d.iterdir()] == ["f"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root はアクセス権を無視する")
def test_write_file_keeps_swapped_dir_when_temp_dir_cannot_be_opened(workdir, monkeypatch):
    d, _ = workdir
    real_mkdir = os.mkdir
    swapped = []

    def mkdir_then_swap(path, mode=0o777, *, dir_fd=None):
        real_mkdir(path, mode, dir_fd=dir_fd)
        (d / path).rename(d / "moved")
        real_mkdir(d / path, 0o000)
        swapped.append(d / path)

    monkeypatch.setattr(os, "mkdir", mkdir_then_swap)
    try:
        with worker_paths.open_workdir(d) as wd, pytest.raises(PermissionError):
            worker_paths.write_file(wd, "f", "新")
        assert swapped[0].is_dir()
    finally:
        for p in swapped:
            p.rmdir()


@pytest.mark.skipif(os.geteuid() == 0, reason="root はアクセス権を無視する")
def test_write_file_refuses_read_only_file(workdir):
    d, _ = workdir
    (d / "ro").write_text("読み取り専用", encoding="utf-8")
    (d / "ro").chmod(0o444)
    ino = (d / "ro").stat().st_ino
    with worker_paths.open_workdir(d) as wd, pytest.raises(PermissionError):
        worker_paths.write_file(wd, "ro", "書き換え")
    assert (d / "ro").read_text(encoding="utf-8") == "読み取り専用"
    assert (d / "ro").stat().st_ino == ino
    assert [p.name for p in d.iterdir()] == ["ro"]


def test_write_file_failure_leaves_no_temp_and_keeps_original(workdir, monkeypatch):
    d, _ = workdir
    (d / "f").write_text("元", encoding="utf-8")

    def fail(*args, **kwargs):
        raise OSError(28, os.strerror(28))

    monkeypatch.setattr(os, "replace", fail)
    with worker_paths.open_workdir(d) as wd, pytest.raises(OSError):
        worker_paths.write_file(wd, "f", "新")
    assert (d / "f").read_text(encoding="utf-8") == "元"
    assert [p.name for p in d.iterdir()] == ["f"]


def test_staged_write_publishes_only_after_the_body_and_not_when_it_raises(workdir):
    d, _ = workdir
    (d / "f").write_text("元", encoding="utf-8")
    with worker_paths.open_workdir(d) as wd:
        with worker_paths.staged_write(wd, "f", "新"):
            assert (d / "f").read_text(encoding="utf-8") == "元"
        assert (d / "f").read_text(encoding="utf-8") == "新"
        with pytest.raises(OSError), worker_paths.staged_write(wd, "f", "後"):
            raise OSError(28, os.strerror(28))
    assert (d / "f").read_text(encoding="utf-8") == "新"
    assert [p.name for p in d.iterdir()] == ["f"]


def test_write_file_returns_after_publish_even_if_temp_dir_cleanup_fails(workdir, monkeypatch):
    d, _ = workdir
    (d / "f").write_text("元", encoding="utf-8")

    def fail(*args, **kwargs):
        raise OSError(16, os.strerror(16))

    monkeypatch.setattr(os, "rmdir", fail)
    with worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "f", "新")
    assert (d / "f").read_text(encoding="utf-8") == "新"
    (tmp,) = (p for p in d.iterdir() if p.name != "f")
    assert list(tmp.iterdir()) == []


def test_write_file_rejects_temp_dir_that_is_not_private(workdir, monkeypatch):
    d, _ = workdir
    real_mkdir = os.mkdir

    def mkdir_then_widen(path, mode=0o777, *, dir_fd=None):
        real_mkdir(path, mode, dir_fd=dir_fd)
        os.chmod(path, 0o755, dir_fd=dir_fd)

    monkeypatch.setattr(os, "mkdir", mkdir_then_widen)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnsafe) as e:
        worker_paths.write_file(wd, "f", "新")
    assert e.value.kind == "other"
    (kept,) = (p for p in d.iterdir() if p.name.startswith(".ndf-"))
    assert kept.is_dir()
    assert not (d / "f").exists()


def test_write_file_accepts_temp_dir_inheriting_setgid(workdir, monkeypatch):
    d, _ = workdir
    real_mkdir = os.mkdir

    def mkdir_with_setgid(path, mode=0o777, *, dir_fd=None):
        real_mkdir(path, mode, dir_fd=dir_fd)
        os.chmod(path, 0o2700, dir_fd=dir_fd)

    monkeypatch.setattr(os, "mkdir", mkdir_with_setgid)
    with worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "f", "新")
    assert (d / "f").read_text(encoding="utf-8") == "新"
    assert [p.name for p in d.iterdir()] == ["f"]


def test_write_file_keeps_data_in_swapped_temp_dir_when_check_fails(workdir, monkeypatch):
    d, _ = workdir
    real_mkdir = os.mkdir

    def mkdir_then_swap(path, mode=0o777, *, dir_fd=None):
        real_mkdir(path, mode, dir_fd=dir_fd)
        (d / path).rename(d / "moved")
        real_mkdir(d / path, 0o755)
        (d / path).chmod(0o755)
        (d / path / "data").write_text("別の手の中身", encoding="utf-8")

    monkeypatch.setattr(os, "mkdir", mkdir_then_swap)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnsafe):
        worker_paths.write_file(wd, "f", "新")
    (swapped,) = (p for p in d.iterdir() if p.name.startswith(".ndf-"))
    assert (swapped / "data").read_text(encoding="utf-8") == "別の手の中身"
    assert not (d / "f").exists()


@pytest.mark.parametrize("name", ["", ".", "..", "sub/f", "../outside.txt"])
@pytest.mark.parametrize(
    "call",
    [
        lambda wd, name: worker_paths.entry_state(wd, name),
        lambda wd, name: worker_paths.read_file(wd, name),
        lambda wd, name: worker_paths.write_file(wd, name, "新"),
        lambda wd, name: worker_paths.remove_file(wd, name),
    ],
    ids=["entry_state", "read_file", "write_file", "remove_file"],
)
def test_file_operations_reject_names_that_are_not_one_entry(workdir, name, call):
    d, outside = workdir
    (d / "sub").mkdir()
    (d / "sub" / "f").write_text("下の中身", encoding="utf-8")
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnsafe) as e:
        call(wd, name)
    assert e.value.kind == "other"
    assert outside.read_text(encoding="utf-8") == "利用者の中身"
    assert (d / "sub" / "f").read_text(encoding="utf-8") == "下の中身"


def test_file_operations_reject_absolute_path(workdir):
    d, outside = workdir
    with worker_paths.open_workdir(d) as wd:
        for call in (worker_paths.read_file, worker_paths.remove_file):
            with pytest.raises(worker_paths.EntryUnsafe):
                call(wd, str(outside))
        with pytest.raises(worker_paths.EntryUnsafe):
            worker_paths.write_file(wd, str(outside), "新")
    assert outside.read_text(encoding="utf-8") == "利用者の中身"


def test_write_file_keeps_temp_dir_it_cannot_open(workdir, monkeypatch):
    d, _ = workdir
    real_open = os.open

    def fail_on_temp(path, flags, mode=0o777, *, dir_fd=None):
        if str(path).startswith(".ndf-"):
            raise OSError(40, os.strerror(40))
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", fail_on_temp)
    with worker_paths.open_workdir(d) as wd, pytest.raises(OSError):
        worker_paths.write_file(wd, "f", "新")
    # 開けなければ作ったディレクトリだと確かめられないので、名前を消さずに残す（詳細設計の書き込みの手順 4）
    left = list(d.iterdir())
    assert len(left) == 1 and left[0].name.startswith(".ndf-") and left[0].is_dir()


def test_remove_file_removes_then_reports_absent(workdir):
    d, _ = workdir
    (d / "f").write_text("x", encoding="utf-8")
    with worker_paths.open_workdir(d) as wd:
        assert worker_paths.remove_file(wd, "f") == "removed"
        assert worker_paths.remove_file(wd, "f") == "absent"
        assert worker_paths.remove_file(wd, "none") == "absent"
    assert list(d.iterdir()) == []


@pytest.mark.parametrize(("name", "kind"), [("sym", "symlink"), ("hard", "hardlink")])
def test_remove_file_keeps_link_and_target_when_link_at_check(workdir, name, kind):
    d, outside = workdir
    _make_entries(d, outside)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnsafe) as e:
        worker_paths.remove_file(wd, name)
    assert e.value.kind == kind
    assert os.path.lexists(d / name)
    assert outside.read_text(encoding="utf-8") == "利用者の中身"


def test_remove_file_removes_link_name_swapped_after_check(workdir, monkeypatch):
    d, outside = workdir
    (d / "f").write_text("x", encoding="utf-8")
    real_entry_state = worker_paths.entry_state

    def check_then_swap(wd, name):
        st = real_entry_state(wd, name)
        (d / name).unlink()
        (d / name).symlink_to(outside)
        return st

    monkeypatch.setattr(worker_paths, "entry_state", check_then_swap)
    with worker_paths.open_workdir(d) as wd:
        assert worker_paths.remove_file(wd, "f") == "removed"
    assert not os.path.lexists(d / "f")
    assert outside.read_text(encoding="utf-8") == "利用者の中身"


@pytest.mark.parametrize("mode", [0o775, 0o777])
def test_write_file_writes_into_shared_directory_without_sticky_bit(workdir, mode):
    d, _ = workdir
    d.chmod(mode)
    with worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "f", "新")
    assert (d / "f").read_text(encoding="utf-8") == "新"
    assert [p.name for p in d.iterdir()] == ["f"]


def test_write_file_accepts_shared_directory_with_sticky_bit(workdir):
    d, _ = workdir
    d.chmod(0o1777)
    with worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "f", "新")
    assert (d / "f").read_text(encoding="utf-8") == "新"
    assert [p.name for p in d.iterdir()] == ["f"]


def test_reset_keeps_the_previous_report_when_a_sticky_directory_refuses_the_prompt(tmp_path, monkeypatch):
    # sticky bit の共有の保存先では、ほかの利用者のファイルはグループで書き込めても置き換えを拒まれる。
    # 消す前に止まり、前の報告・完了マーカー・結果ファイルを残す（PR 4307 の r3-1）
    d = tmp_path / "shared"
    d.mkdir()
    paths = worker_paths.report_paths(d, "w", resolve=False)
    for path, text in ((paths.report, "前の報告"), (paths.done, ""), (paths.result, "{}"), (paths.prompt, "前の起動指示")):
        path.write_text(text, encoding="utf-8")
    d.chmod(0o1755)
    with worker_paths.open_workdir(d) as wd:
        worker_paths.check_writable(wd, paths.prompt.name)  # 自分のファイルは sticky でも置き換えられる
        monkeypatch.setattr(os, "geteuid", lambda: os.stat(d).st_uid + 1)  # ほかの利用者として確かめる
        with pytest.raises(PermissionError):
            worker_paths.reset_report(wd, paths, write=((paths.prompt.name, "新しい起動指示"),))
    assert paths.report.read_text(encoding="utf-8") == "前の報告"
    assert paths.done.exists() and paths.result.read_text(encoding="utf-8") == "{}"


def test_reset_restores_the_previous_report_when_the_prompt_is_refused_after_the_checks(tmp_path, monkeypatch):
    # 書き込み可否の確かめを通っても、拡張 ACL のある起動指示は置き換えを拒まれる。退けた完了マーカーと結果ファイルを
    # 元へ戻し、報告も置き換えない（PR 4307 の r5-2）
    d = tmp_path / "shared"
    d.mkdir()
    paths = worker_paths.report_paths(d, "w", resolve=False)
    for path, text in ((paths.report, "前の報告"), (paths.done, ""), (paths.result, "{}"), (paths.prompt, "前の起動指示")):
        path.write_text(text, encoding="utf-8")
    real_refuse = worker_paths._refuse_acl

    def refuse_prompt(wd, name, existing):
        if name == paths.prompt.name:
            raise worker_paths.EntryUnsafe(name, "acl")
        return real_refuse(wd, name, existing)

    monkeypatch.setattr(worker_paths, "_refuse_acl", refuse_prompt)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnsafe):
        worker_paths.reset_report(wd, paths, write=((paths.prompt.name, "新しい起動指示"),))
    assert paths.report.read_text(encoding="utf-8") == "前の報告"
    assert paths.done.exists() and paths.result.read_text(encoding="utf-8") == "{}"
    assert paths.prompt.read_text(encoding="utf-8") == "前の起動指示"
    assert sorted(p.name for p in d.iterdir()) == sorted(p.name for p in paths)


def test_read_file_owned_refuses_a_file_others_can_write(tmp_path, monkeypatch):
    (tmp_path / "v").write_text("値", encoding="utf-8")
    (tmp_path / "v").chmod(0o664)
    with worker_paths.open_workdir(tmp_path) as wd:
        assert worker_paths.read_file(wd, "v") == "値"
        with pytest.raises(worker_paths.EntryUnsafe, match="foreign"):
            worker_paths.read_file(wd, "v", owned=True)
        (tmp_path / "v").chmod(0o644)
        assert worker_paths.read_file(wd, "v", owned=True) == "値"
        monkeypatch.setattr(os, "geteuid", lambda: os.stat(tmp_path / "v").st_uid + 1)  # ほかの利用者が置いたファイル
        with pytest.raises(worker_paths.EntryUnsafe, match="foreign"):
            worker_paths.read_file(wd, "v", owned=True)


def test_check_writable_passes_another_users_file_in_a_directory_without_the_sticky_bit(tmp_path, monkeypatch):
    d = tmp_path / "plain"
    d.mkdir()
    (d / "w.prompt.md").write_text("", encoding="utf-8")
    with worker_paths.open_workdir(d) as wd:
        monkeypatch.setattr(os, "geteuid", lambda: os.stat(d).st_uid + 1)
        worker_paths.check_writable(wd, "w.prompt.md")


def test_reset_restores_the_done_marker_when_the_result_cannot_be_retired(tmp_path, monkeypatch):
    # sticky bit の保存先で結果ファイルだけをほかの利用者が持つと、結果ファイルを退けられない。退けた完了マーカーを
    # 元へ戻して止まり、前の報告を残す（PR 4307 の r4-1）
    d = tmp_path / "shared"
    d.mkdir()
    paths = worker_paths.report_paths(d, "w", resolve=False)
    for path, text in ((paths.report, "前の報告"), (paths.done, ""), (paths.result, "{}")):
        path.write_text(text, encoding="utf-8")
    real_rename = os.rename

    def refuse_result(src, dst, **kwargs):
        if src == paths.result.name:
            raise PermissionError(errno.EPERM, os.strerror(errno.EPERM))
        return real_rename(src, dst, **kwargs)

    with worker_paths.open_workdir(d) as wd:
        monkeypatch.setattr(os, "rename", refuse_result)
        with pytest.raises(PermissionError):
            worker_paths.reset_report(wd, paths)
    assert paths.done.exists() and paths.result.read_text(encoding="utf-8") == "{}"
    assert paths.report.read_text(encoding="utf-8") == "前の報告"
    assert sorted(p.name for p in d.iterdir()) == sorted(p.name for p in (paths.report, paths.done, paths.result))


# --- #3877 r1: 置き換えたファイルのアクセス権 ---------------------------------------------------------


def test_write_file_keeps_the_mode_and_group_of_a_replaced_file(workdir):
    d, _ = workdir
    (d / "r").write_text("前", encoding="utf-8")
    (d / "r").chmod(0o640)
    before = (d / "r").stat()
    with worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "r", "後")
        worker_paths.write_file(wd, "new", "作った")
    after = (d / "r").stat()
    assert (after.st_mode & 0o7777, after.st_gid) == (0o640, before.st_gid) and after.st_ino != before.st_ino
    assert (d / "new").stat().st_mode & 0o777 == 0o600


# --- #3877 r3: 所有者を保てない置き換え・長い名前・退けた名前の戻し ------------------------------------


@pytest.mark.parametrize("field", ["uid", "gid"])
def test_write_file_stops_before_replacing_when_the_owner_or_group_cannot_be_kept(workdir, monkeypatch, field):
    # 別の利用者のファイルをグループの書き込み権限で置き換えると、所有者の権限が別の利用者に当たる。公開する前に止める
    d, _ = workdir
    (d / "r").write_text("前", encoding="utf-8")
    (d / "r").chmod(0o620)
    real_entry_state = worker_paths.entry_state

    def other_owner(wd, name):
        st = real_entry_state(wd, name)
        if st is None or name != "r":
            return st
        values = list(st[:10])
        values[4 if field == "uid" else 5] += 1
        return os.stat_result(values)

    def refuse(*args, **kwargs):
        raise PermissionError(errno.EPERM, "refused")

    monkeypatch.setattr(worker_paths, "entry_state", other_owner)
    monkeypatch.setattr(worker_paths.os, "fchown", refuse)
    with pytest.raises(worker_paths.EntryUnsafe) as e, worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "r", "後")
    assert e.value.kind == "owner"
    assert (d / "r").read_text(encoding="utf-8") == "前" and [p.name for p in d.iterdir()] == ["r"]


def test_write_file_accepts_a_name_at_the_length_limit(workdir):
    # 一時ディレクトリの名前は出力名の長さに依らないので、上限ちょうどの名前も書ける
    d, _ = workdir
    name = "a" * os.pathconf(d, "PC_NAME_MAX")
    with worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, name, "中身")
    assert (d / name).read_text(encoding="utf-8") == "中身" and [p.name for p in d.iterdir()] == [name]


def test_staged_write_restores_retired_names_when_publishing_fails(workdir, monkeypatch):
    d, _ = workdir
    for name, text in (("f", "前"), ("done", ""), ("result", "{}")):
        (d / name).write_text(text, encoding="utf-8")

    def fail(*args, **kwargs):
        raise PermissionError(errno.EPERM, "sticky")

    with worker_paths.open_workdir(d) as wd:
        with worker_paths.staged_write(wd, "f", "", retire=("done", "result", "none")) as actions:
            assert actions == {"done": "removed", "result": "removed", "none": "absent"}
            assert not (d / "done").exists() and not (d / "result").exists()
        assert sorted(p.name for p in d.iterdir()) == ["f"]
        (d / "done").write_text("", encoding="utf-8")
        (d / "result").write_text("{}", encoding="utf-8")
        monkeypatch.setattr(os, "replace", fail)
        with pytest.raises(PermissionError), worker_paths.staged_write(wd, "f", "後", retire=("done", "result")):
            pass
    assert (d / "f").read_text(encoding="utf-8") == "" and (d / "result").read_text(encoding="utf-8") == "{}"
    assert sorted(p.name for p in d.iterdir()) == ["done", "f", "result"]


def test_staged_write_keeps_a_retired_name_whose_place_was_taken(workdir):
    # #3877 r4: 退けた後に別の手が同じ名前へ書いたら、古いもので上書きせずに回収先を知らせる
    d, _ = workdir
    (d / "f").write_text("前", encoding="utf-8")
    (d / "done").write_text("古い", encoding="utf-8")
    (d / "result").write_text("{}", encoding="utf-8")
    with worker_paths.open_workdir(d) as wd:
        with pytest.raises(worker_paths.RetiredKept) as e, worker_paths.staged_write(wd, "f", "", retire=("done", "result")):
            (d / "done").write_text("新しい", encoding="utf-8")
            raise OSError(28, os.strerror(28))
    assert isinstance(e.value.__cause__, OSError)
    ((name, kept),) = e.value.left
    assert name == "done" and kept.read_text(encoding="utf-8") == "古い" and str(kept) in str(e.value)
    assert (d / "done").read_text(encoding="utf-8") == "新しい" and (d / "result").read_text(encoding="utf-8") == "{}"
    assert (d / "f").read_text(encoding="utf-8") == "前"


def _leftovers(d: Path) -> list[str]:
    return sorted(p.name for p in d.iterdir())


def test_replace_unchanged_replaces_only_what_was_read(workdir):
    d, _ = workdir
    (d / "f").write_text("前", encoding="utf-8")
    with worker_paths.open_workdir(d) as wd:
        worker_paths_swap.replace_unchanged(wd, "f", "前".encode(), "後")
        with pytest.raises(worker_paths_swap.ContentChanged):
            worker_paths_swap.replace_unchanged(wd, "f", "前".encode(), "さらに後")
    assert (d / "f").read_text(encoding="utf-8") == "後"
    assert _leftovers(d) == ["f"]


def _hook_exchange(monkeypatch, *, before=None, after=None, fail_after: bool = False):
    """`replace_unchanged` の入れ替え（`_exchange`）の最初の 1 回の前後で、別の手の保存を挟む。"""
    real = worker_paths_swap._exchange
    calls = []

    def hooked(src_dir_fd, src, dst_dir_fd, dst):
        calls.append(dst)
        if len(calls) == 1 and before is not None:
            before()
        real(src_dir_fd, src, dst_dir_fd, dst)
        if len(calls) == 1 and after is not None:
            after()
        if len(calls) == 1 and fail_after:
            raise KeyboardInterrupt  # 入れ替えた直後に止められた

    monkeypatch.setattr(worker_paths_swap, "_exchange", hooked)
    return calls


@pytest.mark.parametrize("when", ["before", "after"])
def test_replace_unchanged_keeps_a_save_through_an_open_descriptor(workdir, monkeypatch, when):
    # エディタが前から開いている記述子へ上書き保存した内容は、入れ替えの前でも後でも、古い読みからの本文で消さない（PR 4831 r3-1）
    d, _ = workdir
    (d / "f").write_text("前", encoding="utf-8")
    held = os.open(d / "f", os.O_WRONLY)

    def save():
        os.pwrite(held, "保存".encode(), 0)

    _hook_exchange(monkeypatch, **{when: save})
    try:
        with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths_swap.ContentChanged):
            worker_paths_swap.replace_unchanged(wd, "f", "前".encode(), "後")
    finally:
        os.close(held)
    assert (d / "f").read_text(encoding="utf-8") == "保存"
    assert _leftovers(d) == ["f"]


def test_replace_unchanged_keeps_a_save_that_moved_a_new_file_in(workdir, monkeypatch):
    # 入れ替えた後に別のファイルを同じ名前へ移して保存されたら、その保存を残し、外した側の回収先を知らせる（PR 4831 r3-6）
    d, _ = workdir
    (d / "f").write_text("前", encoding="utf-8")

    def save():
        (d / "f.new").write_text("保存した", encoding="utf-8")
        os.replace(d / "f.new", d / "f")

    def edit_old():
        (tmp,) = [p for p in d.iterdir() if p.name.startswith(".ndf-")]
        (tmp / "data").write_text("前に足した", encoding="utf-8")
        save()

    _hook_exchange(monkeypatch, after=edit_old)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.RetiredKept) as e:
        worker_paths_swap.replace_unchanged(wd, "f", "前".encode(), "後")
    assert isinstance(e.value.__cause__, worker_paths_swap.ContentChanged)
    ((name, kept),) = e.value.left
    assert name == "f" and kept.read_text(encoding="utf-8") == "前に足した"
    assert (d / "f").read_text(encoding="utf-8") == "保存した"


def test_replace_unchanged_stops_when_access_was_narrowed(workdir, monkeypatch):
    # 本文を変えずに閲覧権限を絞った保存が間に入れば、古い権限で公開せずに絞った状態を保つ（PR 4831 r3-4）
    d, _ = workdir
    (d / "f").write_text("前", encoding="utf-8")
    os.chmod(d / "f", 0o640)
    _hook_exchange(monkeypatch, before=lambda: os.chmod(d / "f", 0o600))
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths_swap.ContentChanged):
        worker_paths_swap.replace_unchanged(wd, "f", "前".encode(), "後")
    assert (d / "f").read_text(encoding="utf-8") == "前"
    assert stat.S_IMODE((d / "f").stat().st_mode) == 0o600
    assert _leftovers(d) == ["f"]


def test_replace_unchanged_leaves_the_plan_readable_when_stopped(workdir, monkeypatch):
    # 入れ替えた直後に止められても、元の名前から読め、外した側は回収先を知らせて残す（PR 4831 r3-2・r3-3）
    d, _ = workdir
    (d / "f").write_text("前", encoding="utf-8")
    seen = []
    _hook_exchange(monkeypatch, before=lambda: seen.append((d / "f").read_text(encoding="utf-8")), fail_after=True)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.RetiredKept) as e:
        worker_paths_swap.replace_unchanged(wd, "f", "前".encode(), "後")
    assert isinstance(e.value.__cause__, KeyboardInterrupt)
    assert seen == ["前"] and (d / "f").read_text(encoding="utf-8") == "後"
    ((_, kept),) = e.value.left
    assert kept.read_text(encoding="utf-8") == "前"


def _retire_then_take_the_place(d: Path, *, rename_tmp: bool):
    """`done` を退けた後に同じ名前へ新しいファイルを書き、本体を失敗させる（`rename_tmp` なら一時ディレクトリも改名する）。"""
    (d / "f").write_text("前", encoding="utf-8")
    (d / "done").write_text("古い", encoding="utf-8")
    with worker_paths.open_workdir(d) as wd:
        with pytest.raises(worker_paths.RetiredKept) as e, worker_paths.staged_write(wd, "f", "", retire=("done",)):
            if rename_tmp:
                (tmp,) = [p for p in d.iterdir() if p.name.startswith(".ndf-")]
                tmp.rename(d / "moved")
            (d / "done").write_text("新しい", encoding="utf-8")
            raise OSError(28, os.strerror(28))
    return e.value


def test_retired_kept_names_where_the_temp_dir_is_now(workdir):
    # #3877 r5: 回収先は記述子から引いた今の場所で、作った時点のパスではない
    d, _ = workdir
    err = _retire_then_take_the_place(d, rename_tmp=True)
    ((name, kept),) = err.left
    assert name == "done" and kept is not None and kept.parent.name == "moved" and kept.read_text(encoding="utf-8") == "古い"
    assert (d / "done").read_text(encoding="utf-8") == "新しい"


def test_retired_kept_is_not_hidden_by_a_cleanup_failure(workdir, monkeypatch):
    # #3877 r5: 一時ファイルを消せなくても、回収先を持つ例外を呼び出し元へ返す
    d, _ = workdir
    real_unlink = os.unlink

    def refuse_data(path, *, dir_fd=None):
        if path == "data":
            raise OSError(errno.EIO, "refused")
        return real_unlink(path, dir_fd=dir_fd)

    monkeypatch.setattr(os, "unlink", refuse_data)
    err = _retire_then_take_the_place(d, rename_tmp=False)
    ((name, kept),) = err.left
    assert name == "done" and kept is not None and kept.read_text(encoding="utf-8") == "古い"


# --- #3877 r6: 拡張 ACL のある既存のファイルは ACL をコピーせずに置き換えない -------------------------------


def _acl(*entries: tuple[int, int, int]) -> bytes:
    """`system.posix_acl_access` の値（バージョン 2 と、タグ・権限・識別子の並び）。"""
    return struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *e) for e in entries)


def _set_acl(path: Path) -> None:
    """所有者のほかに別の利用者が読める ACL を付ける。対応しないファイルシステムならテストを飛ばす。"""
    undefined = 0xFFFFFFFF
    acl = _acl((0x01, 6, undefined), (0x02, 4, os.geteuid() + 1), (0x04, 0, undefined), (0x10, 4, undefined), (0x20, 0, undefined))
    try:
        os.setxattr(path, "system.posix_acl_access", acl)
    except OSError:
        pytest.skip("このファイルシステムは POSIX ACL に対応しない")


@pytest.mark.skipif(not hasattr(os, "setxattr"), reason="POSIX ACL を設定できない")
def test_write_file_refuses_to_replace_a_file_that_has_an_extended_acl(workdir):
    d, _ = workdir
    (d / "r").write_text("前", encoding="utf-8")
    (d / "r").chmod(0o640)
    _set_acl(d / "r")
    before = (d / "r").stat()
    with pytest.raises(worker_paths.EntryUnsafe) as e, worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "r", "後")
    assert e.value.kind == "acl"
    after = (d / "r").stat()
    assert (d / "r").read_text(encoding="utf-8") == "前" and after.st_ino == before.st_ino
    assert [p.name for p in d.iterdir()] == ["r"]


@pytest.mark.skipif(not hasattr(os, "setxattr"), reason="POSIX ACL を設定できない")
def test_write_file_replaces_a_file_without_an_acl_and_drops_the_inherited_one(workdir):
    d, _ = workdir
    undefined = 0xFFFFFFFF
    # 所有者は rwx（一時ディレクトリが x を失うとその中にファイルを作れない）、別の利用者は読めるという既定の ACL
    default = _acl((0x01, 7, undefined), (0x02, 4, os.geteuid() + 1), (0x04, 0, undefined), (0x10, 4, undefined), (0x20, 0, undefined))
    try:
        os.setxattr(d, "system.posix_acl_default", default)  # 下に作るファイルが継ぐ既定の ACL
    except OSError:
        pytest.skip("このファイルシステムは POSIX ACL に対応しない")
    (d / "r").write_text("前", encoding="utf-8")
    os.removexattr(d / "r", "system.posix_acl_access")
    (d / "r").chmod(0o640)
    with worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "r", "後")
    with pytest.raises(OSError) as e:
        os.getxattr(d / "r", "system.posix_acl_access")
    assert e.value.errno == errno.ENODATA
    assert (d / "r").stat().st_mode & 0o777 == 0o640 and (d / "r").read_text(encoding="utf-8") == "後"


def _as_macos(monkeypatch):
    # macOS には O_PATH も os.getxattr も os.removexattr も無い
    monkeypatch.delattr(os, "O_PATH", raising=False)
    monkeypatch.setattr(worker_paths.sys, "platform", "darwin")


def test_write_file_replaces_a_file_without_an_acl_on_macos(workdir, monkeypatch):
    # 書き込み専用で開いた既存のファイルの記述子を acl_get_fd_np へ渡す経路で置き換える
    d, _ = workdir
    (d / "r").write_text("前", encoding="utf-8")
    (d / "r").chmod(0o640)
    _as_macos(monkeypatch)
    seen = []
    monkeypatch.setattr(worker_paths, "_has_acl_darwin", lambda fd: seen.append(os.fstat(fd).st_ino) or False)
    before = (d / "r").stat().st_ino
    with worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "r", "後")
    assert before in seen
    assert (d / "r").read_text(encoding="utf-8") == "後" and (d / "r").stat().st_mode & 0o777 == 0o640


def test_write_file_refuses_on_macos_when_the_file_has_an_acl(workdir, monkeypatch):
    d, _ = workdir
    (d / "r").write_text("前", encoding="utf-8")
    before = (d / "r").stat().st_ino
    _as_macos(monkeypatch)
    monkeypatch.setattr(worker_paths, "_has_acl_darwin", lambda fd: os.fstat(fd).st_ino == before)
    with pytest.raises(worker_paths.EntryUnsafe) as e, worker_paths.open_workdir(d) as wd:
        worker_paths.write_file(wd, "r", "後")
    assert e.value.kind == "acl"
    assert (d / "r").read_text(encoding="utf-8") == "前" and [p.name for p in d.iterdir()] == ["r"]


class _FakeDarwinAcl:
    """一時ファイルが親から ACL を継いだ macOS の libc。`acl_set_fd_np` が成功すれば項目が消える。"""

    def __init__(self, before: int, *, set_result: int) -> None:
        self.before, self.set_result, self.set_on, self.dropped = before, set_result, [], False

    def has_acl(self, fd: int) -> bool:
        return os.fstat(fd).st_ino != self.before and not self.dropped

    def acl_init(self, count: int) -> int:
        return 1

    def acl_set_fd_np(self, fd: int, acl: int, kind: int) -> int:
        self.set_on.append(os.fstat(fd).st_ino)
        self.dropped = self.set_result == 0
        return self.set_result

    def acl_free(self, acl: int) -> None:
        pass


@pytest.mark.parametrize("set_result", [0, -1])
def test_write_file_drops_the_inherited_acl_on_macos_or_refuses_to_publish(workdir, monkeypatch, set_result):
    d, _ = workdir
    (d / "r").write_text("前", encoding="utf-8")
    before = (d / "r").stat().st_ino
    _as_macos(monkeypatch)
    fake = _FakeDarwinAcl(before, set_result=set_result)
    monkeypatch.setattr(worker_paths, "_has_acl_darwin", fake.has_acl)
    monkeypatch.setattr(worker_paths, "_darwin_acl_lib", lambda: fake)
    with worker_paths.open_workdir(d) as wd:
        if set_result == 0:
            worker_paths.write_file(wd, "r", "後")
        else:
            with pytest.raises(worker_paths.EntryUnsafe) as e:
                worker_paths.write_file(wd, "r", "後")
            assert e.value.kind == "acl"
    assert fake.set_on and before not in fake.set_on  # 外すのは一時ファイルだけで、置き換える前のファイルに触れない
    assert (d / "r").read_text(encoding="utf-8") == ("後" if set_result == 0 else "前")
    assert [p.name for p in d.iterdir()] == ["r"]


def test_read_file_owned_refuses_a_file_with_an_extended_acl_on_macos(tmp_path, monkeypatch):
    # PR 4307 の r6-5: macOS の拡張 ACL はモードと別にほかの利用者へ書き込みを許せるので、開いた記述子で確かめる
    (tmp_path / "v").write_text("値", encoding="utf-8")
    (tmp_path / "v").chmod(0o644)
    before = (tmp_path / "v").stat().st_ino
    with worker_paths.open_workdir(tmp_path) as wd:
        _as_macos(monkeypatch)
        monkeypatch.setattr(worker_paths, "_has_acl_darwin", lambda fd: os.fstat(fd).st_ino == before)
        with pytest.raises(worker_paths.EntryUnsafe, match="foreign"):
            worker_paths.read_file(wd, "v", owned=True)
        assert worker_paths.read_file(wd, "v") == "値"


def test_read_bytes_returns_the_raw_content_or_none(workdir):
    d, _ = workdir
    (d / "a").write_bytes(b"\xff\r\n")
    with worker_paths.open_workdir(d) as wd:
        assert worker_paths.read_bytes(wd, "a") == b"\xff\r\n"
        assert worker_paths.read_bytes(wd, "none") is None


def test_read_bytes_rejects_a_link(workdir):
    d, outside = workdir
    (d / "a").symlink_to(outside)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnsafe):
        worker_paths.read_bytes(wd, "a")


def test_read_bytes_trusted_refuses_a_special_file_without_opening_it(workdir, monkeypatch):
    # 開くだけで副作用があり得る特殊ファイルは、開く前に拒む（デバイスは作れないので FIFO で確かめる）
    d, _ = workdir
    os.mkfifo(d / "a")
    monkeypatch.setattr(worker_paths, "_open_file", lambda *a: pytest.fail("開いた"))
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnsafe, match="other"):
        worker_paths.read_bytes(wd, "a", trusted=True)


def test_read_bytes_trusted_does_not_open_a_name_that_was_absent(workdir, monkeypatch):
    d, _ = workdir
    monkeypatch.setattr(worker_paths, "_open_file", lambda *a: pytest.fail("開いた"))
    with worker_paths.open_workdir(d) as wd:
        assert worker_paths.read_bytes(wd, "none", trusted=True) is None


def test_read_bytes_trusted_refuses_a_file_others_may_write_or_with_an_acl(workdir, monkeypatch):
    d, _ = workdir
    (d / "a").write_bytes(b"x")
    (d / "a").chmod(0o666)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnsafe, match="foreign"):
        worker_paths.read_bytes(wd, "a", trusted=True)
    (d / "a").chmod(0o644)
    monkeypatch.setattr(worker_paths, "has_acl", lambda fd: True)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.EntryUnsafe, match="acl"):
        worker_paths.read_bytes(wd, "a", trusted=True)


@pytest.mark.skipif(not hasattr(os, "getxattr"), reason="Linux の POSIX ACL")
def test_has_acl_reads_the_opened_file_and_assumes_one_when_unknown(workdir, monkeypatch):
    _, outside = workdir
    fd = os.open(outside, os.O_RDONLY)
    try:
        assert worker_paths.has_acl(fd) is False

        def refused(*args, **kwargs):
            raise OSError(errno.EACCES, "denied")

        monkeypatch.setattr(os, "getxattr", refused)
        assert worker_paths.has_acl(fd) is True
    finally:
        os.close(fd)


def test_open_existing_subdir_opens_without_creating_or_following_a_link(workdir):
    d, _ = workdir
    (d / "sub").mkdir()
    (d / "link").symlink_to(d / "sub")
    with worker_paths.open_workdir(d) as wd:
        with worker_paths.open_existing_subdir(wd, "sub") as sub:
            assert sub.path == d / "sub"
        with pytest.raises(FileNotFoundError):
            with worker_paths.open_existing_subdir(wd, "none"):
                pass
        with pytest.raises(worker_paths.EntryUnsafe, match="symlink"):
            with worker_paths.open_existing_subdir(wd, "link"):
                pass
    assert not (d / "none").exists()
