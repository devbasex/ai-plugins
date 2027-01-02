"""割り当てた CPU の数を、実行器のワーカーの数として渡す（#8210）。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import git_sandbox
import pytest

from ndf.testing import check_kinds, limits, machine, slots, workers

SUITES = [
    {"name": "unit", "runner": "vitest", "command": "npm test"},
    {"name": "old", "runner": "jest", "command": "npm run jest"},
    {"name": "api", "runner": "pytest", "command": "./test.sh"},
]


def _given(command: str, tmp_path: Path, cpus: int = 2, environ: dict[str, str] | None = None) -> workers.Given:
    return workers.assign(command, cpus, tmp_path, SUITES, {} if environ is None else environ)


@pytest.mark.parametrize(
    ("command", "fitted"),
    [
        ("pytest -n 8 .", "pytest -n 2 ."),
        ("pytest -n8 .", "pytest -n2 ."),
        ("pytest --numprocesses=8 .", "pytest --numprocesses=2 ."),
        ("cd 'a b' && uv run pytest -n 8 \"x y\" 2>&1 | tail -n 50", "cd 'a b' && uv run pytest -n 2 \"x y\" 2>&1 | tail -n 50"),
        ("pytest -n 8 a; pytest -n 1 b", "pytest -n 2 a; pytest -n 1 b"),
        ("# 全体\npytest -n 8 .  # -n 9", "# 全体\npytest -n 2 .  # -n 9"),
        ("nice -n 10 pytest .", "nice -n 10 pytest ."),
        ("pytest -n auto .", "pytest -n auto ."),  # 環境変数が効く
        ("npx vitest run --maxWorkers=8", "npx vitest run --maxWorkers=2"),
        ("npx vitest run", "npx vitest run"),
        ("playwright test", "playwright test --workers=2"),
        ("npx playwright test e2e --workers 8", "npx playwright test e2e --workers 2"),
        ("playwright test --workers=50%", "playwright test --workers=2"),
        ("playwright test -j 1", "playwright test -j 1"),
        ("playwright test --debug", "playwright test --debug"),
        ("playwright show-report", "playwright show-report"),
        ("npx jest src && echo ok", "npx jest --maxWorkers=2 src && echo ok"),
        ("jest -i", "jest -i"),
        ("eslint --concurrency=8 .", "eslint --concurrency=2 ."),
        ("eslint .", "eslint ."),
        ("vendor/bin/paratest", "vendor/bin/paratest --processes=2"),
        ("php vendor/bin/paratest -p8 tests", "php vendor/bin/paratest -p2 tests"),
        ("vendor/bin/paratest -p auto", "vendor/bin/paratest -p 2"),
        ("vendor/bin/paratest --processes 1", "vendor/bin/paratest --processes 1"),
        ("vendor/bin/paratest --max-processes=8", "vendor/bin/paratest --max-processes=2"),
        ("php artisan test --parallel", "php artisan test --parallel --processes=2"),
        ("php artisan test -p tests/Unit", "php artisan test -p --processes=2 tests/Unit"),
        ("php artisan test --without-tty --parallel", "php artisan test --without-tty --parallel --processes=2"),
        ("php artisan test --processes=8 --parallel", "php artisan test --processes=2 --parallel"),
        ("php artisan test --parallel --processes=auto", "php artisan test --parallel --processes=2"),
        ("php artisan test --parallel --processes=1", "php artisan test --parallel --processes=1"),
        ("php artisan test --parallel -p8", "php artisan test --parallel --processes=2 -p8"),  # artisan は `-p8` の数を読まない
        ("vendor/bin/pest --parallel", "vendor/bin/pest --parallel --processes=2"),
        ("php vendor/bin/pest -p tests/Unit", "php vendor/bin/pest -p --processes=2 tests/Unit"),
        ("vendor/bin/pest --processes=8 --parallel", "vendor/bin/pest --processes=2 --parallel"),
        ("vendor/bin/pest --parallel --processes 8", "vendor/bin/pest --parallel --processes 2"),
        ("vendor/bin/pest --parallel --processes=auto", "vendor/bin/pest --parallel --processes=2"),
        ("vendor/bin/pest --parallel --processes=1", "vendor/bin/pest --parallel --processes=1"),
        ("vendor/bin/pest --parallel --max-processes=8", "vendor/bin/pest --parallel --max-processes=2"),
        ("vendor/bin/pest -p8", "vendor/bin/pest -p2"),  # pest は `-p8` の数を読む
        ("vendor/bin/pest --parallel -p1", "vendor/bin/pest --parallel -p1"),
        ("vendor/bin/pest --parallel --todos", "vendor/bin/pest --parallel --todos"),  # 直列に戻り、`--processes` で落ちる
        ("vendor/bin/pest --parallel --issue=3", "vendor/bin/pest --parallel --issue=3"),
        # 実行器が見えないコマンドは、suite の runner の引数だけを書き換える
        ("npm run jest -- --maxWorkers=8", "npm run jest -- --maxWorkers=2"),
        ("./test.sh -n 8", "./test.sh -n 2"),
        ("./other.sh -n 8", "./other.sh -n 8"),
        ("npm run jest", "npm run jest"),
        # コンテナの中には環境変数が届かない
        ("docker compose exec -T web npx vitest run", "docker compose exec -T web npx vitest --maxWorkers=2 run"),
        ("docker compose run --rm app pytest -n auto", "docker compose run --rm app pytest -n 2"),
        ("docker compose run -e A=1 vitest yarn vitest run", "docker compose run -e A=1 vitest yarn vitest --maxWorkers=2 run"),
        ("docker compose exec app php artisan test --parallel", "docker compose exec app php artisan test --parallel --processes=2"),
        ("docker compose exec app vendor/bin/pest --parallel", "docker compose exec app vendor/bin/pest --parallel --processes=2"),
        ("docker compose run vitest yarn test", "docker compose run vitest yarn test"),  # サービスの名前
        # 現状固定: 引数を足さないときも、書いた数は割り当てに収める
        ("jest -i --maxWorkers=8", "jest -i --maxWorkers=2"),
        ("playwright show-report --workers=8", "playwright show-report --workers=2"),
        ("playwright", "playwright"),
        ("docker compose exec app npx eslint --concurrency=auto .", "docker compose exec app npx eslint --concurrency=2 ."),
        ("docker compose exec app npx vitest --no-file-parallelism", "docker compose exec app npx vitest --no-file-parallelism"),
        # 語を見分けられないものは変えない
        ("pytest -n 8 - <<E\nx\nE", "pytest -n 8 - <<E\nx\nE"),
        ("pytest -n 8 'x", "pytest -n 8 'x"),
        ("pytest -n $N .", "pytest -n $N ."),
    ],
)
def test_written_and_missing_numbers_are_fitted_to_the_assigned_cpus(tmp_path, command, fitted):
    assert _given(command, tmp_path).command == fitted


@pytest.mark.parametrize(
    "command",
    [
        "php artisan test",
        "php artisan test --filter=ParallelTest tests/Unit",
        "php artisan horizon:supervisor --max-processes=8 --parallel",  # テストでない
        "vendor/bin/phpunit --testsuite Unit",
        "vendor/bin/pest",
        "vendor/bin/pest --filter=ParallelTest tests/Unit",
        "docker compose exec app php artisan test",
    ],
)
def test_php_tests_that_are_not_parallel_are_not_rewritten(tmp_path, command):
    assert _given(command, tmp_path).command == command


def test_runners_read_the_number_from_the_environment(tmp_path):
    env = _given("npm test", tmp_path, environ={"PYTEST_XDIST_AUTO_NUM_WORKERS": "1", "VITEST_MAX_WORKERS": "16"}).env
    assert env["NDF_CHECK_CPUS"] == env["VITEST_MAX_WORKERS"] == env["VITEST_MAX_FORKS"] == "2"
    assert env["PYTEST_XDIST_AUTO_NUM_WORKERS"] == "1"  # 利用者が決めた、割り当てより小さい数は増やさない


@pytest.mark.parametrize("is_git", [True, False])
def test_a_runner_set_to_run_serially_is_not_made_parallel(tmp_path, is_git):
    if is_git:
        git_sandbox.sh(tmp_path, "init", "-q")
    (tmp_path / "vitest.config.ts").write_text("export default { test: { fileParallelism: false } }")
    (tmp_path / "playwright.config.ts").write_text("export default { workers: 1 }")
    assert "VITEST_MAX_WORKERS" not in _given("npx vitest run", tmp_path).env
    assert _given("playwright test", tmp_path).command == "playwright test"
    assert _given("npx vitest run", tmp_path, cpus=1).env["VITEST_MAX_WORKERS"] == "1"


def _launched(held: slots.Held, command: str, cwd: Path) -> str:
    """検査の子に見える環境とコマンドで、pytest が起動したワーカーの数を返す。"""
    env = {**os.environ, **held.env, "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}"}
    found = subprocess.run(held.command or command, shell=True, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    return found.stdout


@pytest.mark.parametrize("written", ["auto", "8"])
def test_pytest_starts_no_more_workers_than_the_assigned_cpus(tmp_path, monkeypatch, written):
    monkeypatch.setattr(machine, "cpu_count", lambda: 4)  # 上限 2。重いテストの割り当ては 1
    for name in (slots.HELD_ENV, slots.CI_ENV, "PYTEST_ADDOPTS"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "test_a.py").write_text("def test_a(worker_id):\n    assert worker_id == 'gw0'\n")
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    command = f"python -m pytest -p no:cacheprovider -n {written} ."
    options = slots.GateOptions(
        kind=check_kinds.DIRECT, limits=limits.Limits(1, 1, 0), directory=tmp_path / "slots", read_memory=lambda: 10**9
    )
    with slots.gate(command, tmp_path, options=options) as held:
        out = _launched(held, command, tmp_path)
    assert "1 worker" in out and "1 passed" in out


def test_vitest_receives_the_assigned_cpus(tmp_path, monkeypatch):
    monkeypatch.setattr(machine, "cpu_count", lambda: 9)
    for name in (slots.HELD_ENV, slots.CI_ENV, "VITEST_MAX_WORKERS"):
        monkeypatch.delenv(name, raising=False)
    options = slots.GateOptions(
        kind=check_kinds.DIRECT, suites=SUITES, limits=limits.Limits(1, 1, 0), directory=tmp_path / "slots", read_memory=lambda: 10**9
    )
    with slots.gate("npx vitest run --maxWorkers=3", tmp_path, options=options) as held:
        assert held.env["VITEST_MAX_WORKERS"] == "3"  # 割り当ては、書いた数が少なければその数
    with slots.gate("npx vitest run --maxWorkers=12", tmp_path, options=options) as held:
        assert (held.env["VITEST_MAX_WORKERS"], held.command) == ("4", "npx vitest run --maxWorkers=4")
