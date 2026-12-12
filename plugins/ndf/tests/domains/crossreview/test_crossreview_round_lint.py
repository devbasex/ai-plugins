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

from ndf.adapters.run_log import redact_output
from ndf.core.route import lint, lint_group, lint_secret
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
    monkeypatch.setattr(lint, "tree_state", lambda _cwd, **_k: "t1")
    run = SimpleNamespace(
        cfg=SimpleNamespace(worktree=wt), log_dir=tmp_path / "logs", record_pass=True, runner=Runner(), clock=lambda: 0.0, lint_env_allow=()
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


def test_settings_digest_changes_with_the_advisory_set_and_needs_the_private_key() -> None:
    a, key = settings(suite("a")), b"k" * 32
    assert rl.settings_digest(a, key, ()) != rl.settings_digest(settings(suite("a"), advisory=("a",)), key, ())
    assert rl.settings_digest(a, key, ()) == rl.settings_digest(settings(suite("a")), key, ()) != rl.settings_digest(a, b"x" * 32, ())
    assert rl.settings_digest(a, None, ()) is None


def test_settings_digest_changes_with_the_names_added_to_the_environment() -> None:
    a, key = settings(suite("a")), b"k" * 32
    assert rl.settings_digest(a, key, ("A", "B")) == rl.settings_digest(a, key, ("B", "A")) != rl.settings_digest(a, key, ("A",))


def test_check_never_starts_a_suite_when_local_is_not_ok(env) -> None:
    got = rl.check(env.run, settings(suite("a")), rl.Budget(), False)
    assert got.status == rl.UNTRUSTED and env.run.runner.commands == [] and not env.run.log_dir.exists()


def test_check_without_time_left_is_not_run_even_when_no_suite_blocks(env) -> None:
    budget = rl.Budget()
    budget.spend(5000.0)
    with pytest.raises(rl.LintNotRun) as raised:
        rl.check(env.run, settings(suite("adv"), advisory=("adv",)), budget, True)
    assert raised.value.cause == "check_failed" and env.run.runner.commands == [] and not env.run.log_dir.exists()


def test_judge_is_not_run_when_every_advisory_suite_ran_out_of_time() -> None:
    a = settings(suite("adv"), advisory=("adv",))
    assert rl.judge([lint.Ran("adv", "run-adv", 1, advisory=True, skipped=True, skipped_by="budget")], a).status == rl.NOT_RUN
    assert rl.judge([lint.Ran("adv", "run-adv", 1, 1, advisory=True)], a).status == rl.PASSED


def test_the_budget_includes_preparing_the_key_and_writing_the_pass(env, monkeypatch) -> None:
    now = [0.0]

    within: list[float] = []

    def slow_tree(_cwd: Path, **kwargs: float) -> str:
        within.append(kwargs["within"])
        now[0] += 10.0
        return "t1"

    monkeypatch.setattr(lint, "tree_state", slow_tree)
    env.run.clock = lambda: now[0]
    budget = rl.Budget()
    assert rl.check(env.run, settings(suite("a")), budget, True).status == rl.PASSED
    assert budget.used == 20.0 and within == [1000.0, 990.0]  # Git の照会にも残り時間を渡す


def test_a_lock_held_past_the_deadline_is_not_waited_for(env, monkeypatch) -> None:
    """期限までに `log_dir` のロックを取れなければ suite を起動せず、合格の記録のロックなら記録を残さずに合格を返す。"""
    real, waits, held = lint.lock_dir, [], {0}

    def lock(log_dir: Path, within: Any = None) -> Any:
        waits.append(within)
        if len(waits) - 1 in held:
            raise lint.Timeout(str(log_dir))
        return real(log_dir, within)

    monkeypatch.setattr(lint, "lock_dir", lock)
    with pytest.raises(rl.LintNotRun):
        rl.check(env.run, settings(suite("a")), rl.Budget(), True)
    assert env.run.runner.commands == [] and waits == [1000.0]
    waits.clear()
    held.clear()
    held.add(1)
    assert rl.check(env.run, settings(suite("a")), rl.Budget(), True).status == rl.PASSED
    assert waits == [1000.0, 1000.0] and not list((env.run.log_dir / lint.STAMP_DIR).glob("*.json"))


def test_only_the_approved_names_are_added_to_the_suites_environment(env, monkeypatch) -> None:
    monkeypatch.setenv("SOME_TOOL_SETTING", "1")
    monkeypatch.setenv("SOME_TOOL_TOKEN", "parent-secret-value")
    env.run.lint_env_allow = ("SOME_TOOL_SETTING",)
    seen: list[Any] = []

    def runner(command: str, cwd: Path, timeout: float, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append(kwargs["env"])
        return subprocess.CompletedProcess(command, 0, "", "")

    env.run.runner = runner
    rl.check(env.run, settings(suite("a")), rl.Budget(), True)
    assert seen[0]["SOME_TOOL_SETTING"] == "1" and "SOME_TOOL_TOKEN" not in seen[0]


@pytest.mark.parametrize("timed_out", [False, True])
def test_the_values_of_the_added_variables_are_hidden_in_the_log_and_from_the_fixer(env, monkeypatch, timed_out) -> None:
    monkeypatch.setenv("SOME_TOOL_SETTING", "plain value-0123")
    env.run.lint_env_allow = ("SOME_TOOL_SETTING",)

    def runner(command: str, cwd: Path, timeout: float, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        out, err = "E1 bad plain value-0123\n", "X_TOKEN=plain value-0123\n"
        if timed_out:
            raise subprocess.TimeoutExpired(command, timeout, output=out.encode(), stderr=err.encode())
        return subprocess.CompletedProcess(command, 1, out, err)

    env.run.runner = runner
    ran = rl.run_once(env.run, settings(suite("a")), 1000.0).ran
    log = Path(str(ran[0].log)).read_text(encoding="utf-8")
    assert "E1 bad" in log and "plain" not in log and "value-0123" not in log
    assert all("value-0123" not in e.output for e in rl.as_executed(ran, "h"))


def _hidden(text: str, **added: str) -> str:
    return redact_output(text, lint_secret.added_values(added))


def test_an_added_value_does_not_keep_the_other_credentials_from_being_found() -> None:
    token = "ghp_" + "abcd1234" * 4
    assert _hidden(f"x {token} y", SAMPLE="1234abcd") == "x [REDACTED] y"
    assert "plain-0123" not in _hidden("BUILD_PASSWORD=plain-0123", SAMPLE="BUILD_PASSWORD")
    key = "AKIA" + "ABCDEFGH" * 2
    assert "ABCD" not in _hidden(f"id {key}", SAMPLE="EFGHABCD") and "AKIA" not in _hidden(f"id {key}", SAMPLE="EFGHABCD")


@pytest.mark.parametrize(
    "text",
    [
        "pin: 4821",
        "PIN4821x",
        '{"n": "a\\n4821"}',
        "\x1b[38;5;196m4821\x1b[0m",
        "\x1b[1m48\x1b[0m21",
        r"\u001b[38;5;196m4821",
        "番号は4821です",
    ],
)
def test_a_short_added_value_is_hidden_wherever_it_appears(text) -> None:
    assert "4821" not in _hidden(text, SAMPLE="4821") and "48" not in _hidden(text, SAMPLE="4821")


def test_an_added_value_is_hidden_even_when_it_looks_like_a_flag_or_has_only_symbols() -> None:
    assert _hidden("bad: false", SAMPLE="false") == "bad: [REDACTED]"
    assert _hidden("E1 !!@@ bad", SAMPLE="alpha\n!!@@\n\nomega") == "E1 [REDACTED] bad"


@pytest.mark.parametrize("color", ["\x1b[31m", "\x1b[38;5;196m", r"\u001b[31m", r"\x1b[31m"])
def test_an_added_value_with_backslashes_is_hidden_when_a_color_splits_it(color) -> None:
    value = r"C:\new\tool"
    for at in range(1, len(value)):
        assert _hidden(f"E1 {value[:at]}{color}{value[at:]} bad", SAMPLE=value) == "E1 [REDACTED] bad"
    escaped = json.dumps("C:\\new\x1b[31m\\tool")
    assert json.loads(_hidden(escaped, SAMPLE=value)) == "[REDACTED]"


def test_a_long_run_of_backslashes_is_scanned_once_and_the_rest_stays() -> None:
    run = "\\" * 100_000
    assert _hidden(f"{run} x \\server", SAMPLE="\\server") == f"{run} x [REDACTED]"
    assert _hidden(f"a{run}b", SAMPLE="\\\\\\") == "a[REDACTED]b"


@pytest.mark.parametrize("late", [False, True])
def test_the_output_is_not_kept_when_the_deadline_passes_before_it_is_hidden(env, late) -> None:
    now = [0.0]

    def runner(command: str, cwd: Path, timeout: float, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        now[0] = 1000.0 if late else 999.0
        return subprocess.CompletedProcess(command, 1, "E1 bad\n", "")

    env.run.runner, env.run.clock = runner, lambda: now[0]
    [ran] = rl.run_once(env.run, settings(suite("a")), 1000.0).ran
    log = Path(str(ran.log)).read_text(encoding="utf-8")
    assert ran.exit_code == 1 and ("E1 bad" in log) is not late and ("出力を保存しない" in log) is late


@pytest.mark.parametrize("value", ['ab"cd\\ef-0123', "line-one-01\nline-two-02", "合言葉😀/<x>-0123", 'p"1\\', "\\\\\\x"])
@pytest.mark.parametrize("ascii_only", [True, False])
def test_an_added_value_is_hidden_in_json_diagnostics(value, ascii_only) -> None:
    once = json.dumps({"message": value, "line": 12}, ensure_ascii=ascii_only)
    assert json.loads(_hidden(once, SAMPLE=value)) == {"message": "[REDACTED]", "line": 12}
    twice = json.dumps({"inner": once}, ensure_ascii=ascii_only)
    assert json.loads(json.loads(_hidden(twice, SAMPLE=value))["inner"]) == {"message": "[REDACTED]", "line": 12}


def test_one_line_of_an_added_value_is_hidden() -> None:
    assert _hidden("E1 line-two-02 bad", SAMPLE="line-one-01\nline-two-02\n") == "E1 [REDACTED] bad"


def test_check_without_suites_is_none(env) -> None:
    assert rl.check(env.run, settings(), rl.Budget(), True).status == rl.NONE


def test_check_runs_the_suites_and_a_pass_writes_the_result_and_the_stamp(env) -> None:
    a = settings(suite("a"), suite("b"))
    got = rl.check(env.run, a, rl.Budget(), True)
    assert got.status == rl.PASSED and env.run.runner.commands == ["run-a", "run-b"]
    secret = lint.stamp_secret(env.run.log_dir)
    key, soft = lint.current_key(a.suites, a.bounds, "t1", secret, lint.env_policy(()))
    reused = lint.passed_before(env.run.log_dir, key, soft)
    assert reused is not None
    other, _ = lint.current_key(a.suites, a.bounds, "t1", secret, lint.env_policy(("EXTRA",)))
    assert lint.passed_before(env.run.log_dir, other, soft) is None  # 渡してよい変数が違えば共有しない
    saved = json.loads((reused.run_dir / lint.RESULT_COPY).read_text())
    assert [i["position"] for i in saved["items"]] == [1, 2] and all(i["passed"] for i in saved["items"])


def test_a_pass_is_not_recorded_when_the_tree_changed_during_the_run(env, monkeypatch) -> None:
    trees = iter(["t1", "t2"])
    monkeypatch.setattr(lint, "tree_state", lambda _cwd, **_k: next(trees))
    assert rl.check(env.run, settings(suite("a")), rl.Budget(), True).status == rl.PASSED
    assert not list((env.run.log_dir / lint.STAMP_DIR).glob("*.json"))


def test_a_pass_is_neither_recorded_nor_prepared_when_record_pass_is_off(env, monkeypatch) -> None:
    env.run.record_pass = False
    trees: list[Path] = []
    monkeypatch.setattr(lint, "tree_state", lambda cwd, **_k: trees.append(cwd))
    assert rl.check(env.run, settings(suite("a")), rl.Budget(), True).status == rl.PASSED
    assert not (env.run.log_dir / lint.STAMP_DIR).exists()
    assert trees == [] and not (env.run.log_dir / lint_secret.HMAC_KEY_FILE).exists()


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
    clock = iter(range(0, 100000, 2000))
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
        "suites": [{"name": "a", "position": 1, "passed": False, "advisory": False, "exit": 1}],
    }  # fmt: skip


def test_approved_takes_the_lint_suites_from_the_settings_the_related_tests_already_read() -> None:
    project = {
        "test": {
            "suites": [{"name": "l", "command": "ruff", "kind": "lint"}, {"name": "u", "command": "pytest"}],
            "lint_advisory_suites": ["l"],
        }
    }
    reads: list[tuple[str, ...]] = []

    class G:
        def blobs(self, *names: str) -> list[bytes]:
            reads.append(names)
            return [json.dumps(project).encode(), b"{}"]

    got = rl.approved_suites(round_tests.approved_tests(G(), "base").test)  # type: ignore[arg-type]
    assert [s.name for s in got.suites] == ["l"] and got.bounds.advisory == frozenset({"l"})
    assert reads == [("base:.ndf/project.json", "HEAD:.ndf/project.json")]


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


def test_a_leftover_group_is_stopped_after_registering_and_outside_the_lock(env, monkeypatch) -> None:
    """終了の猶予を待つ間に、別の作業場所は起動でき、同じ作業場所の 2 つ目の回は始まらない。"""
    logs, wt, other = env.run.log_dir, env.run.cfg.worktree, env.tmp / "other"
    other.mkdir()
    found = [lint_group.Leftover(logs / "x", 4242, None)]
    inner: list[lint.Tracked] = []

    def stop(groups: Any, **_k: Any) -> None:
        if groups:
            inner.extend([tracked(env, other), tracked(env, wt)])

    real = lint.find_leftover
    calls = iter([True])
    monkeypatch.setattr(lint, "find_leftover", lambda d, **k: (None, found) if next(calls, False) else real(d, **k))
    monkeypatch.setattr(lint, "stop_groups", stop)
    assert tracked(env, wt).run_dir is not None
    assert inner[0].run_dir is not None and inner[1].run_dir is None


def test_the_run_is_registered_for_the_same_workspace_until_every_suite_ends(env) -> None:
    """suite を起動していない間（スロットの待ち・suite の間）でも、同じ作業場所の 2 つ目の回は始まらない。"""
    inner: list[lint.Tracked] = []

    class Nested(Runner):
        def __call__(self, command: str, cwd: Path, timeout: float, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            inner.append(tracked(env, env.run.cfg.worktree))
            return super().__call__(command, cwd, timeout, **kwargs)

    first = tracked(env, env.run.cfg.worktree, Nested())
    assert first.run_dir is not None and inner[0].run_dir is None and inner[0].blocked is not None
    assert tracked(env, env.run.cfg.worktree).run_dir is not None  # 終われば登録は残らない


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
    key, soft = lint.current_key(a.suites, a.bounds, "t1", lint.stamp_secret(env.run.log_dir), lint.env_policy(()))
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
