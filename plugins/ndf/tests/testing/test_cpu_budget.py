"""手元の検査の CPU の割り当て（#8176）: 重いテスト・軽いテスト・静的解析の合計を 1 つの上限に収め、互いに待たせ続けない。"""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import git_sandbox
import pytest

import ndf
from ndf import identity, slot_pool
from ndf.adapters import launch_slot
from ndf.core import settings
from ndf.domains.settings import cli as settings_cli
from ndf.testing import check_kinds, check_waits, limits, machine, records, slots, weight

SUITES = [
    {"name": "unit", "runner": "pytest", "command": "pytest ."},
    {"name": "typecheck", "runner": "tsc", "kind": "lint", "command": "npm run typecheck"},
    {"name": "eslint", "runner": "eslint", "kind": "lint", "command": "npm run lint"},
]
HEAVY, LIGHT, TYPECHECK, LINT = "pytest .", "pytest tests/test_a.py", "npm run typecheck", "npm run lint"
PLENTY = 10**9
ONE_RUN = limits.Limits(1, 1, 60)


@pytest.fixture(autouse=True)
def nine_cores(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(machine, "cpu_count", lambda: 9)
    for name in (slots.HELD_ENV, slots.CI_ENV):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """スロットの保存先。"""
    made = tmp_path / "slots"
    made.mkdir()
    monkeypatch.setenv(slots.SLOTS_DIR_ENV, str(made))
    return made


def _project(root: Path, *, suites: list[dict] = SUITES, **resources: object) -> Path:
    """`.ndf/` を置いたリポジトリ。`resources` が無ければ、検査の設定を書かない。"""
    (root / ".ndf").mkdir(parents=True)
    (root / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": suites}}))
    if resources:
        (root / ".ndf" / "resources.json").write_text(json.dumps(resources))
    return root


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return _project(tmp_path / "project")


@contextlib.contextmanager
def _started(command: str, cwd: Path) -> Iterator[slots.Held | None]:
    """待たずに 1 度だけ取りに行く検査。始められなければ None。"""
    options = slots.GateOptions(limits=limits.Limits(2, 1, 0), read_memory=lambda: PLENTY)
    with contextlib.ExitStack() as stack:
        try:
            held = stack.enter_context(slots.gate(command, cwd, options=options))
        except slots.Stopped:
            held = None
        yield held


def _used(folder: Path) -> int:
    """スロットの記述に書いた割り当ての合計。"""
    return sum(json.loads(path.read_text())["cpus"] for path in folder.glob("slot-*.json"))


@contextlib.contextmanager
def _waiting(folder: Path, cpus: int, is_big: bool, since: float = 1.0) -> Iterator[None]:
    """順番を待つ、ほかの検査。"""
    wait = check_waits.Wait(folder, cpus, is_big, since)
    wait.place(check_waits.CPU)
    try:
        yield
    finally:
        wait.remove()


@pytest.mark.parametrize(
    ("cores", "total", "heavy"),
    [(1, 2, 1), (2, 2, 1), (4, 2, 1), (8, 5, 4), (9, 6, 4), (16, 11, 4)],
)
def test_limit_is_seventy_percent_of_the_cores_and_a_heavy_test_leaves_one(tmp_path, monkeypatch, cores, total, heavy):
    monkeypatch.setattr(machine, "cpu_count", lambda: cores)
    budget = limits.load_budget(tmp_path, ONE_RUN)
    assert (budget.total, budget.demand(slot_pool.TEST_KIND).cpus) == (total, heavy)


def test_limit_can_be_changed_for_each_machine(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
    monkeypatch.delenv("NDF_IN_CONTAINER", raising=False)
    root = _project(tmp_path / "repo", checks={"cpu_percent": 90})
    git_sandbox.sh(root, "init", "-q")
    assert limits.load_budget(root, ONE_RUN).total == 8
    settings_cli.main(["set", "resources.checks.cpu_percent", "50", "--scope", "pc", "--root", str(root)])
    capsys.readouterr()
    assert limits.load_budget(root, ONE_RUN).total == 4  # PC の値が、リポジトリの値より優先する


def test_checks_of_several_runs_never_take_more_than_the_limit_together(folder, tmp_path):
    roots = [_project(tmp_path / name) for name in ("a", "b")]
    started = []
    with contextlib.ExitStack() as stack:
        for command in (LINT, HEAVY, LIGHT, TYPECHECK, LIGHT, HEAVY, LINT, LIGHT):
            for root in roots:
                if stack.enter_context(_started(command, root)) is not None:
                    started.append(command)
                assert _used(folder) <= 6
        assert _used(folder) == 6
    assert started == [LINT, LINT, HEAVY]


def test_lint_is_counted_in_a_repository_without_the_setting(folder, project):
    with contextlib.ExitStack() as stack:
        started = [stack.enter_context(_started(TYPECHECK, project)) is not None for _ in range(7)]
    assert started == [True] * 6 + [False]


def test_light_check_starts_before_the_running_heavy_test_ends(folder, project):
    with _started(HEAVY, project) as heavy, _waiting(folder, 4, is_big=True):  # もう 1 本の重いテストが待っている
        with _started(LIGHT, project) as light, _started(TYPECHECK, project) as lint:
            assert heavy and light and lint


def test_small_machine_keeps_a_cpu_for_a_light_check(folder, project, monkeypatch):
    monkeypatch.setattr(machine, "cpu_count", lambda: 4)
    with _started(HEAVY, project) as heavy, _started(HEAVY, project) as second, _started(LIGHT, project) as light:
        assert heavy and light and second is None


def test_light_checks_leave_room_for_a_waiting_heavy_test(folder, project):
    with _started(LINT, project), _started(LINT, project):
        with _waiting(folder, 4, is_big=True):
            with _started(LIGHT, project) as light:
                assert light is None
        with _started(HEAVY, project) as heavy:
            assert heavy


@pytest.mark.parametrize(("waiting", "command"), [((4, True), HEAVY), ((1, False), LIGHT)])
def test_a_check_waiting_longer_goes_first(folder, project, waiting, command):
    with _waiting(folder, *waiting):
        with _started(command, project) as later:
            assert later is None
    with _started(command, project) as alone:
        assert alone


def test_heavy_tests_still_follow_max_runs(folder, tmp_path):
    root = _project(tmp_path / "wide", checks={"cpu_percent": 100, "test_cpus": 2})
    with _started(HEAVY, root) as first, _started(HEAVY, root) as second, _started(HEAVY, root) as third:
        assert first and second and third is None  # CPU は 9 のうち 4 しか使っていないが、本数は 2 まで


@pytest.mark.parametrize(
    ("command", "cpus"),
    [
        ("pytest -n 2 .", 2),
        ("pytest -n8 .", 4),
        ("pytest --numprocesses=3 tests", 3),
        ("pytest -n auto .", 4),
        ("pytest -n 0 .", 1),
        ("pytest . | head -n 1", 4),
        ("nice -n 1 pytest .", 4),
        ("pytest -n 2 a && pytest -n 3 b", 3),
        ("pytest -n 2 a && pytest b", 4),
        (LIGHT, 1),
        (LINT, 1),
        ("npm run wide", 3),
        ("npm run huge", 5),
        ("npm run lint && npm run wide", 3),
    ],
)
def test_cpus_follow_the_written_workers_and_the_suite(tmp_path, command, cpus):
    wide = {"runner": "npm", "kind": "lint"}
    more = [{**wide, "name": "wide", "command": "npm run wide", "cpus": 3}, {**wide, "name": "huge", "command": "npm run huge", "cpus": 50}]
    root = _project(tmp_path / "project", suites=[*SUITES, *more])
    kind = check_kinds.kind_of(command, root)
    assert kind is not None
    assert check_kinds.demand_of(command, root, kind, limits.load_budget(root, ONE_RUN)).cpus == cpus


def test_workers_in_a_suite_command_with_a_hidden_runner_are_read():
    suite = {"name": "unit", "runner": "vitest", "command": "CI=1 npm test -- --maxWorkers=2"}
    assert weight.parallel_count("CI=1 npm test -- --maxWorkers=2", [suite]) == 2
    assert weight.parallel_count("./other.sh -n 2", [suite]) is None


def test_a_record_of_an_older_version_is_counted_by_its_kind(folder, project):
    with _started(HEAVY, project) as heavy:
        assert heavy
        path = folder / f"slot-{heavy.index}.json"
        row = json.loads(path.read_text())
        del row["cpus"]
        path.write_text(json.dumps(row))
        with contextlib.ExitStack() as stack:
            started = [stack.enter_context(_started(LINT, project)) is not None for _ in range(3)]
    assert started == [True, True, False]


# --- 壊れた記録でも検査を止めない ---


@pytest.mark.parametrize("text", ["", "{", "[]", "{}", '{"cpus": "x", "kind": 3}', '{"kind": []}'])
def test_unreadable_slot_record_does_not_stop_checks(folder, project, text):
    with _started(HEAVY, project) as broken:
        assert broken
        (folder / f"slot-{broken.index}.json").write_text(text)
        for command in (HEAVY, LIGHT, TYPECHECK):
            with _started(command, project) as held:
                assert held and held.index is not None


@pytest.mark.parametrize(
    "text", ["", "{", "[]", "{}", '{"since": "x", "cpus": 4, "is_big": true}', '{"since": 1, "cpus": 0, "is_big": true}']
)
def test_unreadable_wait_record_neither_stops_checks_nor_counts_as_a_wait(folder, project, text):
    (folder / f"{check_waits.PREFIX}1-x.json").write_text(text)
    lock = slot_pool.try_lock(folder / f"{check_waits.PREFIX}1-x.lock")  # 置いたプロセスは生きている
    assert lock is not None
    with _started(HEAVY, project) as held:
        assert held and held.index is not None
    assert check_waits.longest_wait_seconds(folder) == 0
    lock.release()


@pytest.mark.parametrize("name", ["pool.lock", "slot-0.lock", "slot-0.json", "events.jsonl", "check-wait-1-x.json"])
def test_an_unusable_file_in_the_folder_does_not_stop_checks(folder, project, name):
    (folder / name).mkdir()  # 開くことも書くこともできない
    for command in (HEAVY, LIGHT, TYPECHECK):
        with _started(command, project) as held:
            assert held is not None


def test_folder_that_becomes_unwritable_during_a_check_keeps_its_result(folder, project, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise PermissionError(13, "書けない")

    with _started(HEAVY, project) as held:
        assert held
        monkeypatch.setattr(Path, "unlink", refuse)


def test_wait_record_that_cannot_be_written_lets_the_check_run(folder, project, monkeypatch):
    def refuse(path, _data):
        raise PermissionError(13, "書けない", str(path))

    options = slots.GateOptions(limits=ONE_RUN, read_memory=lambda: PLENTY)
    with _started(HEAVY, project):
        monkeypatch.setattr(slot_pool, "write_json", refuse)
        with slots.gate(HEAVY, project, options=options) as held:
            assert held.index is None and held.note


# --- 待ちの記述 ---


def test_longest_wait_is_read_and_ends_with_the_wait(folder):
    with _waiting(folder, 4, is_big=True, since=100.0), _waiting(folder, 1, is_big=False, since=40.0):
        assert check_waits.longest_wait_seconds(folder, now=700.0) == 660
    assert check_waits.longest_wait_seconds(folder, now=700.0) == 0
    assert list(folder.iterdir()) == []
    assert check_waits.longest_wait_seconds(folder / "missing") == 0


def test_waiting_check_leaves_its_record_only_while_it_waits(folder, project, monkeypatch):
    seen = []
    options = slots.GateOptions(limits=ONE_RUN, read_memory=lambda: PLENTY)
    first = slots.gate(HEAVY, project, options=options)
    first.__enter__()

    def the_first_ends(_seconds: float) -> None:
        seen.extend((one.cpus, one.is_big, one.reason) for one in check_waits.waiters(folder))
        first.__exit__(None, None, None)

    monkeypatch.setattr(slots, "time", SimpleNamespace(time=time.time, monotonic=time.monotonic, sleep=the_first_ends))
    with slots.gate(HEAVY, project, options=options):
        assert check_waits.waiters(folder) == []
    assert seen == [(4, True, check_waits.CPU)]


def test_record_left_by_a_dead_process_is_not_a_wait(folder, project):
    code = (
        "import os, sys; from pathlib import Path; from ndf.testing import check_waits\n"
        "check_waits.Wait(Path(sys.argv[1]), 4, True, 1.0).place('cpu'); os._exit(0)"
    )
    env = {"PYTHONPATH": str(Path(ndf.__file__).parents[1])}
    subprocess.run([sys.executable, "-c", code, str(folder)], env=env, check=True)
    assert len(list(folder.glob("check-wait-*.json"))) == 1

    with _started(HEAVY, project) as held:
        assert held
    assert check_waits.longest_wait_seconds(folder) == 0
    assert list(folder.glob("check-wait-*")) == []


# --- AI の起動を減らさない ---


def _launches(folder: Path) -> int:
    """待たずに同時に起動できる AI の数。"""
    taken: list[slot_pool.Taken] = []
    while (one := launch_slot._try_take(folder, ONE_RUN.capacity_mib, {"kind": launch_slot.KIND}, 1)) is not None:
        taken.append(one)
    for one in taken:
        one.release()
    return len(taken)


def test_ai_launches_are_not_reduced_while_checks_use_every_cpu(folder, project):
    free = _launches(folder)
    assert free > 0
    with _started(HEAVY, project), _started(LIGHT, project), _started(LINT, project):
        with _waiting(folder, 4, is_big=True):
            assert _used(folder) == 6
            assert _launches(folder) == free


def test_checks_do_not_wait_for_ai_launches(folder, project):
    taken = slot_pool.take(folder, PLENTY, 1, {"kind": launch_slot.KIND})
    assert taken is not None
    with _started(HEAVY, project) as held:
        assert held
    taken.release()


def test_each_check_is_recorded_with_its_kind(folder, project):
    for command in (HEAVY, LIGHT, LINT):
        with _started(command, project):
            pass
    finished = [(row["kind"], row["result"]) for row in records.read_events(folder)]
    assert finished == [("whole", "finished"), ("light", "finished"), ("lint", "finished")]


# --- SSOT と利用者向けの文書 ---


def test_readme_tables_match_the_schema():
    readme = (identity.ROOT / "README.md").read_text(encoding="utf-8")
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in readme.splitlines() if line.startswith("|")]
    checks = settings.file_schema("resources.json")["properties"]["checks"]
    written = {row[0]: row[2] for row in rows if row[0].startswith("`checks.")}
    assert written == {f"`checks.{key}`": f"`{found['default']}`" for key, found in checks["properties"].items()}
    stages = [[row["when"], row["runs"], row["by"]] for row in checks["x-ndf-stages"]]
    assert stages and [row for row in rows if row in stages] == stages
