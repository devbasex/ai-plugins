"""`ndf run` の型検査と lint のスロット（#6714）: 設定の `lint_slots` があるときだけ、AI と検査の工程の静的解析を同じ本数で待たせる。"""

from __future__ import annotations

import json
import os
import shlex
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf import slot_pool
from ndf.adapters import launch_slot
from ndf.contracts import causes
from ndf.domains.run import children, test_waits
from ndf.domains.run.ai import Failed
from ndf.domains.run.outside import Outside
from ndf.testing import bash_gate, command, slots, wait_marks

SUITES = [
    {"name": "vitest", "runner": "vitest", "command": "npm test"},
    {"name": "typecheck", "runner": "tsc", "kind": "lint", "command": "npm run typecheck"},
    {"name": "eslint", "runner": "eslint", "kind": "lint", "command": "npm run lint"},
]
TYPECHECKS = ["npm run typecheck", "npx tsc --noEmit -p .", "npm run typecheck -w apps/web"]
TYPECHECK = TYPECHECKS[0]
TEST_SLOTS = {"max_runs": 1, "memory_floor_mib": 1, "wait_limit_seconds": 600}


@pytest.fixture
def ran(tmp_path: Path) -> Path:
    """偽の `npm`・`npx` が、呼ばれた引数を 1 行ずつ書くファイル。"""
    return tmp_path / "ran.txt"


@pytest.fixture
def project(tmp_path: Path, ran: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "project"
    (root / ".ndf").mkdir(parents=True)
    _suites(root)
    _lint_slots(root, {"max_runs": 1})
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("npm", "npx", "ndf"):
        fake = bin_dir / name
        fake.write_text(f'#!/bin/sh\necho "$@" >> {shlex.quote(str(ran))}\n')
        fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv(slots.SLOTS_DIR_ENV, str(tmp_path / "slots"))
    for name in (slots.HELD_ENV, slots.CI_ENV, wait_marks.ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(root)
    return root


def _suites(root: Path, **test: object) -> None:
    (root / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": SUITES, **test}}))


def _lint_slots(root: Path, section: object | None) -> None:
    lint = {} if section is None else {"lint_slots": section}
    (root / ".ndf" / "resources.json").write_text(json.dumps({"test_slots": TEST_SLOTS, **lint}))


def _decide(root: Path, text: str) -> dict | None:
    """AI が打った Bash `text` への hook の回答（何もしないなら None）。"""
    ndf_bin = root.parent / "bin" / "ndf"
    decided = bash_gate.decide({"tool_name": "Bash", "tool_input": {"command": text}, "cwd": str(root)}, str(ndf_bin), environ={})
    return None if decided is None else decided["hookSpecificOutput"]


def _ai_runs(root: Path, text: str) -> int:
    """AI が打った Bash を、hook が書き換えたコマンド（`ndf test-slot run`）のとおりに流す。"""
    out = _decide(root, text)
    assert out is not None and out["permissionDecision"] == "allow"
    return command.main(shlex.split(out["updatedInput"]["command"])[2:])


def _swap_time(monkeypatch: pytest.MonkeyPatch, **swapped: object) -> None:
    """`slots` の時計と待ちだけを差し替える。`time.sleep` そのものを替えると、同じプロセスに残る別のスレッドの待ちまで数えてしまう（#7817）。"""
    monkeypatch.setattr(slots, "time", SimpleNamespace(**{"time": time.time, "monotonic": time.monotonic, "sleep": time.sleep, **swapped}))


def _no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """待ちに入ったら、本物の時間を待たずに上限を過ぎたことにする。"""
    passed = [0.0]
    _swap_time(monkeypatch, monotonic=lambda: time.monotonic() + passed[0], sleep=lambda seconds: passed.__setitem__(0, passed[0] + 1000))


@pytest.mark.parametrize("text", TYPECHECKS)
def test_the_second_typecheck_waits_for_the_first_and_the_wait_is_not_counted(project, ran, tmp_path, monkeypatch, text):
    first = slots.gate(TYPECHECK, project)  # 別の `ndf run` の型検査
    first.__enter__()
    seen: list = []

    def the_first_ends(_seconds: float) -> None:
        folder = Path(os.environ[wait_marks.ENV])
        # 待つ間は何も流れず、600 秒待てば 600 秒が AI の時間の上限から外れる
        seen.append((ran.exists(), wait_marks.paused_seconds(folder, time.time() + 600)))
        first.__exit__(None, None, None)

    _swap_time(monkeypatch, sleep=the_first_ends)
    with children.owned_by_issue(tmp_path / "records", 6714), test_waits.call_marks() as (env, _paused):
        monkeypatch.setenv(wait_marks.ENV, env[wait_marks.ENV])
        assert _ai_runs(project, text) == 0

    assert seen == [(False, pytest.approx(600, abs=30))]
    assert ran.read_text().split() == shlex.split(text)[1:]


def test_check_step_and_ai_count_the_same_slot(project, ran, tmp_path, monkeypatch):
    _no_wait(monkeypatch)
    outside = Outside(tmp_path, "o/r", "Read")
    with slots.gate("npm run lint", project):  # 検査の工程が打つ lint
        assert _ai_runs(project, TYPECHECK) == causes.exit_code("wait_timeout")
        with pytest.raises(Failed) as stopped:
            outside.command(TYPECHECK, project, 30)
    assert stopped.value.transient and not ran.exists()

    assert outside.command(TYPECHECK, project, 30) is None and ran.exists()


def test_lint_neither_waits_for_a_test_nor_holds_back_tests_and_ai_launches(project, monkeypatch):
    _no_wait(monkeypatch)
    with slots.gate("npm test", project) as test, slots.gate(TYPECHECK, project) as lint:
        assert test.index is not None and lint.index is not None
    with slots.gate(TYPECHECK, project), slots.gate("npm test", project) as test:
        assert test.index is not None
    # AI の起動の分（テスト 1 本の重み）は、静的解析が流れていても減らない
    full = {"directory": slots.slots_location(), "capacity": slot_pool.weight_mib(launch_slot.KIND), "owner": {"kind": launch_slot.KIND}}
    with slots.gate(TYPECHECK, project):
        taken = launch_slot._try_take(**full, lock_seconds=1)
        assert taken is not None
        taken.release()


def test_without_the_setting_lint_runs_without_a_slot(project, ran, tmp_path):
    _lint_slots(project, None)

    assert [_decide(project, text) for text in [*TYPECHECKS, "npm run lint"]] == [None] * 4
    with slots.gate(TYPECHECK, project) as held:
        assert held.index is None
    assert Outside(tmp_path, "o/r", "Read").command(TYPECHECK, project, 30) is None and ran.exists()


def test_only_the_named_suites_wait(project):
    _lint_slots(project, {"suites": ["typecheck"]})

    assert _decide(project, "npm run lint") is None
    assert _decide(project, TYPECHECK) is not None


def test_whole_lint_is_not_refused_when_tests_run_on_ci_only(project):
    _suites(project, ci={"only": True})

    for text in [*TYPECHECKS, "npm run lint"]:
        out = _decide(project, text)
        assert out is not None and out["permissionDecision"] == "allow"
    test = _decide(project, "npm test")
    assert test is not None and test["permissionDecision"] == "deny"


@pytest.mark.parametrize("broken", [{"max_runs": 0}, {"suites": "typecheck"}, "1"])
def test_broken_setting_stops_neither_the_ai_nor_the_check_step(project, ran, tmp_path, broken):
    _lint_slots(project, broken)

    assert _decide(project, TYPECHECK) is None
    assert Outside(tmp_path, "o/r", "Read").command(TYPECHECK, project, 30) is None and ran.exists()
    with launch_slot.held("claude", cwd=project) as env:  # AI の起動も止めない
        assert env
    assert _decide(project, "npm test") is not None  # テストのスロットは効いたまま
