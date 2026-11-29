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


def test_leftover_of_a_swap_is_found_by_the_name_and_dropped(workdir, monkeypatch):
    # 入れ替えた直後に止まった残りは、名前から決まる場所で見つかり、照らした後に消せる（PR 4831 r1-6・r2-8）
    d, _ = workdir
    (d / "f").write_text("前", encoding="utf-8")
    _hook_exchange(monkeypatch, fail_after=True)
    with worker_paths.open_workdir(d) as wd:
        with pytest.raises(worker_paths.RetiredKept):
            worker_paths_swap.replace_unchanged(wd, "f", "前".encode(), "後")
        assert worker_paths_swap.interrupted_swap(wd, "g") is None
        left = worker_paths_swap.interrupted_swap(wd, "f")
        assert left.kind == "swapped" and left.data == "前".encode() and left.path.read_text(encoding="utf-8") == "前"
        assert worker_paths_swap.drop_interrupted(wd, left) is True
        assert worker_paths_swap.interrupted_swap(wd, "f") is None
    assert _leftovers(d) == ["f"]


def _skip_cleanup(monkeypatch):
    """強制終了の代わりに、復旧用のディレクトリの後始末を飛ばす（記述子だけ閉じる）。"""
    monkeypatch.setattr(worker_paths_swap, "_clean_swap_dir", lambda wd, fd, *a, **k: os.close(fd))


def test_output_left_while_preparing_is_dropped_without_asking(workdir, monkeypatch):
    # 新しい内容を書いている途中で止まった残りは、入れ替えで外れた計画と見分け、打ち直したときに自分で片付ける（PR 4831 r2-5）
    d, _ = workdir
    (d / "f").write_text("前", encoding="utf-8")
    _skip_cleanup(monkeypatch)

    def partial(wd, fd, name, data, existing):
        os.write(fd, data[:1])
        os.close(fd)
        raise KeyboardInterrupt

    monkeypatch.setattr(worker_paths_swap, "_fill_data", partial)
    with worker_paths.open_workdir(d) as wd:
        with pytest.raises(KeyboardInterrupt):
            worker_paths_swap.replace_unchanged(wd, "f", "前".encode(), "後")
        assert worker_paths_swap.interrupted_swap(wd, "f") is None
    assert _leftovers(d) == ["f"] and (d / "f").read_text(encoding="utf-8") == "前"


def test_folder_left_while_cleaning_up_is_dropped(workdir):
    # 後始末は data・記録・ディレクトリの順なので、記録が残る間に止まった残りは打ち直したときに見つかって片付く（PR 4831 r2-7）
    d, _ = workdir
    (d / "f").write_text("前", encoding="utf-8")
    left = d / worker_paths_swap.recovery_dirname("f")
    left.mkdir(mode=0o700)
    (left / "record").write_bytes(b"ndf-replace-unchanged 1\nf\n1 2\n")
    with worker_paths.open_workdir(d) as wd:
        assert worker_paths_swap.interrupted_swap(wd, "f") is None
    assert _leftovers(d) == ["f"]


def test_empty_folder_without_a_record_is_kept(workdir):
    # 中身の無いディレクトリは NDF が作ったと示す記録が無いので、名前とオーナーが合っても消さない（PR 4831 r3-2）
    d, _ = workdir
    left = d / worker_paths_swap.recovery_dirname("f")
    left.mkdir(mode=0o700)
    with worker_paths.open_workdir(d) as wd:
        assert worker_paths_swap.interrupted_swap(wd, "f").kind == "unknown"
    assert left.is_dir()


@pytest.mark.parametrize("record", [b"", b"ndf-replace"])
def test_folder_with_a_record_lacking_the_header_is_dropped_only_when_tracked(workdir, tmp_path, record):
    # 先頭行を書き終えていない記録（空を含む）は作ったのが NDF か利用者かを見分けられないので、
    # 受け持ちの一覧に無ければ消さず、一覧にあるときだけ片付ける（PR 4831 r12-3）
    d, _ = workdir
    locks = tmp_path / "locks"
    left = d / worker_paths_swap.recovery_dirname("f")
    left.mkdir(mode=0o700)
    (left / "record").write_bytes(record)
    with worker_paths.open_workdir(d) as wd:
        with worker_paths_swap.swap_lock(wd, "f", locks) as guard:
            assert worker_paths_swap.interrupted_swap(wd, "f", guard=guard).kind == "unknown"
        assert (left / "record").read_bytes() == record
        _marked_by_killed_run(wd, locks, "f", left)
        with worker_paths_swap.swap_lock(wd, "f", locks) as guard:
            assert worker_paths_swap.interrupted_swap(wd, "f", guard=guard) is None
    assert _leftovers(d) == []
    assert _leftovers(locks) == []


def test_short_write_of_the_record_stops_before_the_swap(workdir, monkeypatch):
    # 記録を書き終えられなければ入れ替えへ進まず、計画を変えずに失敗し、復旧用のディレクトリも残さない（PR 4831 r12-4）
    d, _ = workdir
    (d / "f").write_text("前", encoding="utf-8")
    real = os.write

    def short(fd, data):
        if bytes(data).startswith(b"ndf-replace-unchanged"):
            return real(fd, bytes(data)[:-1])
        return real(fd, data)

    monkeypatch.setattr(worker_paths_swap.os, "write", short)
    calls = _hook_exchange(monkeypatch)
    with worker_paths.open_workdir(d) as wd, pytest.raises(OSError):
        worker_paths_swap.replace_unchanged(wd, "f", "前".encode(), "後")
    assert calls == []
    assert (d / "f").read_text(encoding="utf-8") == "前"
    assert _leftovers(d) == ["f"]


@pytest.mark.parametrize("with_data", [False, True])
def test_record_cut_in_the_inode_line_is_dropped_only_when_tracked(workdir, tmp_path, with_data):
    # 短い書き込みで inode の行が切れた記録は、入れ替えの前に止まったものなので、受け持ちの一覧で NDF が作ったと
    # 確かめられ、`data` が無いか切れた行の指す inode なら、打ち直したときに片付ける（PR 4831 r14-3・r14-4・r14-5）
    d, _ = workdir
    locks = tmp_path / "locks"
    left = d / worker_paths_swap.recovery_dirname("f")
    left.mkdir(mode=0o700)
    cut = b"1"
    if with_data:
        (left / "data").write_bytes(b"")
        cut = f"{(left / 'data').stat().st_dev} {(left / 'data').stat().st_ino}".encode()[:-1]
    (left / "record").write_bytes(b"ndf-replace-unchanged 1\nf\n" + cut)
    with worker_paths.open_workdir(d) as wd:
        with worker_paths_swap.swap_lock(wd, "f", locks) as guard:
            assert worker_paths_swap.interrupted_swap(wd, "f", guard=guard).kind == "unknown"
        assert left.is_dir()
        _marked_by_killed_run(wd, locks, "f", left)
        with worker_paths_swap.swap_lock(wd, "f", locks) as guard:
            assert worker_paths_swap.interrupted_swap(wd, "f", guard=guard) is None
    assert _leftovers(d) == []
    assert _leftovers(locks) == []


def test_short_write_keeps_the_failure_when_the_cleanup_also_fails(workdir, monkeypatch):
    # 短い書き込みの後に片付けも落ちたら、短い書き込みのほうを上げ、片付けの失敗と残ったディレクトリを添える（PR 4831 r14-1）
    d, _ = workdir
    (d / "f").write_text("前", encoding="utf-8")
    real_write, real_unlink = os.write, os.unlink

    def short(fd, data):
        return real_write(fd, bytes(data)[:-1] if bytes(data).startswith(b"ndf-replace-unchanged") else data)

    def unlink(path, *, dir_fd=None):
        if path == "record":
            raise PermissionError(13, "Permission denied")
        return real_unlink(path, dir_fd=dir_fd)

    monkeypatch.setattr(worker_paths_swap.os, "write", short)
    monkeypatch.setattr(worker_paths_swap.os, "unlink", unlink)
    left = d / worker_paths_swap.recovery_dirname("f")
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths_swap.RecordIncomplete) as e:
        worker_paths_swap.replace_unchanged(wd, "f", "前".encode(), "後")
    assert e.value.path == left / "record"
    behind = worker_paths_swap.left_behind(e.value)
    assert behind is not None and behind.path == left and isinstance(behind.error, PermissionError)
    assert (d / "f").read_text(encoding="utf-8") == "前"


def _left_swapped(d: Path, monkeypatch) -> Path:
    """入れ替えた直後に止まった残りを作り、その復旧用のディレクトリを返す。"""
    (d / "f").write_text("前", encoding="utf-8")
    _hook_exchange(monkeypatch, fail_after=True)
    with worker_paths.open_workdir(d) as wd, pytest.raises(worker_paths.RetiredKept):
        worker_paths_swap.replace_unchanged(wd, "f", "前".encode(), "後")
    return d / worker_paths_swap.recovery_dirname("f")


@pytest.mark.parametrize("change", ["added", "rewritten"])
def test_drop_interrupted_reports_a_folder_changed_after_the_check(workdir, monkeypatch, change):
    # 照らした後に名前が足された・中身が変わった残りは消さず、片付けられなかったことを呼び手へ返す（PR 4831 r3-7）
    d, _ = workdir
    left = _left_swapped(d, monkeypatch)
    with worker_paths.open_workdir(d) as wd:
        found = worker_paths_swap.interrupted_swap(wd, "f")
        if change == "added":
            (left / "note").write_text("メモ", encoding="utf-8")
        else:
            (left / "data").write_text("保存した", encoding="utf-8")
        assert worker_paths_swap.drop_interrupted(wd, found) is False
    assert left.is_dir() and (left / "data").exists()


@pytest.mark.parametrize("record", [None, b"ndf-replace-unchanged 1\ng\n1 2\n", b"\xe5\x88\xa5\n"])
def test_folder_not_made_by_ndf_is_kept(workdir, record):
    # NDF が作った形と確かめられないディレクトリは、名前とオーナーが合っても消さない（PR 4831 r2-4）
    d, _ = workdir
    left = d / worker_paths_swap.recovery_dirname("f")
    left.mkdir(mode=0o700)
    (left / "data").write_text("利用者の中身", encoding="utf-8")
    if record is not None:
        (left / "record").write_bytes(record)
    with worker_paths.open_workdir(d) as wd:
        found = worker_paths_swap.interrupted_swap(wd, "f")
        assert found.kind == "unknown"
        assert worker_paths_swap.drop_interrupted(wd, found) is False
    assert (left / "data").read_text(encoding="utf-8") == "利用者の中身"


def test_swap_lock_excludes_another_holder_of_the_same_name_only(workdir, tmp_path):
    # 同じ名前の書き換えと復旧は順に行い、別の名前は待たせない（PR 4831 r2-1・r3-6）
    import fcntl

    d, _ = workdir
    locks = tmp_path / "locks"
    with worker_paths.open_workdir(d) as wd, worker_paths_swap.swap_lock(wd, "f", locks):
        lock = locks / worker_paths_swap.lock_name(wd, "f")
        assert stat.S_IMODE(lock.stat().st_mode) == 0o600  # 呼んだ利用者だけが開ける（PR 4831 r3-5）
        assert _leftovers(d) == []  # ロックは作業場所に置かない（PR 4831 r4-4）
        other = os.open(lock, os.O_RDWR)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(other)
        with worker_paths_swap.swap_lock(wd, "g", locks):
            pass
    assert _leftovers(locks) == []  # 抜けるとロックのファイルも消える


def test_swap_lock_gives_up_after_the_limit(workdir, tmp_path, monkeypatch):
    # ほかの実行が持ったまま終わらなければ、上限で待つのをやめて理由を返す（PR 4831 r3-5）。上限を 0 秒にし、本物の時間は待たない
    import fcntl

    d, _ = workdir
    locks = tmp_path / "locks"
    monkeypatch.setattr(worker_paths_swap.limits, "seconds", lambda name: 0.0)
    with worker_paths.open_workdir(d) as wd, worker_paths.open_or_create(locks) as place:
        held = worker_paths.open_lock(place, worker_paths_swap.lock_name(wd, "f"))
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with pytest.raises(worker_paths_swap.SwapBusy), worker_paths_swap.swap_lock(wd, "f", locks):
                pass
        finally:
            os.close(held)


def test_swap_lock_reopens_when_the_lock_was_removed_before_opening(workdir, tmp_path, monkeypatch):
    # 名前があると確かめてから開くまでに先の実行がロックのファイルを消しても、残りの待ち時間の中で開き直す（PR 4831 r4-3）
    d, _ = workdir
    locks = tmp_path / "locks"
    monkeypatch.setattr(worker_paths_swap, "_LOCK_RETRY_SECONDS", 0)
    real = worker_paths_swap.open_lock
    calls = []

    def vanished_once(place, lock):
        calls.append(lock)
        if len(calls) == 1:
            raise FileNotFoundError(lock)
        return real(place, lock)

    monkeypatch.setattr(worker_paths_swap, "open_lock", vanished_once)
    with worker_paths.open_workdir(d) as wd, worker_paths_swap.swap_lock(wd, "f", locks):
        pass
    assert len(calls) == 2


def _marked_by_killed_run(wd, locks: Path, name: str, folder: Path) -> None:
    """強制終了した前の実行が、受け持つ復旧用のディレクトリ `folder` の（デバイス, inode）を書いたロックのファイルを残した状態を作る。"""
    st = folder.stat()
    with worker_paths.open_or_create(locks) as place:
        fd = worker_paths.open_lock(place, worker_paths_swap.lock_name(wd, name))
        try:
            os.write(fd, f"{st.st_dev} {st.st_ino}\n".encode())
        finally:
            os.close(fd)


def test_swap_lock_removes_an_empty_folder_left_by_a_killed_run(workdir, tmp_path):
    # 前の実行が復旧用のディレクトリを作ってから記録を書く前に強制終了しても、打ち直せば片付いて続く（PR 4831 r4-5）
    d, _ = workdir
    locks = tmp_path / "locks"
    left = d / worker_paths_swap.recovery_dirname("f")
    left.mkdir(mode=0o700)
    with worker_paths.open_workdir(d) as wd:
        _marked_by_killed_run(wd, locks, "f", left)
        with worker_paths_swap.swap_lock(wd, "f", locks):
            assert worker_paths_swap.interrupted_swap(wd, "f") is None
    assert _leftovers(d) == []
    assert _leftovers(locks) == []


def test_swap_lock_removes_only_the_folder_it_made(workdir, tmp_path):
    # この実行が作った復旧用のディレクトリは抜けるときに消し、実行の途中に利用者が作った空のディレクトリは
    # 同じ名前でも inode が違うので消さない（PR 4831 r4-5・r5-4）
    d, _ = workdir
    locks = tmp_path / "locks"
    left = d / worker_paths_swap.recovery_dirname("f")
    with worker_paths.open_workdir(d) as wd:
        with worker_paths_swap.swap_lock(wd, "f", locks) as guard:
            left.mkdir(mode=0o700)  # 作ってから記録を書く前に割り込みで止まった形
            guard.track(left.stat())
        assert _leftovers(d) == []
        with worker_paths_swap.swap_lock(wd, "f", locks):
            left.mkdir(mode=0o700)  # 実行の途中に利用者が作った
        assert _leftovers(d) == [left.name]
        with worker_paths_swap.swap_lock(wd, "f", locks):
            assert worker_paths_swap.interrupted_swap(wd, "f").kind == "unknown"
    assert _leftovers(d) == [left.name]
    assert _leftovers(locks) == []


def test_swap_lock_keeps_the_record_until_the_folder_is_removed(workdir, tmp_path, monkeypatch):
    # 受け持つ空のディレクトリを消せなければ、ロックのファイルの記録を残し、消せる状態に戻って打ち直せば片付く（PR 4831 r5-5）
    d, _ = workdir
    locks = tmp_path / "locks"
    left = d / worker_paths_swap.recovery_dirname("f")
    left.mkdir(mode=0o700)

    def refuse(*args):
        raise PermissionError("消せない")

    with worker_paths.open_workdir(d) as wd:
        _marked_by_killed_run(wd, locks, "f", left)
        with monkeypatch.context() as m:
            m.setattr(worker_paths_swap, "_remove_opened_dir", refuse)
            with worker_paths_swap.swap_lock(wd, "f", locks):
                pass
        assert _leftovers(d) == [left.name]
        assert _leftovers(locks) == [worker_paths_swap.lock_name(wd, "f")]
        with worker_paths_swap.swap_lock(wd, "f", locks):
            assert worker_paths_swap.interrupted_swap(wd, "f") is None
    assert _leftovers(d) == []
    assert _leftovers(locks) == []


def test_swap_lock_keeps_the_record_while_the_folder_holds_unknown_entries(workdir, tmp_path):
    # 受け持つディレクトリに記録が無く、足された項目だけがあれば一覧を残して中身に触れず、
    # 利用者が項目を取り除いて打ち直せば空のディレクトリが片付く（PR 4831 r9-1）
    d, _ = workdir
    locks = tmp_path / "locks"
    left = d / worker_paths_swap.recovery_dirname("f")
    left.mkdir(mode=0o700)
    added = left / "added"
    added.write_text("利用者の項目")
    with worker_paths.open_workdir(d) as wd:
        _marked_by_killed_run(wd, locks, "f", left)
        with worker_paths_swap.swap_lock(wd, "f", locks):
            assert worker_paths_swap.interrupted_swap(wd, "f").kind == "unknown"
        assert added.read_text() == "利用者の項目"
        assert _leftovers(locks) == [worker_paths_swap.lock_name(wd, "f")]
        added.unlink()
        with worker_paths_swap.swap_lock(wd, "f", locks):
            assert worker_paths_swap.interrupted_swap(wd, "f") is None
    assert _leftovers(d) == []
    assert _leftovers(locks) == []


def test_swap_lock_reads_the_record_once_and_keeps_a_truncated_one(workdir, tmp_path, monkeypatch):
    # 受け持つディレクトリの記録を読むのは interrupted_swap の 1 回だけで（ロックを取るときと抜けるときは読まない）、
    # inode の行が改行で終わらない記録は不完全と判定し、中身に触れず一覧にも残す（PR 4831 r10-1・r10-2）
    d, _ = workdir
    locks = tmp_path / "locks"
    left = d / worker_paths_swap.recovery_dirname("f")
    left.mkdir(mode=0o700)
    (left / "data").write_text("利用者の中身", encoding="utf-8")
    # 切れた inode の行が `data` の inode を指さない（`data` は NDF が作った準備中の出力と確かめられない）
    (left / "record").write_bytes(b"ndf-replace-unchanged 1\nf\n" + f"{(left / 'data').stat().st_dev + 1} 2".encode())
    real = worker_paths_swap._read_plain
    reads = []

    def counted(dir_fd, part):
        reads.append(part)
        return real(dir_fd, part)

    monkeypatch.setattr(worker_paths_swap, "_read_plain", counted)
    with worker_paths.open_workdir(d) as wd:
        _marked_by_killed_run(wd, locks, "f", left)
        with worker_paths_swap.swap_lock(wd, "f", locks) as guard:
            assert worker_paths_swap.interrupted_swap(wd, "f", guard=guard).kind == "unknown"
        assert reads == ["record"]
        assert _leftovers(locks) == [worker_paths_swap.lock_name(wd, "f")]
    assert (left / "data").read_text(encoding="utf-8") == "利用者の中身"


def test_swap_lock_forgets_a_folder_found_swapped(workdir, tmp_path, monkeypatch):
    # 入れ替えで外れた側と見分けたディレクトリは、有効な記録が残るので一覧から外す（PR 4831 r10-1）
    d, _ = workdir
    locks = tmp_path / "locks"
    left = _left_swapped(d, monkeypatch)
    with worker_paths.open_workdir(d) as wd:
        _marked_by_killed_run(wd, locks, "f", left)
        with worker_paths_swap.swap_lock(wd, "f", locks) as guard:
            assert worker_paths_swap.interrupted_swap(wd, "f", guard=guard).kind == "swapped"
    assert _leftovers(locks) == []
    assert (left / "data").read_text(encoding="utf-8") == "前"


def test_swap_lock_keeps_the_record_while_the_folder_cannot_be_opened(workdir, tmp_path, monkeypatch):
    # 受け持つ空のディレクトリを権限エラーで一時的に開けなくても、一覧を消さずに残し、開けるように戻せば片付く（PR 4831 r6-4）
    d, _ = workdir
    locks = tmp_path / "locks"
    left = d / worker_paths_swap.recovery_dirname("f")
    left.mkdir(mode=0o700)
    real = os.open

    def denied(path, *args, **kwargs):
        if path == left.name:
            raise PermissionError(path)
        return real(path, *args, **kwargs)

    with worker_paths.open_workdir(d) as wd:
        _marked_by_killed_run(wd, locks, "f", left)
        with monkeypatch.context() as m:
            m.setattr(worker_paths_swap.os, "open", denied)
            with worker_paths_swap.swap_lock(wd, "f", locks):
                pass
        assert _leftovers(d) == [left.name]
        assert _leftovers(locks) == [worker_paths_swap.lock_name(wd, "f")]
        with worker_paths_swap.swap_lock(wd, "f", locks):
            assert worker_paths_swap.interrupted_swap(wd, "f") is None
    assert _leftovers(d) == []
    assert _leftovers(locks) == []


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
