"""名前が読んだときのままのときだけ入れ替える `replace_unchanged`（`ndf.contracts.worker_paths_swap`）のテスト。

`test_worker_paths.py` が行数の上限を超えるため、入れ替えの部品のテストをここへ分けた。
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

from ndf.contracts import worker_paths, worker_paths_swap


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


def test_replace_unchanged_does_not_report_success_when_a_save_moved_in_without_editing_the_old(workdir, monkeypatch):
    # 外した側に編集が入らなくても、入れ替えた後に別のファイルを名前へ移す保存が入れば成功を返さない（PR 4831 r1-5）
    d, _ = workdir
    (d / "f").write_text("前", encoding="utf-8")

    def save():
        (d / "f.new").write_text("保存した", encoding="utf-8")
        os.replace(d / "f.new", d / "f")

    _hook_exchange(monkeypatch, after=save)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.RetiredKept) as e:
        worker_paths_swap.replace_unchanged(wd, "f", "前".encode(), "後")
    assert isinstance(e.value.__cause__, worker_paths_swap.ContentChanged)
    ((_, kept),) = e.value.left
    assert kept.read_text(encoding="utf-8") == "前"
    assert (d / "f").read_text(encoding="utf-8") == "保存した"


def test_leftovers_finds_an_interrupted_swap_of_the_name_and_drops_it(workdir, monkeypatch):
    # 入れ替えた直後に止まった残りは、目印から名前ごとに見つかり、照らした後に消せる（PR 4831 r1-6）
    d, _ = workdir
    (d / "f").write_text("前", encoding="utf-8")
    _hook_exchange(monkeypatch, fail_after=True)
    with worker_paths.open_workdir(d) as wd:
        with pytest.raises(worker_paths.RetiredKept):
            worker_paths_swap.replace_unchanged(wd, "f", "前".encode(), "後")
        assert worker_paths_swap.interrupted_swaps(wd, "g") == []
        (left,) = worker_paths_swap.interrupted_swaps(wd, "f")
        assert left.data == "前".encode() and left.path.read_text(encoding="utf-8") == "前"
        worker_paths_swap.drop_interrupted(wd, left)
        assert worker_paths_swap.interrupted_swaps(wd, "f") == []
    assert _leftovers(d) == ["f"]


def test_tmp_location_on_macos_reads_the_path_of_the_descriptor(workdir, monkeypatch):
    # macOS では /proc/self/fd が無いので F_GETPATH で今のパスを引き、同じ inode かを照らして返す（PR 4831 r1-8）
    import fcntl

    d, _ = workdir
    (d / "t").mkdir()
    fd = os.open(d / "t", os.O_RDONLY | os.O_DIRECTORY)
    try:
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(os, "readlink", lambda *a, **k: (_ for _ in ()).throw(OSError(2, "no /proc")))
        monkeypatch.setattr(fcntl, "fcntl", lambda f, cmd, buf: os.fsencode(str(d / "t")).ljust(len(buf), b"\0"), raising=False)
        assert worker_paths._tmp_location(fd) == d / "t"
        monkeypatch.setattr(fcntl, "fcntl", lambda f, cmd, buf: os.fsencode(str(d)).ljust(len(buf), b"\0"), raising=False)
        assert worker_paths._tmp_location(fd) is None
    finally:
        os.close(fd)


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
