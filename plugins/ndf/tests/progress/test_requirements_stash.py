"""要求仕様書の移送の退避先で、上書きしない名前の変更を試すことと、移送先の既存のファイルの置き換え（PR 5371 の r9〜r13）。"""

from __future__ import annotations

import fcntl
import os
from pathlib import Path

import pytest

from ndf.progress import requirements_stage, requirements_stash
from ndf.progress.requirements_stage import MoveStep
from requirements_move import BODY, MOVED, OLD
from requirements_move import direct_stash as _direct_stash
from requirements_move import direct_target as _direct_target
from requirements_move import move_directly as _move_directly
from requirements_move import no_atomic_rename as _no_atomic_rename
from requirements_move import recorded_steps as _recorded_steps


def test_a_file_system_without_an_atomic_rename_stops_before_stashing(tmp_path, monkeypatch):
    """関数があっても実際の名前の変更が未対応なら、元のファイルを退避する前に止まり、何も変えない（PR 5371 の r9-1）。"""
    target, steps = _direct_target(tmp_path), _recorded_steps(monkeypatch)
    _no_atomic_rename(monkeypatch)
    with pytest.raises(requirements_stash.MoveStopped, match="上書きしない名前の変更を使えない") as stopped:
        _move_directly(target)
    assert stopped.value.kept is None and steps == []
    assert (target.main_dir / MOVED).read_bytes() == BODY and not _direct_stash(target).exists()
    assert not (target.worktree / MOVED).exists()


def test_the_original_is_stashed_without_a_second_name_for_the_same_file(tmp_path, monkeypatch):
    """順 1 は元の名前を 1 回の名前の変更で退避し、同じファイルを 2 つの名前が指す状態で「退避した」を記録しない（PR 5371 の r9-5）。"""
    target, seen = _direct_target(tmp_path), []

    def look(place, step):
        if step is MoveStep.STASHED:
            seen.append(((target.main_dir / MOVED).exists(), os.stat(_direct_stash(target) / Path(MOVED).name).st_nlink))

    monkeypatch.setattr(requirements_stage, "_record_move", look)
    _move_directly(target)
    assert seen == [(False, 1)] and (target.worktree / MOVED).read_bytes() == BODY


def test_a_file_of_the_user_in_the_stash_is_not_removed_by_the_rename_check(tmp_path, monkeypatch):
    """名前の変更の検査は今回作った空のディレクトリだけを片付け、退避先にある利用者のファイルを名前によらず消さない（PR 5371 の r10-1）。"""
    target, steps = _direct_target(tmp_path), _recorded_steps(monkeypatch)
    stash = _direct_stash(target)
    stash.mkdir(mode=0o700)
    kept = [stash / (Path(MOVED).name + ".ndf-probe"), stash / (Path(MOVED).name + ".ndf-probe.renamed"), stash / ".ndf-probe-x"]
    for path in kept:
        path.write_bytes(OLD)
    _move_directly(target)
    assert steps == [MoveStep.STASHED, MoveStep.WRITTEN, MoveStep.DONE]
    assert sorted(p.name for p in stash.iterdir()) == sorted(p.name for p in kept) and all(p.read_bytes() == OLD for p in kept)


def test_only_restoring_the_tracked_original_is_left_without_an_atomic_rename(tmp_path, monkeypatch):
    """退避ファイルを消し終えて順 6 だけが残っていれば、名前の変更を使わずに元の追跡ファイルを戻して完了する（PR 5371 の r10-2）。"""
    target = _direct_target(tmp_path, original=None, committed=OLD)
    (target.worktree / MOVED).parent.mkdir(parents=True)
    (target.worktree / MOVED).write_bytes(BODY)
    steps = _recorded_steps(monkeypatch)
    _no_atomic_rename(monkeypatch)
    _move_directly(target, MoveStep.WRITTEN, target.worktree_id)
    assert steps == [MoveStep.DONE] and (target.main_dir / MOVED).read_bytes() == OLD
    assert (target.worktree / MOVED).read_bytes() == BODY


@pytest.mark.parametrize("left", ["", requirements_stash.UNLINKING], ids=["stash", "unlinking"])
def test_a_resume_without_an_atomic_rename_reports_the_stashed_file(tmp_path, monkeypatch, left):
    """退避した後に名前の変更を使えない環境で再開すると、本文を移さずに残っている退避ファイルの場所を知らせる（PR 5371 の r10-3）。"""
    target, steps = _direct_target(tmp_path, original=None), _recorded_steps(monkeypatch)
    stash = _direct_stash(target)
    stash.mkdir(mode=0o700)
    (stash / (Path(MOVED).name + left)).write_bytes(BODY)
    _no_atomic_rename(monkeypatch)
    with pytest.raises(requirements_stash.MoveStopped) as stopped:
        _move_directly(target, MoveStep.STASHED, target.worktree_id)
    assert stopped.value.kept == stash / (Path(MOVED).name + left) and stopped.value.kept.read_bytes() == BODY
    assert steps == [] and not (target.worktree / MOVED).exists() and not (target.main_dir / MOVED).exists()


def test_directories_named_like_a_probe_are_left_as_they_are(tmp_path, monkeypatch):
    """退避先にある、名前の変更の試験と同じ名前の形のディレクトリとファイルは、空でも消さない。名前だけでは NDF が作った
    ことを確かめられない（バックアップから戻した空のディレクトリを消さない。PR 5371 の r13-3）。"""
    target, steps = _direct_target(tmp_path), _recorded_steps(monkeypatch)
    stash = _direct_stash(target)
    stash.mkdir(mode=0o700)
    probe = requirements_stash.PROBE
    kept = [stash / f"{probe}{'a' * 32}", stash / f"{probe}{'b' * 32}{requirements_stash.RENAMED}", stash / f"{probe}{'c' * 32}"]
    kept[0].mkdir()
    kept[1].mkdir()
    kept[2].write_bytes(OLD)
    _move_directly(target)
    assert steps == [MoveStep.STASHED, MoveStep.WRITTEN, MoveStep.DONE]
    assert sorted(p.name for p in stash.iterdir()) == sorted(p.name for p in kept) and kept[2].read_bytes() == OLD


@pytest.mark.parametrize("failing", ["mkdir", "rmdir"])
def test_a_failed_rename_check_still_reports_the_stashed_file(tmp_path, monkeypatch, failing):
    """名前の変更の検査で、試験用のディレクトリを作れないか外せなくても、退避ファイルの場所を知らせて止まる（PR 5371 の r11-4）。"""
    target, steps = _direct_target(tmp_path, original=None), _recorded_steps(monkeypatch)
    stash = _direct_stash(target)
    stash.mkdir(mode=0o700)
    (stash / Path(MOVED).name).write_bytes(BODY)
    _no_atomic_rename(monkeypatch)
    real = getattr(os, failing)

    def full(name, *args, **kwargs):
        if str(name).startswith(requirements_stash.PROBE):
            raise OSError(28, "No space left on device")
        return real(name, *args, **kwargs)

    monkeypatch.setattr(requirements_stash.os, failing, full)
    with pytest.raises(requirements_stash.MoveStopped, match="上書きしない名前の変更") as stopped:
        _move_directly(target, MoveStep.STASHED, target.worktree_id)
    assert stopped.value.kept == stash / Path(MOVED).name and stopped.value.kept.read_bytes() == BODY
    assert steps == [] and not (target.worktree / MOVED).exists()


def test_a_written_move_with_a_matching_stash_finishes_without_an_atomic_rename(tmp_path, monkeypatch):
    """「書いた」まで進み、移送先と退避ファイルがどちらも記録と同じなら、名前の変更を使わずに順 5・6 を終える（PR 5371 の r12-3）。"""
    target = _direct_target(tmp_path, original=None, committed=OLD)
    stash = _direct_stash(target)
    stash.mkdir(mode=0o700)
    (stash / Path(MOVED).name).write_bytes(BODY)
    (target.worktree / MOVED).parent.mkdir(parents=True)
    (target.worktree / MOVED).write_bytes(BODY)
    steps = _recorded_steps(monkeypatch)
    _no_atomic_rename(monkeypatch)
    _move_directly(target, MoveStep.WRITTEN, target.worktree_id)
    assert steps == [MoveStep.DONE] and not stash.exists()
    assert (target.main_dir / MOVED).read_bytes() == OLD and (target.worktree / MOVED).read_bytes() == BODY


@pytest.mark.skipif(not hasattr(fcntl, "F_SETLEASE"), reason="書き込みリースが無い OS では、退けたファイルを常に残す")
def test_a_committed_file_in_the_worktree_is_replaced_without_leaving_the_set_aside_copy(tmp_path, monkeypatch):
    """移送先の同じパスのコミット済みのファイルは、退けてから新しい本文を所有者だけの権限で置き、退けたファイルを残さない（PR 5371 の r12-1）。"""
    target, steps = _direct_target(tmp_path), _recorded_steps(monkeypatch)
    (target.worktree / MOVED).parent.mkdir(parents=True)
    (target.worktree / MOVED).write_bytes(OLD)
    assert _move_directly(target) is None
    assert steps == [MoveStep.STASHED, MoveStep.WRITTEN, MoveStep.DONE]
    assert (target.worktree / MOVED).read_bytes() == BODY and (target.worktree / MOVED).stat().st_mode & 0o777 == 0o600
    assert [p.name for p in (target.worktree / MOVED).parent.iterdir()] == [Path(MOVED).name]


def test_an_edit_saved_after_the_check_is_kept_and_the_move_stops(tmp_path, monkeypatch):
    """状態を確かめた後に利用者が移送先の同じパスへ保存した編集は上書きせず、元の名前へ戻して止まる（PR 5371 の r12-1）。"""
    target, steps = _direct_target(tmp_path), _recorded_steps(monkeypatch)
    edited = target.worktree / MOVED
    edited.parent.mkdir(parents=True)
    edited.write_bytes(OLD)

    def saved_after_the_check(path):
        edited.write_bytes("確かめた後に保存した編集\n".encode())
        return OLD

    target.__dict__["checked_out"] = saved_after_the_check
    with pytest.raises(requirements_stash.MoveStopped, match="書き換えられた"):
        _move_directly(target)
    assert steps == [MoveStep.STASHED]
    assert edited.read_bytes() == "確かめた後に保存した編集\n".encode() and (target.main_dir / MOVED).read_bytes() == BODY
    assert [p.name for p in edited.parent.iterdir()] == [Path(MOVED).name]


def test_a_set_aside_file_still_open_elsewhere_is_kept_and_reported(tmp_path, monkeypatch):
    """置き換える前から開いている記述子があれば、退けたファイルを消さずに残して場所を返し、その記述子から保存した編集を
    失わない（PR 5371 の r13-1）。"""
    target, steps = _direct_target(tmp_path), _recorded_steps(monkeypatch)
    edited = target.worktree / MOVED
    edited.parent.mkdir(parents=True)
    edited.write_bytes(OLD)
    with edited.open("r+b") as editor:
        kept = _move_directly(target)
        editor.seek(0)
        editor.write("開いたまま保存した編集\n".encode())
    assert steps == [MoveStep.STASHED, MoveStep.WRITTEN, MoveStep.DONE] and edited.read_bytes() == BODY
    assert kept is not None and kept.parent == edited.parent and kept.name.startswith(requirements_stage.REPLACED_PREFIX)
    assert kept.read_bytes().startswith("開いたまま保存した編集\n".encode())


def _after_create(monkeypatch, before=None, after=None):
    """`worker_paths.create_file` の前後に処理を挟む。"""
    create = requirements_stage.worker_paths.create_file

    def wrapped(wd, name, *args, **kwargs):
        if before:
            before(wd.path / name)
        created = create(wd, name, *args, **kwargs)
        if after:
            after(wd.path / name)
        return created

    monkeypatch.setattr(requirements_stage.worker_paths, "create_file", wrapped)


@pytest.mark.skipif(not hasattr(fcntl, "F_SETLEASE"), reason="書き込みリースが無い OS では、退けたファイルを常に残す")
def test_a_set_aside_file_saved_and_closed_before_the_lease_is_kept(tmp_path, monkeypatch):
    """開いていたエディタが退けたファイルへ保存して閉じた後でも、本文が置き換える前と違えば消さずに残す（PR 5371 の r14-1）。"""
    target, steps = _direct_target(tmp_path), _recorded_steps(monkeypatch)
    edited = target.worktree / MOVED
    edited.parent.mkdir(parents=True)
    edited.write_bytes(OLD)

    def saved_and_closed(path):
        if path != edited:
            return
        (aside,) = path.parent.glob(requirements_stage.REPLACED_PREFIX + "*")
        aside.write_bytes("閉じる前に保存した編集\n".encode())

    _after_create(monkeypatch, after=saved_and_closed)
    kept = _move_directly(target)
    assert steps == [MoveStep.STASHED, MoveStep.WRITTEN, MoveStep.DONE] and edited.read_bytes() == BODY
    assert kept is not None and kept.read_bytes() == "閉じる前に保存した編集\n".encode()


def test_a_set_aside_file_is_kept_when_the_name_is_taken_before_writing(tmp_path, monkeypatch):
    """退けた後に移送先の名前が別の保存で埋まれば、退けたファイルを消さずに残し、その場所を知らせて止まる（PR 5371 の r14-2）。"""
    target, steps = _direct_target(tmp_path), _recorded_steps(monkeypatch)
    edited = target.worktree / MOVED
    edited.parent.mkdir(parents=True)
    edited.write_bytes(OLD)
    _after_create(monkeypatch, before=lambda path: path.write_bytes("別の保存\n".encode()) if path == edited else None)
    with pytest.raises(requirements_stash.MoveStopped, match=requirements_stage.REPLACED_PREFIX):
        _move_directly(target)
    assert steps == [MoveStep.STASHED] and edited.read_bytes() == "別の保存\n".encode()
    (aside,) = edited.parent.glob(requirements_stage.REPLACED_PREFIX + "*")
    assert aside.read_bytes() == OLD and (target.main_dir / MOVED).read_bytes() == BODY


def test_a_file_that_differs_from_the_committed_checkout_is_not_replaced(tmp_path, monkeypatch):
    """移送先の既存のファイルがコミットをチェックアウトしたバイト列と違えば、Git の表示（`assume-unchanged` など）によらず
    置き換えずに止まる（PR 5371 の r13-2）。"""
    target, steps = _direct_target(tmp_path), _recorded_steps(monkeypatch)
    edited = target.worktree / MOVED
    edited.parent.mkdir(parents=True)
    edited.write_bytes("Git に表示されない編集\n".encode())
    with pytest.raises(requirements_stash.MoveStopped, match="コミット済みの内容と違う"):
        _move_directly(target)
    assert steps == [MoveStep.STASHED]
    assert edited.read_bytes() == "Git に表示されない編集\n".encode() and (target.main_dir / MOVED).read_bytes() == BODY
    assert [p.name for p in edited.parent.iterdir()] == [Path(MOVED).name]
