"""要求仕様書の移送の退避先で、上書きしない名前の変更を試すこと（`requirements_stash`。PR 5371 の r9〜r11）。"""

from __future__ import annotations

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


@pytest.mark.parametrize("user", [False, True], ids=["probes-only", "with-user-entries"])
def test_empty_probe_directories_a_killed_check_left_are_cleared_next_time(tmp_path, monkeypatch, user):
    """名前の変更の検査の途中で強制終了して残った空のディレクトリ（検査の名前の形）を次の回に片付け、退避先も残さない。
    名前の形が同じでも、ファイルと中身のあるディレクトリは利用者のものとして残す（PR 5371 の r11-2）。"""
    target, steps = _direct_target(tmp_path), _recorded_steps(monkeypatch)
    stash = _direct_stash(target)
    stash.mkdir(mode=0o700)
    probe = requirements_stash.PROBE
    (stash / f"{probe}{'a' * 32}").mkdir()
    (stash / f"{probe}{'b' * 32}.renamed").mkdir()
    kept = [stash / f"{probe}{'c' * 32}", stash / f"{probe}{'d' * 32}"]
    if user:
        kept[0].write_bytes(OLD)
        kept[1].mkdir()
        (kept[1] / "note").write_bytes(OLD)
    _move_directly(target)
    assert steps == [MoveStep.STASHED, MoveStep.WRITTEN, MoveStep.DONE]
    if user:
        assert sorted(p.name for p in stash.iterdir()) == sorted(p.name for p in kept)
        assert kept[0].read_bytes() == OLD and (kept[1] / "note").read_bytes() == OLD
    else:
        assert not stash.exists()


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
