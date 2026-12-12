"""ラウンドの静的解析をテストの共有ループへ足す部分と、選んだテストの 1 回の実行の共有の期限（#5304 の Task 9。受け入れ条件 14）。

コマンドと静的解析の suite は起動しない。テストの実行は `slots.run_command`、静的解析は `round_lint.check`、修正担当は
`fixer.run_fixer` の差し替えで数える。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from .test_crossreview_round_tests import SUITES, _changed, _commit, _head, _project, _Run, launched, work

from ndf.contracts import limits
from ndf.core.route import lint
from ndf.domains.crossreview import criteria_decide, drive_tests, fixer, round_lint, round_tests
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd

__all__ = ["launched", "work"]  # fixture を同じ名前で使う


# --- execute の共有の期限（#5304） ------------------------------------------------------------


TWO_SUITES = [
    {"name": "bar", "scope_command": "pytest -q {paths}", "paths": ["tests/test_bar.py"]},
    {"name": "foo", "scope_command": "pytest -x {paths}", "paths": ["tests/test_foo.py"]},
]


def _two_commands(work: Path) -> tuple[_Run, round_tests.Selection, str]:
    start = _head(work)
    head = _commit(work, {"lib/foo.py": "def f():\n    return 3\n", "lib/bar.py": "def g():\n    return 4\n"}, "実装")
    run = _Run(work, suites=TWO_SUITES)
    return run, round_tests.select(work, run.g, start, head, [], run.suites), head


def _clock(*times: float) -> Any:
    left = list(times)
    return lambda: left.pop(0) if len(left) > 1 else left[0]


def test_execute_gives_the_first_command_the_full_limit_and_the_rest_the_remaining_time(work, launched):
    run, sel, head = _two_commands(work)
    limit = limits.seconds(round_tests.RUN_POLICY)
    round_tests.execute(run, sel, head, "d", [], clock=_clock(100.0, 130.0))
    assert [c["timeout"] for c in launched] == [limit, limit - 30.0]


@pytest.mark.parametrize("codes", [[0, subprocess.TimeoutExpired("c", 1.0)], [0]])
def test_execute_is_not_run_when_the_shared_deadline_runs_out(work, launched, codes):
    run, sel, head = _two_commands(work)
    launched.codes.extend(codes)
    late = 100.0 + limits.seconds(round_tests.RUN_POLICY) + 1
    times = (100.0, 130.0) if len(codes) == 2 else (100.0, late)
    with pytest.raises(round_tests.NotRun) as caught:
        round_tests.execute(run, sel, head, "d", [], clock=_clock(*times))
    assert caught.value.cause == "wait_timeout" and [e.passed for e in caught.value.done] == [True]
    assert len(launched) == len(codes)


def test_execute_hands_an_earlier_failure_over_instead_of_stopping_at_the_shared_deadline(work, launched):
    run, sel, head = _two_commands(work)
    launched.codes.extend([1, subprocess.TimeoutExpired("c", 1.0)])
    got = round_tests.execute(run, sel, head, "d", [], clock=_clock(100.0, 130.0))
    assert [(e.command, e.passed) for e in got] == [("pytest -q tests/test_bar.py", False)]


def test_run_round_tests_keeps_the_commands_left_by_the_shared_deadline_in_the_record(work, launched):
    start = _head(work)
    _commit(work, {"lib/foo.py": "def f():\n    return 3\n", "lib/bar.py": "def g():\n    return 4\n"}, "実装")
    launched.codes.extend([1, subprocess.TimeoutExpired("c", 1.0)])
    handed: list[list[str]] = []

    def fix(failed):
        handed.append([e.command for e in failed])
        return False

    record = round_tests.run_round_tests(_Run(work, suites=TWO_SUITES), start, [], fix)
    assert handed == [["pytest -q tests/test_bar.py"]]
    assert [(r["command"], r["passed"]) for r in record["runs"]] == [
        ("pytest -q tests/test_bar.py", False),
        ("pytest -x tests/test_foo.py", False),
    ]


# --- run_round_tests の静的解析（#5304） ------------------------------------------------------


def _violation(head: str = "h") -> round_tests.Executed:
    return round_tests.Executed("ruff", "ruff check", (), head, 1, False, False, "E1 bad", True)


class _Lint:
    """`LintStep` の差し替え。`results` に置いた違反の並び（か送る例外）を呼ぶ順に返す。尽きれば通る。"""

    def __init__(self, *results: Any) -> None:
        self.results, self.heads = list(results), []

    def __call__(self, head: str) -> list[round_tests.Executed]:
        self.heads.append(head)
        found = self.results.pop(0) if self.results else []
        if isinstance(found, BaseException):
            raise found
        return found


def _fixing(work: Path, handed: list[list[bool]]) -> Any:
    def fix(failed):
        handed.append([e.lint for e in failed])
        _commit(work, {"lib/bar.py": f"def g():\n    return {10 + len(handed)}\n"}, "直す")
        return True

    return fix


def test_a_lint_violation_is_fixed_and_the_tests_run_again(work, launched):
    start, _ = _changed(work)
    handed: list[list[bool]] = []
    step = _Lint([_violation()])
    record = round_tests.run_round_tests(_Run(work), start, [], _fixing(work, handed), linting=round_tests.Linting(step))
    assert handed == [[True]]
    assert len(launched) == 2 and len(step.heads) == 2 and step.heads[1] == _head(work) == record["head"]
    assert record["status"] == "passed" and record["fix_attempts"] == 1


def test_the_tests_and_the_lint_share_the_fix_attempts(work, launched):
    start, _ = _changed(work)
    launched.codes.extend([1, 0, 0])
    handed: list[list[bool]] = []
    step = _Lint([_violation()], [_violation()])
    record = round_tests.run_round_tests(_Run(work), start, [], _fixing(work, handed), linting=round_tests.Linting(step))
    assert handed == [[False], [True]]  # 落ちたテストの間は静的解析を呼ばない
    assert len(step.heads) == 2 and record["fix_attempts"] == 2 and record["status"] == "passed"


def test_a_lint_that_cannot_run_keeps_the_passed_tests_and_the_used_attempts(work, launched):
    start, _ = _changed(work)
    handed: list[list[bool]] = []
    step = _Lint([_violation()], round_lint.LintNotRun("check_failed", "時間切れ"))
    record = round_tests.run_round_tests(_Run(work), start, [], _fixing(work, handed), linting=round_tests.Linting(step))
    assert record["status"] == "passed" and record["head"] == _head(work)
    assert record["lint_not_run"] == {"cause": "check_failed", "detail": "時間切れ", "attempts": 1, "ran": ()}


def test_a_resumed_round_starts_from_the_lint_with_the_recorded_attempts(work, launched):
    start, head = _changed(work)
    tests = {"status": "passed", "head": head, "from": start, "fix_attempts": 1, "runs": []}
    handed: list[list[bool]] = []
    step = _Lint([_violation()], [_violation()])
    resume = round_tests.LintResume(1, tests, head)
    record = round_tests.run_round_tests(_Run(work), start, [], _fixing(work, handed), linting=round_tests.Linting(step, resume))
    assert handed == [[True]] and record["fix_attempts"] == 2
    assert step.heads[0] == head and len(launched) == 1  # 最初の回はテストを実行せず、直しの後に実行する


def test_an_untrusted_pr_passes_through_the_lint_step_without_a_test(work, launched):
    start, head = _changed(work)
    step = _Lint()
    record = round_tests.run_round_tests(_Run(work, local_ok=False), start, [], lambda failed: True, linting=round_tests.Linting(step))
    assert launched == [] and step.heads == [head] and record["untrusted"] is True


# --- drive_tests の静的解析（#5304） ----------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "local_ok", "digest", "expected"),
    [
        ("passed", True, "d", True),
        ("none", True, "d", True),
        ("failed", True, "d", False),
        ("not_run", True, "d", False),
        ("untrusted", False, "d", True),
        ("untrusted", True, "d", False),
        ("passed", True, None, False),
    ],
)
def test_lint_recorded_needs_the_same_head_and_settings_and_a_passing_record(status, local_ok, digest, expected):
    rounds = [{"lint": {"status": status, "head": "h", "settings": digest}}, {}]
    assert drive_tests.lint_recorded(rounds, "h", digest, local_ok) is expected
    assert drive_tests.lint_recorded(rounds, "other", digest, local_ok) is False


LINT_SUITE = {"name": "ruff", "kind": "lint", "command": "ruff check"}


class _Lints:
    """`round_lint.check` の差し替え。`statuses` に置いた区分（か送る例外）を呼ぶ順に返す。尽きれば通る。"""

    def __init__(self, tmp: Path) -> None:
        self.statuses: list[Any] = []
        self.calls = 0
        self.log = tmp / "lint.log"
        self.log.write_text("ruff: E999 violation\n", encoding="utf-8")

    def __call__(self, run, approved, budget, local_ok):
        self.calls += 1
        if not local_ok:
            return round_lint.Checked("untrusted")
        status = self.statuses.pop(0) if self.statuses else "passed"
        if isinstance(status, BaseException):
            raise status
        ran = lint.Ran("ruff", "ruff check", 1, 1 if status == "failed" else 0, status == "passed", log=str(self.log))
        return round_lint.Checked(status, (ran,))


@pytest.fixture
def driven(work, launched, tmp_path, monkeypatch):
    """`drive_tests.after_tests` を通すための `drive._Run` の差し替えと、修正担当の差し替え。"""
    start = _commit(work, {".ndf/project.json": _project([*SUITES, LINT_SUITE])}, "設定")
    _commit(work, {"lib/foo.py": "def f():\n    return 3\n"}, "実装")
    lints = _Lints(tmp_path)
    handed: list[fixer.FixInput] = []

    def run_fixer(run, round_no, open_, items, launch, extra):
        handed.append(extra)
        _commit(work, {"lib/bar.py": f"def g():\n    return {10 + len(handed)}\n"}, "直す")
        return {"commit": _head(work), "fixed": [], "self_review": "読んだ"}

    def send_fix(run, *_args, **_kwargs):
        run.sent = run.g.rev_parse("HEAD")
        return True

    monkeypatch.setattr(round_lint, "check", lints)
    monkeypatch.setattr(lint, "default_branch_env_allow", lambda _cwd: ())
    monkeypatch.setattr(fixer, "run_fixer", run_fixer)
    monkeypatch.setattr(fixer, "send_fix", send_fix)
    monkeypatch.setattr(fixer, "consume", lambda *_args: None)

    run = _Run(work)
    run.cfg = SimpleNamespace(worktree=work, state_dir=tmp_path / "state", base_commit=start, target_commit=start)
    record: dict[str, Any] = {"round": 1, "verdict": fin.CONVERGED, "kind": "normal"}
    run.data = {"rounds": [record]}
    run.ref = SimpleNamespace(origin_pr=1, current_pr=1)
    run.test_digest, run.test_section, run.lint = None, {}, drive_tests.LintState()
    run.journal = SimpleNamespace(pending=lambda _handed: ([], []))
    run.cfg.handed = ()
    run.stop, run.sent, run.pushed = None, _head(work), set()
    run.save = lambda: None
    run.note = lambda *_args: None
    return SimpleNamespace(run=run, record=record, start=start, lints=lints, handed=handed, launched=launched)


def _after(driven) -> Any:
    return drive_tests.after_tests(driven.run, 1, driven.record, driven.start, None)


def test_a_round_without_a_fix_lints_before_converging(driven):
    assert _after(driven) == fin.CONVERGED
    assert driven.lints.calls == 1 and driven.record["lint"]["status"] == "passed"
    assert driven.record["lint"]["head"] == _head(driven.run.cfg.worktree) and driven.record["lint"]["settings"]


def test_a_recorded_head_is_not_linted_again(driven):
    head = _head(driven.run.cfg.worktree)
    digest = drive_tests.lint_settings(driven.run)
    driven.run.data["rounds"].insert(0, {"lint": {"status": "passed", "head": head, "settings": digest}})
    assert _after(driven) == fin.CONVERGED
    assert driven.lints.calls == 0


def test_a_pass_recorded_before_the_added_variables_changed_is_linted_again(driven, monkeypatch):
    digest = drive_tests.lint_settings(driven.run)
    driven.run.data["rounds"].insert(0, {"lint": {"status": "passed", "head": _head(driven.run.cfg.worktree), "settings": digest}})
    monkeypatch.setattr(lint, "default_branch_env_allow", lambda _cwd: ("SOME_TOOL_SETTING",))
    driven.run.lint = drive_tests.LintState()  # 次の起動
    assert _after(driven) == fin.CONVERGED
    assert driven.lints.calls == 1


def test_an_untrusted_pr_does_not_read_the_added_variables(driven, monkeypatch):
    reads: list[Path] = []
    monkeypatch.setattr(lint, "default_branch_env_allow", lambda cwd: reads.append(cwd) or ())
    driven.run.local_ok = False
    _after(driven)
    assert reads == [] and driven.record["lint"]["status"] == "untrusted"


def test_the_head_read_for_the_recorded_pass_is_handed_to_the_lint(driven, monkeypatch):
    head, reads = _head(driven.run.cfg.worktree), []
    monkeypatch.setattr(type(driven.run.g), "rev_parse", lambda _self, name: reads.append(name) or head)
    driven.record["tests"] = {"status": "passed", "head": head, "from": driven.start, "fix_attempts": 0, "runs": []}
    assert drive_tests.ensure_lint(driven.run, 1, driven.record, driven.start, None) == "passed"
    assert reads == ["HEAD"] and driven.lints.calls == 1


def test_a_violation_is_handed_to_the_fixer_and_the_round_goes_on(driven):
    driven.lints.statuses.append("failed")
    assert _after(driven) is None  # 直しが入ったので、次のラウンドの相手役が読む
    [extra] = driven.handed
    assert extra.tests_only and extra.test_failures == ()
    assert extra.lint_failures == (("ruff check", "ruff: E999 violation"),)
    assert driven.record["lint"]["status"] == "passed" and driven.record["lint"]["attempts"] == 1
    assert len(driven.launched) == 2  # 直しの後にテストから実行し直す


def test_a_round_with_a_fix_lints_after_the_tests(driven):
    driven.record["fix"] = {"fixed": []}
    driven.record["verdict"] = drive_tests.CHANGES_REQUIRED
    _after(driven)
    assert driven.lints.calls == 1 and driven.record["lint"]["status"] == "passed"


def test_violations_left_after_the_attempts_end_as_lint_failed(driven):
    driven.lints.statuses.extend(["failed", "failed", "failed"])
    assert _after(driven) == fin.LINT_FAILED
    assert driven.record["verdict"] == fin.LINT_FAILED
    assert len(driven.handed) == 2 and driven.record["lint"]["status"] == "failed"


def test_a_lint_that_cannot_run_ends_the_round_as_errored(driven):
    driven.lints.statuses.append(round_lint.LintNotRun("check_failed", "時間切れ"))
    assert _after(driven) == fin.ERROR
    assert driven.record["lint"]["status"] == "not_run" and driven.record["tests"]["status"] == "passed"
    assert "lint_not_run" not in driven.record["tests"]
    assert driven.run.stop[0] == "check_failed"
    verdict = fin.finish(fin.Review(fin.ERROR, 1, (), stop=driven.run.stop))
    assert "静的解析を実行できずに止まった" in verdict.summary and "ラウンドテスト" not in verdict.summary


def test_a_lint_result_before_the_fix_is_not_recorded_when_the_tests_fail_after_it(driven):
    notes: list[tuple[Any, ...]] = []
    driven.run.note = lambda *args: notes.append(args)
    driven.lints.statuses.append("failed")
    driven.launched.codes.extend([0, 1, 1])
    assert _after(driven) == fin.TEST_FAILED
    assert driven.lints.calls == 1 and driven.record["tests"]["head"] == _head(driven.run.cfg.worktree)
    assert "lint" not in driven.record and [n for n in notes if n[1] == "lint"] == []


def test_a_failing_test_wins_over_the_lint(driven):
    driven.launched.codes.extend([1, 1, 1])
    assert _after(driven) == fin.TEST_FAILED
    assert driven.lints.calls == 0


def test_lint_failed_is_a_stopped_result():
    verdict = fin.finish(fin.Review(fin.LINT_FAILED, 1, ()))
    assert (verdict.status, verdict.kind) == ("stopped", "check_failed")


def test_ending_reads_the_lint_after_the_tests():
    slot = rd.Slot(1, "normal", None, False)
    args = (slot, rd.PreFix.TEST, False, rd.Change.NONE)
    assert rd.lint_ending(rd.ending(*args, "passed", False), "failed") == fin.LINT_FAILED
    assert rd.lint_ending(rd.ending(*args, "failed", False), "failed") == fin.TEST_FAILED
    assert rd.lint_ending(rd.ending(*args, "passed", False), "") == fin.CONVERGED


def test_the_fixer_prompt_tells_the_violations_apart_from_the_tests():
    lines = "\n".join(criteria_decide.fixer_failure_lines((), lint=(("ruff check", "E999 violation"),)))
    assert "静的解析" in lines and "ruff check" in lines and "E999 violation" in lines and "テスト" not in lines.split("\n")[0]
