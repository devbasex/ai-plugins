from __future__ import annotations

import contextlib
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf import identity, slot_pool
from ndf.testing import records, slots, waits
from ndf.testing.limits import Limits

PLENTY = 10**9
POLL = 0.01


def _limits(max_runs: int, wait: int = 60, floor: int = 1) -> Limits:
    return Limits(max_runs=max_runs, memory_floor_mib=floor, wait_limit_seconds=wait)


def _gate(directory: Path, limits: Limits, read_memory=lambda: PLENTY, environ=None):
    return slots.gate(
        "pytest .",
        directory,
        options=slots.GateOptions(
            kind="whole", limits=limits, environ=environ or {}, directory=directory, poll=POLL, read_memory=read_memory
        ),
    )


@pytest.mark.parametrize("environ", [{slots.HELD_ENV: "x"}, {"GITHUB_ACTIONS": "true"}])
def test_nested_and_ci_runs_take_no_slot(tmp_path, environ):
    with _gate(tmp_path, _limits(1)) as outer:
        with _gate(tmp_path, _limits(1, wait=1), environ={**environ, **outer.env}) as inner:
            assert inner.index is None
    assert outer.env == {slots.HELD_ENV: str(tmp_path / "slot-0")}


def test_three_tests_with_one_slot_run_one_by_one_and_two_are_counted_as_waited(tmp_path, monkeypatch):
    # 時計を差し替え、待ちの 1 周ごとに 2 秒進めて、スロットを持つ前の 1 本を終わらせる（本物の時間を待たない）
    clock = [0.0]
    running: list[contextlib.AbstractContextManager] = []
    waited_behind: list[int] = []

    def sleep(_seconds: float) -> None:
        clock[0] += 2
        waited_behind.append(len(running))
        running.pop().__exit__(None, None, None)

    monkeypatch.setattr(slots, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time, sleep=sleep))
    for _ in range(3):
        test = _gate(tmp_path, _limits(1))
        assert test.__enter__().index == 0
        running.append(test)
        assert len(running) == 1  # スロットを持って流れるのは常に 1 本
    running.pop().__exit__(None, None, None)

    assert waited_behind == [1, 1]
    report = records.report(tmp_path, 3600)
    assert (report["runs"], report["waited_runs"]) == (3, 2)


def test_light_command_takes_a_slot_next_to_a_running_heavy_test(tmp_path):
    with _gate(tmp_path, _limits(1)):
        with slots.gate(
            "pytest a.py",
            tmp_path,
            options=slots.GateOptions(
                suites=[{"runner": "pytest", "command": "pytest ."}], limits=_limits(1, wait=1), environ={}, directory=tmp_path
            ),
        ) as held:
            assert held.index == 1


def test_command_that_is_not_a_check_takes_no_slot(tmp_path):
    with slots.gate("git status", tmp_path, options=slots.GateOptions(suites=[], environ={}, directory=tmp_path)) as held:
        assert held.index is None


def test_unmeasurable_memory_starts_at_once(tmp_path):
    with _gate(tmp_path, _limits(1, floor=PLENTY), read_memory=lambda: None) as held:
        assert held.index == 0
    assert records.read_events(tmp_path)[-1]["measured"] is False


def test_unusable_directory_still_runs(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    with slots.gate(
        "pytest .", tmp_path, options=slots.GateOptions(kind="whole", limits=_limits(1), environ={}, directory=blocker / "slots")
    ) as held:
        assert held.index is None and held.note


def test_unwritable_slot_files_release_the_slot_and_run_without_it(tmp_path, monkeypatch):
    real_write = slot_pool.write_json

    def refuse(path, data):
        raise PermissionError(13, "書けない", str(path))

    monkeypatch.setattr(slot_pool, "write_json", refuse)
    with _gate(tmp_path, _limits(1)) as held:
        assert held.index is None and held.env == {}
        assert held.note.startswith("スロットの保存先へ書けないのでスロットを取らずに走らせた: ")
    monkeypatch.setattr(slot_pool, "write_json", real_write)
    with waits.returns_before(10):
        with _gate(tmp_path, _limits(1, wait=10)) as held:
            assert held.index == 0  # 取りかけたスロットは返してある


def test_preexec_is_none_when_running_without_a_slot():
    assert slots.Held().preexec is None


def test_gate_runs_without_a_slot_when_the_state_dir_cannot_be_prepared(tmp_path, monkeypatch):
    def fail(env):
        raise identity.IdentityError("read-only")

    monkeypatch.setattr(slots, "slots_location", fail)
    options = slots.GateOptions(kind="whole", limits=_limits(1), environ={}, poll=POLL, read_memory=lambda: PLENTY)

    with slots.gate("pytest .", tmp_path, options=options) as held:
        pass

    assert held.index is None and "read-only" in held.note
