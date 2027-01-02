"""外の負荷（#8210）: 高い間は新しい検査を始めず、下がれば始める。流れている検査は止めず、測れなければ見ずに始める。"""

from __future__ import annotations

import contextlib
import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.testing import check_waits, cpu_budget, limits, machine, outside_load, records, slots
from ndf.testing.machine import CpuUse, cpu_use

CORES = 9
PLENTY = 10**9
SUITES = [{"name": "unit", "runner": "pytest", "command": "pytest ."}]
HEAVY, LIGHT = "pytest .", "pytest tests/test_a.py"
NOW = 2_000_000_000.0


class FakeMachine:
    """偽の時計と、9 コアのマシン。`outside` コアを検査の外の仕事が、`checks` コアを検査が使う。`at` は、その時刻に行うこと。"""

    def __init__(self) -> None:
        self.now, self.used = NOW, 5000.0
        self.outside, self.checks = 0.0, 0.0
        self.at: list[tuple[float, Callable[[], None]]] = []
        self.readable = True

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.used += seconds * (self.outside + self.checks)
        for when, do in [one for one in self.at if NOW + one[0] <= self.now]:
            self.at.remove((when, do))
            do()

    def read_cpu(self) -> dict[str, CpuUse] | None:
        return {"machine": CpuUse(CORES, self.used)} if self.readable else None

    @property
    def elapsed(self) -> float:
        return self.now - NOW


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeMachine:
    made = FakeMachine()
    clock = SimpleNamespace(time=lambda: made.now, monotonic=lambda: made.now, sleep=made.sleep)
    monkeypatch.setattr(slots, "time", clock)
    monkeypatch.setattr(outside_load, "time", clock)
    monkeypatch.setattr(machine, "cpu_count", lambda: CORES)
    for name in (slots.HELD_ENV, slots.CI_ENV):
        monkeypatch.delenv(name, raising=False)
    return made


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    made = tmp_path / "slots"
    made.mkdir()
    return made


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / ".ndf").mkdir(parents=True)
    (root / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": SUITES}}))
    return root


@pytest.fixture
def start(fake: FakeMachine, folder: Path, project: Path):
    """検査 1 本を始める関数。待つ秒の上限を超えれば `slots.Stopped`。"""

    def started(command: str = HEAVY, wait: int = 1800, **options) -> contextlib.AbstractContextManager[slots.Held]:
        given = {
            "limits": limits.Limits(2, 1, wait),
            "read_memory": lambda: PLENTY,
            "read_cpu": fake.read_cpu,
            "directory": folder,
            "poll": 10.0,
        }
        return slots.gate(command, project, options=slots.GateOptions(**{**given, **options}))

    return started


def _set(fake: FakeMachine, name: str, value: float) -> Callable[[], None]:
    return lambda: setattr(fake, name, value)


def test_a_check_waits_while_the_outside_load_is_high_and_starts_when_it_falls(fake, start, folder):
    fake.outside = 7.0
    reasons = []
    fake.at = [
        (100.0, lambda: reasons.extend(one.reason for one in check_waits.waiters(folder))),
        (200.0, _set(fake, "outside", 1.0)),
    ]
    with start():
        # 空きが 4 コア（外の負荷が 5 コア）になるのは、1 分の平均の 3 分の 1 が下がった後
        assert 200 <= fake.elapsed <= 262
    assert reasons == [check_waits.OUTSIDE]


def test_a_quiet_machine_starts_after_one_short_measurement(fake, start):
    with start() as first:
        pass
    with start() as second:
        pass
    assert (first.waited_seconds, second.waited_seconds) == (2, 0)  # 直近の標本があれば測り直さない


def test_only_one_check_starts_after_waiting_ten_minutes_for_the_outside_load(fake, start, folder):
    fake.outside = 9.0
    with start() as first:
        assert first.index is not None and 600 <= fake.elapsed < 620
        fake.checks = 4.0
        with pytest.raises(slots.Stopped), start(LIGHT, wait=1000):
            pass  # ほかに流れている検査があれば、10 分を超えても始めない
    fake.checks, began = 0.0, fake.elapsed
    with start(LIGHT):
        assert 600 <= fake.elapsed - began < 620


def test_waiting_behind_another_check_counts_toward_the_ten_minutes(fake, start, folder):
    fake.outside = 9.0
    ahead = check_waits.Wait(folder, 4, True, 1.0)
    ahead.place(check_waits.OUTSIDE)
    fake.at = [(900.0, ahead.remove)]
    with start():
        assert 900 <= fake.elapsed < 920  # 先の検査が抜けてから、さらに 10 分は待たない


def test_a_running_check_goes_on_when_the_outside_load_rises(fake, start, folder, monkeypatch):
    stopped = []
    monkeypatch.setattr(slots.process_group, "stop_group", lambda proc, **_: stopped.append(proc))
    with start(poll=0.001) as held:
        fake.outside = 9.0
        fake.sleep(60)
        with subprocess.Popen(["sleep", "0.05"]) as proc:  # 見張りが何周か見る間
            held.watch(proc)
            assert proc.wait() == 0
        with pytest.raises(slots.Stopped), start(LIGHT, wait=100):
            pass
    assert stopped == []
    assert [row["result"] for row in records.read_events(folder)] == [records.GAVE_UP, records.FINISHED]


def test_cpu_used_by_checks_is_not_outside_load(fake, start):
    with start():
        fake.checks = 4.0
        fake.sleep(30)
        with start(LIGHT) as light:
            assert light.waited_seconds <= 2


def test_cpu_a_finished_check_used_is_not_outside_load(fake, start):
    with start():
        fake.checks = 4.0
        fake.sleep(50)
    fake.checks = 0.0
    with start() as following:
        assert following.waited_seconds <= 2


@pytest.mark.parametrize("broken", ["unreadable", "unset"])
def test_a_check_starts_by_the_assigned_cpus_alone_when_the_load_cannot_be_measured(fake, start, project, broken):
    fake.outside = 9.0
    if broken == "unreadable":
        fake.readable = False
    else:
        (project / ".ndf" / "resources.json").write_text(json.dumps({"checks": {"free_cpu_percent": 0}}))
    with start() as first, start(LIGHT) as second, start(LIGHT) as third:
        assert (first.waited_seconds, second.waited_seconds, third.waited_seconds) == (0, 0, 0)
        with pytest.raises(slots.Stopped), start(LIGHT, wait=10):
            pass  # CPU の割り当て（6）は、そのまま効く
    with pytest.raises(slots.Stopped), start(wait=10, read_memory=lambda: 0):
        pass  # メモリの下限も、そのまま効く


@pytest.mark.parametrize("text", ["", "{", "[]", '{"samples": 3}', '{"samples": [3, {}, {"at": "x"}, {"at": 1, "checks": 1, "used": []}]}'])
def test_a_broken_cpu_record_is_measured_again(fake, start, folder, text):
    (folder / outside_load.FILE).write_text(text)
    with start() as held:
        assert held.index is not None and held.waited_seconds == 2
    assert json.loads((folder / outside_load.FILE).read_text())["samples"]


def test_an_unwritable_cpu_record_does_not_stop_checks(fake, start, folder):
    fake.outside = 9.0
    (folder / outside_load.FILE).mkdir()  # 読むことも書くこともできない
    with start() as held:
        assert held.index is not None and held.waited_seconds == 2


# --- 空いている CPU の計算 ---


def _sample(ago: float, assigned: int, used: float) -> outside_load.Sample:
    return outside_load.Sample(NOW - ago, assigned, {"machine": used})


@pytest.mark.parametrize(
    ("samples", "used", "assigned", "free"),
    [
        ([_sample(60, 0, 0)], 120.0, 0, 7.0),  # 1 分の平均で 2 コアを、検査の外の仕事が使っている
        ([_sample(60, 4, 0)], 360.0, 4, 3.0),  # 6 コアのうち 4 コアは検査
        ([_sample(60, 4, 0), _sample(30, 0, 120)], 120.0, 0, 9.0),  # 30 秒前に終わった検査
        ([_sample(80, 0, 0), _sample(60, 0, 500)], 500.0, 0, 9.0),  # 1 分より前の使い方は見ない
        ([_sample(60, 4, 0)], 60.0, 4, 5.0),  # 割り当てより使っていなくても、外の負荷は 0 より小さくしない
    ],
)
def test_free_cpus_follow_the_formula(samples, used, assigned, free):
    got = outside_load.free_cpus(samples, NOW, {"machine": CpuUse(CORES, used)}, assigned)
    assert got is not None and got.cpus == pytest.approx(free)


def test_the_tighter_of_the_machine_and_the_cgroup_decides():
    sample = outside_load.Sample(NOW - 60, 0, {"machine": 0, "box:/": 0})
    got = outside_load.free_cpus([sample], NOW, {"machine": CpuUse(64, 600), "box:/": CpuUse(4, 120)}, 0)
    assert got == outside_load.Free(2.0, 4)


def test_a_counter_that_went_back_is_not_compared():
    assert outside_load.free_cpus([_sample(60, 0, 500)], NOW, {"machine": CpuUse(CORES, 10)}, 0) is None


def test_a_single_core_machine_does_not_wait_for_a_completely_idle_core():
    assert outside_load.Free(0.5, 1).has_room(1, 100)
    assert not outside_load.Free(0.5, 2).has_room(1, 100)


def test_cpu_use_reads_the_machine_and_the_limited_cgroups(tmp_path):
    (tmp_path / "cpu.max").write_text("150000 100000\n")
    (tmp_path / "cpu.stat").write_text("usage_usec 2500000\nuser_usec 1\n")
    found = cpu_use((tmp_path, tmp_path / "missing"))
    assert found is not None
    machine_use = found.pop("machine")
    assert machine_use.cores >= 1 and machine_use.seconds > 0
    assert list(found.values()) == [CpuUse(1.5, 2.5)]


def test_start_and_end_of_a_check_are_recorded(fake, start, folder):
    with start():
        taken = json.loads((folder / outside_load.FILE).read_text())["samples"][-1]
    left = json.loads((folder / outside_load.FILE).read_text())["samples"][-1]
    assert (taken["checks"], left["checks"]) == (4, 0)


def test_budget_reads_the_outside_rules_from_the_settings(project, monkeypatch):
    monkeypatch.setattr(machine, "cpu_count", lambda: CORES)
    (project / ".ndf" / "resources.json").write_text(json.dumps({"checks": {"free_cpu_percent": 50, "outside_wait_seconds": 30}}))
    assert limits.load_budget(project, limits.Limits(2, 1, 60)) == cpu_budget.Budget(6, 4, 2, 50, 30)
