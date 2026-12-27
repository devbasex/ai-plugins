from __future__ import annotations

import contextlib
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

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


def test_light_command_takes_no_slot(tmp_path):
    with _gate(tmp_path, _limits(1)):
        with slots.gate(
            "pytest a.py",
            tmp_path,
            options=slots.GateOptions(
                suites=[{"runner": "pytest", "command": "pytest ."}], limits=_limits(1, wait=1), environ={}, directory=tmp_path
            ),
        ) as held:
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


def _fake_launch(monkeypatch: pytest.MonkeyPatch, waited: float) -> dict[str, Any]:
    """子のプロセスを起動しない `Popen` と、時計を `waited` 秒進めるスロットの待ちに差し替える。受けた値を返す辞書へ書く。"""
    seen: dict[str, Any] = {}
    clock = [0.0]

    class FakePopen:
        returncode = 0
        pid = 4242
        stdout = stderr = None

        def __init__(self, command: str, **kwargs: Any) -> None:
            seen["kwargs"] = kwargs

        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            seen["timeout"] = timeout
            return "", ""

    @contextlib.contextmanager
    def fake_gate(command: Any, cwd: Path, *, options: Any = None):
        seen["interrupted"] = options.interrupted
        clock[0] += waited
        yield slots.Held()

    monkeypatch.setattr(slots.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(slots, "gate", fake_gate)
    monkeypatch.setattr(slots.time, "monotonic", lambda: clock[0])
    return seen


def test_run_command_counts_the_slot_wait_when_asked_and_starts_nothing_once_it_is_used_up(tmp_path, monkeypatch):
    seen = _fake_launch(monkeypatch, 20.0)
    started: list[Any] = []
    slots.run_command("lint", tmp_path, 30, suites=[], launch=slots.Launch(on_start=started.append, count_wait=True))
    assert seen["timeout"] == 10.0 and len(started) == 1
    seen = _fake_launch(monkeypatch, 30.0)
    with pytest.raises(subprocess.TimeoutExpired):
        slots.run_command("lint", tmp_path, 30, suites=[], launch=slots.Launch(count_wait=True))
    assert "kwargs" not in seen


def test_run_command_passes_the_interruption_to_the_wait_and_starts_nothing_once_interrupted(tmp_path, monkeypatch):
    seen = _fake_launch(monkeypatch, 0.0)
    stop = lambda: True  # noqa: E731
    with pytest.raises(KeyboardInterrupt):
        slots.run_command("lint", tmp_path, 30, suites=[], launch=slots.Launch(interrupted=stop))
    assert seen["interrupted"] is stop and "kwargs" not in seen


def test_run_command_counts_from_the_slot_by_default_and_reads_undecodable_output_with_replacements(tmp_path, monkeypatch):
    seen = _fake_launch(monkeypatch, 20.0)
    slots.run_command("lint", tmp_path, 30, suites=[])
    assert seen["timeout"] == 30 and seen["kwargs"]["errors"] == "replace"
