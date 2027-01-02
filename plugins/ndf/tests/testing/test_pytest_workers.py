"""`pytest -n auto` のワーカーの数（`tests/support/pytest_workers.py`。#8177）。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import pytest_workers
from pytest_workers import MANY_WORKERS, TESTS_PER_WORKER, workers_for

REPO = Path(__file__).resolve().parents[4]
HOOK = "from pytest_workers import pytest_xdist_auto_num_workers"


@pytest.mark.parametrize(
    "tests, workers",
    [
        (1, 0),
        (TESTS_PER_WORKER * 2 - 1, 0),
        (TESTS_PER_WORKER * 2, 2),
        (TESTS_PER_WORKER * MANY_WORKERS - 1, MANY_WORKERS - 1),
        (TESTS_PER_WORKER * MANY_WORKERS, None),
    ],
)
def test_workers_follow_the_number_of_tests(tests, workers):
    assert workers_for(tests) == workers


@pytest.mark.parametrize(
    "args, launched",
    [
        (["test_few.py"], False),
        (["test_many.py::test_0", "test_many.py::test_1"], False),
        (["test_many.py"], True),
        (["."], True),
        (["test_few.py", "-n", "2"], True),  # 数を名指しした実行は変えない
    ],
)
def test_a_few_tests_run_without_starting_workers(tmp_path, args, launched):
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (tmp_path / "conftest.py").write_text(f"{HOOK}\n")
    (tmp_path / "test_few.py").write_text("def test_a(): pass\n")
    (tmp_path / "test_many.py").write_text("\n".join(f"def test_{i}(): pass" for i in range(TESTS_PER_WORKER * 2)))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "SHARD_"))}
    env["PYTHONPATH"] = str(Path(pytest_workers.__file__).parent)
    command = [sys.executable, "-m", "pytest", "-v", "-n", "auto", *args]
    result = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert ("[gw" in result.stdout) is launched


@pytest.mark.parametrize("conftest", ["conftest.py", "plugins/ndf/tests/conftest.py"])
def test_both_test_environments_read_the_hook(conftest):
    assert HOOK in (REPO / conftest).read_text(encoding="utf-8")


def test_scoped_runs_let_the_hook_choose_the_workers():
    suites = json.loads((REPO / ".ndf" / "project.json").read_text(encoding="utf-8"))["test"]["suites"]
    commands = [s["scope_command"] for s in suites if s["runner"] == "pytest"]
    assert commands and all(" -n auto --maxprocesses=4 " in c for c in commands)
