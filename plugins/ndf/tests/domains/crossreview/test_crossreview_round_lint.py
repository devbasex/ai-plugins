"""ラウンドの静的解析（`round_lint`）と、`core/route/lint.py` の `run_tracked`・キーごとの合格の記録・オーナーつきの回収（#5304 Task 8）。

コマンドを起動する関数と木の照会を差し替え、子のプロセスも実際の時間も使わない。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ndf.core.route import lint
from ndf.domains.crossreview import round_lint as rl
from ndf.domains.crossreview import round_tests
from ndf.testing import scoped


def suite(name: str, command: str = "") -> scoped.LintSuite:
    return scoped.LintSuite(name, command or f"run-{name}")


def settings(*suites: scoped.LintSuite, advisory: tuple[str, ...] = ()) -> rl.Approved:
    return rl.Approved(tuple(suites), lint.LintBounds(frozenset(advisory), 120.0), ())


class Runner:
    def __init__(self, codes: dict[str, Any] | None = None) -> None:
        self.codes, self.commands = codes or {}, []

    def __call__(self, command: str, cwd: Path, timeout: float, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        code = self.codes.get(command, 0)
        if code == "timeout":
            raise subprocess.TimeoutExpired(command, timeout, output="")
        return subprocess.CompletedProcess(command, code, f"out {command}\n", "")


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    wt = tmp_path / "wt"
    wt.mkdir()
    monkeypatch.setattr(lint, "step_budget", lambda: 1000.0)
    monkeypatch.setattr(lint, "tree_state", lambda _cwd: "t1")
    run = SimpleNamespace(
        cfg=SimpleNamespace(worktree=wt), log_dir=tmp_path / "logs", record_pass=True, runner=Runner(), clock=lambda: 0.0, env_allow=()
    )
    return SimpleNamespace(run=run, tmp=tmp_path)


def test_judge_ignores_advisory_failures_and_splits_failed_and_not_run() -> None:
    a = settings(suite("a"), suite("adv"), advisory=("adv",))
    ok = lint.Ran("a", "run-a", 1, 0, True)
    bad_adv = lint.Ran("adv", "run-adv", 2, 1, advisory=True)
    assert rl.judge([ok, bad_adv], a).status == rl.PASSED
    bad = lint.Ran("a", "run-a", 1, 1)
    judged = rl.judge([bad, bad_adv], a)
    assert judged.status == rl.FAILED and judged.failed == (bad,)
    assert rl.judge([lint.Ran("a", "run-a", 1, timed_out=True), bad_adv], a).status == rl.NOT_RUN
    assert rl.judge([lint.Ran("a", "run-a", 1, skipped=True, skipped_by="not_found"), bad_adv], a).status == rl.NOT_RUN
    assert rl.judge([bad_adv], a).status == rl.NOT_RUN  # 結果が返らなかった


def test_judge_not_run_wins_over_failed() -> None:
    a = settings(suite("a"), suite("b"))
    got = rl.judge([lint.Ran("a", "run-a", 1, 1), lint.Ran("b", "run-b", 2, timed_out=True)], a)
    assert got.status == rl.NOT_RUN


def test_budget_counts_only_the_lint_time(monkeypatch) -> None:
    monkeypatch.setattr(lint, "step_budget", lambda: 100.0)
    budget = rl.Budget()
    assert budget.left() == 100.0
    budget.spend(30.0)
    assert budget.left() == 70.0
    budget.spend(500.0)
    assert budget.left() == 0.0


def test_settings_digest_changes_with_the_advisory_set() -> None:
    assert rl.settings_digest(settings(suite("a"))) != rl.settings_digest(settings(suite("a"), advisory=("a",)))
    assert rl.settings_digest(settings(suite("a"))) == rl.settings_digest(settings(suite("a")))


def test_check_never_starts_a_suite_when_local_is_not_ok(env) -> None:
    got = rl.check(env.run, settings(suite("a")), rl.Budget(), False)
    assert got.status == rl.UNTRUSTED and env.run.runner.commands == [] and not env.run.log_dir.exists()


def test_check_without_suites_is_none(env) -> None:
    assert rl.check(env.run, settings(), rl.Budget(), True).status == rl.NONE


def test_check_runs_the_suites_and_a_pass_writes_the_result_and_the_stamp(env) -> None:
    a = settings(suite("a"), suite("b"))
    got = rl.check(env.run, a, rl.Budget(), True)
    assert got.status == rl.PASSED and env.run.runner.commands == ["run-a", "run-b"]
    secret = lint.stamp_secret(env.run.log_dir)
    key, soft = lint.current_key(a.suites, a.bounds, "t1", secret)
    reused = lint.passed_before(env.run.log_dir, key, soft)
    assert reused is not None
    saved = json.loads((reused.run_dir / lint.RESULT_COPY).read_text())
    assert [i["position"] for i in saved["items"]] == [1, 2] and all(i["passed"] for i in saved["items"])


def test_a_pass_is_not_recorded_when_the_tree_changed_during_the_run(env, monkeypatch) -> None:
    trees = iter(["t1", "t2"])
    monkeypatch.setattr(lint, "tree_state", lambda _cwd: next(trees))
    assert rl.check(env.run, settings(suite("a")), rl.Budget(), True).status == rl.PASSED
    assert not list((env.run.log_dir / lint.STAMP_DIR).glob("*.json"))


def test_a_pass_is_not_recorded_when_record_pass_is_off(env) -> None:
    env.run.record_pass = False
    assert rl.check(env.run, settings(suite("a")), rl.Budget(), True).status == rl.PASSED
    assert not (env.run.log_dir / lint.STAMP_DIR).exists()


def test_a_failure_is_returned_as_executed_with_the_output_tail(env) -> None:
    env.run.runner = Runner({"run-a": 3})
    got = rl.check(env.run, settings(suite("a"), suite("b")), rl.Budget(), True)
    assert got.status == rl.FAILED
    rows = rl.as_executed(got.ran, "abc")
    assert [(r.suite, r.code, r.lint, r.passed, r.head) for r in rows] == [("a", 3, True, False, "abc")]
    assert "out run-a" in rows[0].output
    assert not list((env.run.log_dir / lint.STAMP_DIR).glob("*.json"))


def test_a_timeout_that_cannot_be_retried_raises_lint_not_run(env) -> None:
    env.run.runner = Runner({"run-a": "timeout"})
    clock = iter(range(0, 10000, 2000))
    env.run.clock = lambda: float(next(clock))
    with pytest.raises(rl.LintNotRun) as raised:
        rl.check(env.run, settings(suite("a")), rl.Budget(), True)
    assert raised.value.cause == "check_failed"


def test_duplicate_suite_names_are_not_run(env) -> None:
    with pytest.raises(rl.LintNotRun):
        rl.check(env.run, settings(suite("a"), suite("a", "other")), rl.Budget(), True)
    assert env.run.runner.commands == []


def test_lint_record_has_no_output() -> None:
    rows = rl.lint_record(rl.FAILED, "h", "d", [lint.Ran("a", "run-a", 1, 1)], 2)
    assert rows == {
        "status": "failed", "head": "h", "settings": "d", "attempts": 2,
        "suites": [{"suite": "a", "position": 1, "passed": False, "advisory": False, "code": 1}],
    }  # fmt: skip


def test_approved_reads_the_lint_suites_from_the_base_commit() -> None:
    project = {
        "test": {
            "suites": [{"name": "l", "command": "ruff", "kind": "lint"}, {"name": "u", "command": "pytest"}],
            "lint_advisory_suites": ["l"],
        }
    }

    class G:
        def blobs(self, *names: str) -> list[bytes]:
            assert names == ("base:.ndf/project.json",)
            return [json.dumps(project).encode()]

    got = rl.approved_suites(G(), "base")  # type: ignore[arg-type]
    assert [s.name for s in got.suites] == ["l"] and got.bounds.advisory == frozenset({"l"})
    assert round_tests.approved_test(G(), "base")["lint_advisory_suites"] == ["l"]  # type: ignore[arg-type]


# --- run_tracked と合格の記録 ------------------------------------------------------------


def tracked(env, cwd: Path, runner: Runner | None = None) -> lint.Tracked:
    return lint.run_tracked(
        env.run.log_dir, cwd, [suite("a")], lint.Hands([], runner or Runner(), lambda: 0.0, {}), lint.LintBounds(frozenset(), 120.0), 1000.0
    )


def leave(run_dir: Path, cwd: Path, parent_pid: int, parent_start: str) -> Path:
    run_dir.mkdir(parents=True)
    (run_dir / lint.RUN_MARK).touch()
    path = run_dir / lint.RUNNING_FILE
    owner = {"cwd": str(cwd.resolve()), "pid": parent_pid, "start": parent_start}
    path.write_text(
        json.dumps({"pgid": 4242, "group_owner": {"host": "h", "boot": "b", "pid_ns": "n", "clock": "ticks", "start": "1"}, "owner": owner})
    )
    return path


def probe(parent_alive: bool) -> lint.GroupProbe:
    return lint.GroupProbe(
        alive=lambda _p: True,
        machine=lambda: {"host": "h", "boot": "b", "pid_ns": "n", "clock": "ticks"},
        start=lambda _p: None,
        parent=lambda _o: parent_alive,
    )


def test_run_tracked_numbers_the_run_directories_apart_and_writes_the_owner(env) -> None:
    first = tracked(env, env.run.cfg.worktree)
    second = tracked(env, env.run.cfg.worktree)
    assert first.run_dir != second.run_dir and first.blocked is None
    owner = json.loads((first.run_dir / lint.RUN_MARK).read_text())
    assert owner["cwd"] == str(env.run.cfg.worktree.resolve()) and owner["pid"] == os.getpid()


def test_only_a_leftover_of_the_same_workspace_whose_parent_ended_is_stopped(env) -> None:
    logs, wt = env.run.log_dir, env.run.cfg.worktree
    other = env.tmp / "other"
    other.mkdir()
    mine = leave(logs / "001", wt, 1, "x")
    theirs = leave(logs / "002", other, 1, "x")
    stopped: list[int] = []
    assert lint.stop_leftover(logs, cwd=wt, stop=stopped.append, probe=probe(False)) is None
    assert stopped == [4242] and not mine.exists() and theirs.exists()


def test_a_leftover_whose_parent_is_still_running_is_not_stopped_and_blocks(env) -> None:
    logs, wt = env.run.log_dir, env.run.cfg.worktree
    running = leave(logs / "001", wt, 1, "x")
    stopped: list[int] = []
    note = lint.stop_leftover(logs, cwd=wt, stop=stopped.append, probe=probe(True))
    assert note is not None and "動いている" in note and stopped == [] and running.exists()


def test_run_tracked_does_not_start_when_the_same_workspace_is_running(env, monkeypatch) -> None:
    logs, wt = env.run.log_dir, env.run.cfg.worktree
    leave(logs / "001", wt, os.getpid(), lint.leader_start(os.getpid()) or "")
    runner = Runner()
    got = tracked(env, wt, runner)
    assert got.run_dir is None and got.blocked is not None and runner.commands == []


def test_stamps_are_one_file_per_key_and_another_run_does_not_remove_them(env) -> None:
    a = settings(suite("a"))
    rl.check(env.run, a, rl.Budget(), True)
    files = list((env.run.log_dir / lint.STAMP_DIR).glob("*.json"))
    assert len(files) == 1
    other = settings(suite("a", "other"))
    env.run.runner = Runner({"other": 1})
    assert rl.check(env.run, other, rl.Budget(), True).status == rl.FAILED
    assert files[0].exists()
    key, soft = lint.current_key(a.suites, a.bounds, "t1", lint.stamp_secret(env.run.log_dir))
    assert lint.passed_before(env.run.log_dir, key, soft) is not None


def test_a_run_in_flight_by_another_parent_is_not_pruned(env) -> None:
    logs = env.run.log_dir
    logs.mkdir()
    busy = logs / "001"
    busy.mkdir()
    parent = os.getppid()
    (busy / lint.RUN_MARK).write_text(json.dumps({"cwd": "x", "pid": parent, "start": lint.leader_start(parent)}))
    tracked(env, env.run.cfg.worktree)
    lint.prune_runs(logs, [], limit=None)
    assert busy.exists()
