"""ラウンドの関連するテストを選んで実行する部品（#4850 の Task 4。受け入れ条件 14・15）。

テストのコマンドは起動しない。実行は `slots.run_command` の差し替えで数え、選び方は一時の git リポジトリで確かめる。
"""

from __future__ import annotations

import contextlib
import json
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest
from git_sandbox import sh

from ndf.adapters import git
from ndf.contracts import limits
from ndf.domains.crossreview import drive_tests, round_tests
from ndf.domains.crossreview.settings import DriveStopped
from ndf.testing import slots

SUITES = [
    {"name": "unit", "command": "pytest tests", "scope_command": "pytest -q {paths}", "paths": ["tests"]},
]


def _write(work: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text(text, encoding="utf-8")


def _commit(work: Path, files: dict[str, str], message: str) -> str:
    _write(work, files)
    sh(work, "add", "-A")
    sh(work, "commit", "-q", "-m", message)
    return sh(work, "rev-parse", "HEAD").strip()


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    work = tmp_path / "work"
    work.mkdir()
    sh(work, "init", "-q", "--initial-branch=main")
    _commit(
        work,
        {
            "lib/foo.py": "def f():\n    return 1\n",
            "lib/bar.py": "def g():\n    return 2\n",
            "tests/test_foo.py": "from lib import foo\n",
            "tests/test_bar.py": "from lib import bar\n",
            "web/button.test.ts": "import { b } from './button'\n",
            "web/button.ts": "export const b = 1\n",
            "README.md": "# r\n",
        },
        "初め",
    )
    return work


def _head(work: Path) -> str:
    return sh(work, "rev-parse", "HEAD").strip()


@dataclass
class _Run:
    """`round_tests.TestRun` の差し替え。"""

    worktree: Path
    suites: Any = field(default_factory=lambda: list(SUITES))
    env_allow: tuple[str, ...] = ()
    local_ok: bool = True
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.cfg = SimpleNamespace(worktree=self.worktree)
        self.g = git.Git(self.worktree)


class _Launched(list):
    """`slots.run_command` の起動の記録。`codes` に置いた終了コード（か送る例外）をコマンドの順に返す。既定は成功。"""

    def __init__(self) -> None:
        super().__init__()
        self.codes: list[Any] = []


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> _Launched:
    calls = _Launched()

    def fake(
        command: str, cwd: Path, timeout: float, *, suites: Any = None, env: Any = None, launch: Any = None
    ) -> subprocess.CompletedProcess[str]:
        calls.append({"command": command, "cwd": cwd, "timeout": timeout, "suites": suites, "env": env, "launch": launch})
        if launch is not None and launch.on_start is not None:
            launch.on_start(None)
        code = calls.codes.pop(0) if calls.codes else 0
        if isinstance(code, BaseException):
            raise code
        return subprocess.CompletedProcess(command, code, "out\n" * 100, "err\n")

    monkeypatch.setattr(round_tests.slots, "run_command", fake)
    monkeypatch.setattr(round_tests, "launchable", lambda *_args, **_named: None)
    return calls


# --- may_run_locally -----------------------------------------------------------------


@pytest.mark.parametrize("permission", ["admin", "write"])
def test_may_run_locally_for_a_writer_of_the_same_repository(permission):
    assert round_tests.may_run_locally(False, permission) is True


@pytest.mark.parametrize(("cross_repo", "permission"), [(True, "admin"), (False, "read"), (False, "triage"), (False, None)])
def test_may_not_run_locally_for_a_fork_or_without_write_permission(cross_repo, permission):
    assert round_tests.may_run_locally(cross_repo, permission) is False


# --- approved_tests・stopped_settings・settings_hash ---------------------------------------


def _project(suites: Any, env_allow: Any = None) -> str:
    test: dict[str, Any] = {"suites": suites, "ci": {"only": True}}
    if env_allow is not None:
        test["env_allow"] = env_allow
    return json.dumps({"test": test})


class _BlobsGit:
    """`g.blobs` だけを持つ差し替え。マージ先（`<base>:<file>`）と PR の HEAD（`HEAD:<file>`）の設定のバイト列を返し、呼び出しを
    数える（ラウンドテストの設定の読み込みが Git を 1 回だけ起動することを、Git を起動せずに縛る。#5108 の決定 1 の (3)）。"""

    def __init__(self, base: str = "", head: str = "") -> None:
        self.texts = {"base": base, "HEAD": head}
        self.blob_calls = 0

    def blobs(self, *names: str) -> list[Any]:
        self.blob_calls += 1
        return [self.texts.get(n.split(":", 1)[0], "").encode() or None for n in names]


def test_approved_tests_reads_the_base_commit_once_and_tells_a_changed_head():
    changed = [{**SUITES[0], "scope_command": "rm -rf / {paths}"}]
    g = _BlobsGit(_project(SUITES, ["JAVA_HOME"]), _project(changed, ["GH_TOKEN"]))
    assert round_tests.approved_tests(g, "base")[:3] == (SUITES, ("JAVA_HOME",), True)  # type: ignore[arg-type]
    assert g.blob_calls == 1
    assert round_tests.approved_tests(g, "base").test["suites"] == SUITES  # type: ignore[arg-type]


def test_approved_tests_cannot_compare_a_broken_head_setting():
    g = _BlobsGit(_project(SUITES), "{")
    assert round_tests.approved_tests(g, "base")[:3] == (SUITES, (), None)  # type: ignore[arg-type]


def test_approved_tests_without_a_change_in_the_pr(work):
    base = _commit(work, {".ndf/project.json": _project(SUITES)}, "設定")
    _commit(work, {"lib/foo.py": "def f():\n    return 3\n"}, "実装")
    assert round_tests.approved_tests(git.Git(work), base)[:3] == (SUITES, (), False)


def test_approved_tests_without_a_project_file_has_no_settings(work):
    assert round_tests.approved_tests(git.Git(work), _head(work))[:3] == (None, (), False)


def test_approved_tests_keeps_only_the_string_names_of_the_env_allow(work):
    base = _commit(work, {".ndf/project.json": _project(SUITES, ["JAVA_HOME", "ANDROID_*", 3, ""])}, "設定")
    assert round_tests.approved_tests(git.Git(work), base).env_allow == ("JAVA_HOME", "ANDROID_*")


def test_approved_tests_stops_on_a_broken_base_setting(work):
    base = _commit(work, {".ndf/project.json": "{"}, "壊れた設定")
    with pytest.raises(DriveStopped) as caught:
        round_tests.approved_tests(git.Git(work), base)
    assert caught.value.kind == "precondition"


def _settings_run(g: Any, base: str, digest: Any = None, start: str = "start") -> SimpleNamespace:
    """`drive_tests.test_settings` と `stopped_settings` が読み書きする `drive._Run` の欄だけを持つ差し替え。`base` はマージ先の
    先頭（`target_commit`）、`start` は差分の起点（`base_commit`）。"""
    cfg = SimpleNamespace(base_commit=start, target_commit=base)
    return SimpleNamespace(g=g, cfg=cfg, test_digest=digest, suites=None, env_allow=(), warnings=[])


def test_test_settings_reads_the_merge_target_tip_not_the_diff_start():
    # `--base` に PR のブランチの途中の SHA を渡すと差分の起点はそのコミットになる。設定はマージ先の先頭から読み、PR が
    # 広げた env_allow を採らない
    g = _BlobsGit(head=_project(SUITES))
    g.texts.update(tip=_project(SUITES, ["JAVA_HOME"]), start=_project(SUITES, ["GH_TOKEN"]))
    run = _settings_run(g, "tip", start="start")
    assert drive_tests.test_settings(run) == round_tests.settings_hash(SUITES, ("JAVA_HOME",))
    assert run.env_allow == ("JAVA_HOME",)
    assert g.blob_calls == 1


def test_test_settings_reads_git_once_and_keeps_the_digest():
    text = _project(SUITES, ["JAVA_HOME"])
    g = _BlobsGit(text, text)
    run = _settings_run(g, "base")
    digest = drive_tests.test_settings(run)
    assert digest == round_tests.settings_hash(SUITES, ("JAVA_HOME",))
    assert (run.suites, run.env_allow, run.warnings) == (SUITES, ("JAVA_HOME",), [])
    assert drive_tests.test_settings(run) == digest
    assert g.blob_calls == 1


def test_stopped_settings_returns_the_read_digest_without_git():
    g = _BlobsGit()
    run = _settings_run(g, "base", digest="read-before")
    assert drive_tests.stopped_settings(run) == "read-before"
    assert g.blob_calls == 0


def test_stopped_settings_reads_git_once_when_not_read_yet():
    g = _BlobsGit(_project(SUITES), _project(SUITES))
    run = _settings_run(g, "base")
    assert drive_tests.stopped_settings(run) == round_tests.settings_hash(SUITES)
    assert g.blob_calls == 1
    assert run.warnings == []


def test_a_changed_suites_is_told_once_when_the_settings_are_read():
    # 読んだ設定の事実として 1 回だけ伝える。テストを実行したとは言わない（テストの前に止まっても正しい文。Value 13）
    g = _BlobsGit(_project(SUITES), _project([]))
    run = _settings_run(g, "base")
    assert drive_tests.stopped_settings(run) == round_tests.settings_hash(SUITES)
    drive_tests.test_settings(run)
    assert run.warnings == [drive_tests.SUITES_DIFFER.format(base="base")]
    assert g.blob_calls == 1


def test_a_broken_head_setting_is_told_as_not_compared():
    run = _settings_run(_BlobsGit(_project(SUITES), "{"), "base")
    assert drive_tests.test_settings(run) == round_tests.settings_hash(SUITES)
    assert run.warnings == [drive_tests.SUITES_UNCOMPARED.format(base="base")]


def test_stopped_settings_warns_and_returns_none_when_the_settings_are_unreadable(work):
    base = _commit(work, {".ndf/project.json": "{"}, "壊れた設定")
    run = _settings_run(git.Git(work), base)
    assert drive_tests.stopped_settings(run) is None
    assert len(run.warnings) == 1
    assert run.test_digest is None


def test_settings_hash_follows_the_suites_and_the_env_allow():
    first = round_tests.settings_hash(SUITES)
    assert first == round_tests.settings_hash([dict(s) for s in SUITES])
    assert first != round_tests.settings_hash([{**SUITES[0], "scope_command": "pytest {paths}"}])
    assert first != round_tests.settings_hash(SUITES, ("JAVA_HOME",))
    assert round_tests.settings_hash(None) == round_tests.settings_hash([])


# --- select ------------------------------------------------------------------------------


def test_select_returns_the_same_commands_for_the_same_change(work):
    start = _head(work)
    head = _commit(work, {"lib/foo.py": "def f():\n    return 3\n", "lib/bar.py": "def g():\n    return 4\n"}, "実装")
    g = git.Git(work)
    first = round_tests.select(work, g, start, head, [], SUITES)
    again = round_tests.select(work, g, start, head, [], SUITES)
    assert first == again
    assert first.files == ("tests/test_bar.py", "tests/test_foo.py")
    assert [(r.suite, r.command) for r in first.runs] == [("unit", "pytest -q tests/test_bar.py tests/test_foo.py")]
    assert first.unrunnable == ()


def test_select_keeps_the_carried_tests_with_an_empty_change(work):
    head = _head(work)
    sel = round_tests.select(work, git.Git(work), head, head, ["tests/test_foo.py"], SUITES)
    assert sel.files == ("tests/test_foo.py",)
    assert sel.carried == ("tests/test_foo.py",)
    assert [r.files for r in sel.runs] == [("tests/test_foo.py",)]


@pytest.mark.parametrize(
    "support",
    [  # pytest が集めない名前（`_durable_run.py`）は前の記録を通すテストで確かめる
        ["tests/conftest.py"],
        ["tests/conftest.py", "other/tests/conftest.py"],  # 同じ名前のファイルが別の場所にもある
    ],
)
def test_select_drops_a_carried_support_file(work, support):
    head = _commit(work, {path: "import sys\n" for path in support}, "補助のファイル")
    sel = round_tests.select(work, git.Git(work), head, head, ["tests/test_foo.py", *support], SUITES)
    assert sel.files == ("tests/test_foo.py",)
    assert sel.carried == ("tests/test_foo.py",)
    assert [r.command for r in sel.runs] == ["pytest -q tests/test_foo.py"]


def test_select_drops_a_carried_test_that_is_no_longer_tracked(work):
    start = _head(work)
    sh(work, "rm", "-q", "tests/test_bar.py")
    sh(work, "commit", "-q", "-m", "消す")
    head = _head(work)
    sel = round_tests.select(work, git.Git(work), start, head, ["tests/test_bar.py"], SUITES)
    assert "tests/test_bar.py" not in sel.files


def test_select_puts_tests_outside_every_scope_command_into_unrunnable(work):
    start = _head(work)
    head = _commit(work, {"web/button.ts": "export const b = 2\n", "README.md": "# s\n"}, "画面と文書")
    sel = round_tests.select(work, git.Git(work), start, head, [], SUITES)
    assert sel.runs == ()
    assert sel.unrunnable == ("web/button.test.ts",)
    assert sel.unmapped == 1  # README.md


def test_select_runs_only_the_scope_command_even_when_tests_run_on_ci(work):
    """`test.ci.only` が真でも、選んだファイルだけの `scope_command` を組み、suite の全体の `command` は組まない（条件 14）。"""
    start = _head(work)
    head = _commit(work, {"lib/foo.py": "def f():\n    return 3\n"}, "実装")
    sel = round_tests.select(work, git.Git(work), start, head, [], SUITES)
    assert [r.command for r in sel.runs] == ["pytest -q tests/test_foo.py"]
    assert all(r.command != SUITES[0]["command"] for r in sel.runs)


def test_select_stops_with_a_precondition_on_a_git_error(work):
    with pytest.raises(DriveStopped) as caught:
        round_tests.select(work, git.Git(work), "0" * 40, _head(work), [], SUITES)
    assert caught.value.kind == "precondition"


# --- launchable ----------------------------------------------------------------------------


def _executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_launchable_finds_a_name_on_the_path(tmp_path):
    _executable(tmp_path / "bin" / "pytest")
    assert round_tests.launchable("pytest -q tests/test_foo.py", str(tmp_path / "bin")) is None


@pytest.mark.parametrize(
    "command",
    [
        "$PYTHON -m pytest x",
        '"$VENV/bin/pytest" x',
        "~/bin/jest x",
        "PATH=$PWD/bin tool x",
        "cd sub && pytest x",
        "exec pytest x",
        "if true; then pytest; fi",
        "'unterminated",
        "",
    ],
)
def test_launchable_does_not_check_what_the_shell_expands(command, tmp_path):
    assert round_tests.launchable(command, str(tmp_path / "empty")) is None


def test_launchable_tells_a_missing_name(tmp_path):
    reason = round_tests.launchable("no-such-tool x", str(tmp_path / "empty"))
    assert reason is not None and "no-such-tool" in reason


def test_launchable_tells_a_path_without_the_execute_permission(tmp_path):
    plain = tmp_path / "run-tests"
    plain.write_text("#!/bin/sh\n", encoding="utf-8")
    reason = round_tests.launchable("./run-tests x", "", cwd=tmp_path)
    assert reason is not None and "./run-tests" in reason
    _executable(plain)
    assert round_tests.launchable("./run-tests x", "", cwd=tmp_path) is None


# --- execute -------------------------------------------------------------------------------


def _selection(work: Path, start: str, head: str) -> round_tests.Selection:
    return round_tests.select(work, git.Git(work), start, head, [], SUITES)


def _changed(work: Path) -> tuple[str, str]:
    start = _head(work)
    return start, _commit(work, {"lib/foo.py": "def f():\n    return 3\n"}, "実装")


def test_execute_runs_each_command_with_the_narrowed_environment(work, launched, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setenv("JAVA_HOME", "/opt/java")
    start, head = _changed(work)
    run = _Run(work, env_allow=("JAVA_HOME",))
    launched.codes.append(1)
    done = round_tests.execute(run, _selection(work, start, head), head, "d", [])
    assert [(e.command, e.code, e.passed, e.reused) for e in done] == [("pytest -q tests/test_foo.py", 1, False, False)]
    assert launched[0]["cwd"] == work and launched[0]["suites"] == SUITES
    assert launched[0]["env"]["JAVA_HOME"] == "/opt/java"
    assert "GH_TOKEN" not in launched[0]["env"]
    assert len(done[0].output.splitlines()) == round_tests.OUTPUT_TAIL


def test_execute_reuses_a_success_on_the_same_head_settings_and_command(work, launched):
    start, head = _changed(work)
    sel = _selection(work, start, head)
    previous = [{"settings": "d", "runs": [{"command": sel.runs[0].command, "head": head, "passed": True}]}]
    done = round_tests.execute(_Run(work), sel, head, "d", previous)
    assert launched == []
    assert [(e.passed, e.reused) for e in done] == [(True, True)]


@pytest.mark.parametrize(
    "previous",
    [
        [{"settings": "other", "runs": [{"command": "pytest -q tests/test_foo.py", "head": "H", "passed": True}]}],
        [{"settings": "d", "runs": [{"command": "pytest -q tests/test_foo.py", "head": "other", "passed": True}]}],
        [{"settings": "d", "runs": [{"command": "pytest -q tests/test_foo.py", "head": "H", "passed": False}]}],
    ],
)
def test_execute_runs_again_unless_head_settings_command_and_success_all_match(work, launched, previous):
    start, head = _changed(work)
    for record in previous:
        for row in record["runs"]:
            row["head"] = head if row["head"] == "H" else row["head"]
    round_tests.execute(_Run(work), _selection(work, start, head), head, "d", previous)
    assert len(launched) == 1


@pytest.mark.parametrize(("reason", "cause"), [(slots.GAVE_UP, "wait_timeout"), (slots.MEMORY_STOPPED, "infra_wait")])
def test_execute_turns_a_slot_stop_into_not_run(work, launched, reason, cause):
    start, head = _changed(work)
    launched.codes.append(slots.Stopped(reason, 10.0, 100))
    with pytest.raises(round_tests.NotRun) as caught:
        round_tests.execute(_Run(work), _selection(work, start, head), head, "d", [])
    assert caught.value.cause == cause
    assert caught.value.command == "pytest -q tests/test_foo.py"


@pytest.mark.parametrize("code", [126, 127, OSError("no shell")])
def test_execute_treats_an_unlaunched_command_as_deps_missing(work, launched, code):
    start, head = _changed(work)
    launched.codes.append(code)
    with pytest.raises(round_tests.NotRun) as caught:
        round_tests.execute(_Run(work), _selection(work, start, head), head, "d", [])
    assert caught.value.cause == "deps_missing"


def test_execute_does_not_start_a_command_the_check_rejects(work, launched, monkeypatch):
    monkeypatch.setattr(round_tests, "launchable", lambda command, path_env, cwd=None: "pytest が PATH に無い")
    start, head = _changed(work)
    with pytest.raises(round_tests.NotRun) as caught:
        round_tests.execute(_Run(work), _selection(work, start, head), head, "d", [])
    assert caught.value.cause == "deps_missing" and "PATH" in caught.value.detail
    assert launched == []


def test_execute_counts_a_timeout_as_a_failure(work, launched):
    start, head = _changed(work)
    launched.codes.append(subprocess.TimeoutExpired("pytest", 900))
    done = round_tests.execute(_Run(work), _selection(work, start, head), head, "d", [])
    assert [(e.code, e.passed) for e in done] == [(None, False)]


# --- tests_status ------------------------------------------------------------------------------


def _sel(runs: int = 0, unrunnable: tuple[str, ...] = ()) -> round_tests.Selection:
    made = tuple(round_tests.scoped.ScopedRun("unit", f"c{i}", (f"t{i}",)) for i in range(runs))
    return round_tests.Selection(made, tuple(f"t{i}" for i in range(runs)) + unrunnable, unrunnable, 0, ())


def _ex(passed: bool, reused: bool = False) -> round_tests.Executed:
    return round_tests.Executed("unit", "c", ("t",), "h", 0 if passed else 1, passed, reused)


@pytest.mark.parametrize(
    ("executed", "sel", "status"),
    [
        ([_ex(True), _ex(False)], _sel(2), "failed"),
        ([_ex(True), _ex(True, reused=True)], _sel(2), "passed"),
        ([_ex(True)], _sel(1, ("web/a.test.ts",)), "passed"),
        ([], _sel(0, ("web/a.test.ts",)), "unrunnable"),
        ([], _sel(0), "none"),
    ],
)
def test_tests_status_follows_the_table_from_the_top(executed, sel, status):
    assert round_tests.tests_status(executed, sel) == status


# --- carried_of ------------------------------------------------------------------------------


def _record(**over: Any) -> dict[str, Any]:
    return {
        "settings": "d",
        "status": "failed",
        "runs": [
            {"command": "a", "files": ["tests/test_a.py"], "passed": True},
            {"command": "b", "files": ["tests/test_b.py"], "passed": False},
        ],
        "unrunnable": ["web/x.test.ts"],
        "carried": ["tests/test_c.py"],
        **over,
    }


def test_carried_of_keeps_the_failed_files():
    assert round_tests.carried_of(_record(), "d") == ["tests/test_b.py"]


def test_carried_of_keeps_every_selected_file_of_a_not_run_round():
    record = _record(status="not_run")
    assert round_tests.carried_of(record, "d") == ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"]


def test_carried_of_takes_the_unrunnable_files_too_when_the_settings_changed():
    assert round_tests.carried_of(_record(), "new") == ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py", "web/x.test.ts"]


def test_carried_of_without_a_previous_record_is_empty():
    assert round_tests.carried_of(None, "d") == []


# --- run_round_tests --------------------------------------------------------------------------


def test_run_round_tests_fixes_a_failure_and_tests_again(work, launched):
    start, _ = _changed(work)
    launched.codes.extend([1, 0])
    handed: list[list[str]] = []

    def fix(failed):
        handed.append([e.command for e in failed])
        _commit(work, {"lib/bar.py": "def g():\n    return 5\n"}, "テストを直す")
        return True

    run = _Run(work)
    record = round_tests.run_round_tests(run, start, [], fix)
    assert handed == [["pytest -q tests/test_foo.py"]]
    # テストの修正で変えた実装のファイルのテストが加わり、前に落ちたテストのファイルも残る
    assert launched[-1]["command"] == "pytest -q tests/test_bar.py tests/test_foo.py"
    assert record["status"] == "passed"
    assert record["head"] == _head(work)
    assert record["from"] == start
    assert record["fix_attempts"] == 1
    assert record["settings"] == round_tests.settings_hash(SUITES)
    assert record["runs"] == [
        {
            "suite": "unit",
            "command": "pytest -q tests/test_bar.py tests/test_foo.py",
            "files": ["tests/test_bar.py", "tests/test_foo.py"],
            "head": _head(work),
            "code": 0,
            "passed": True,
            "reused": False,
        }
    ]
    assert "cause" not in record


def test_run_round_tests_ends_failed_after_the_attempts(work, launched):
    start, _ = _changed(work)
    launched.codes.extend([1, 1, 1])
    calls: list[int] = []

    def fix(failed):
        calls.append(1)
        return True

    record = round_tests.run_round_tests(_Run(work), start, [], fix)
    assert len(calls) == 2
    assert len(launched) == 3
    assert record["status"] == "failed"
    assert record["fix_attempts"] == 2


def test_run_round_tests_counts_a_fix_without_a_result_as_an_attempt(work, launched):
    start, _ = _changed(work)
    launched.codes.append(1)
    record = round_tests.run_round_tests(_Run(work), start, [], lambda failed: False)
    assert record["status"] == "failed"
    assert record["fix_attempts"] == 1
    assert len(launched) == 1


def test_run_round_tests_records_not_run_and_sends_it_again(work, launched):
    start, head = _changed(work)
    launched.codes.append(slots.Stopped(slots.GAVE_UP, 10.0, None))
    with pytest.raises(round_tests.NotRun) as caught:
        round_tests.run_round_tests(_Run(work), start, [], lambda failed: True)
    record = caught.value.record
    assert record["status"] == "not_run" and record["cause"] == "wait_timeout"
    assert record["head"] == head
    assert [r["files"] for r in record["runs"]] == [["tests/test_foo.py"]]
    assert record["runs"][0]["code"] is None and record["runs"][0]["passed"] is False


def test_run_round_tests_keeps_the_commands_done_before_a_stop_and_reuses_them(work, launched):
    """止まる前に通ったコマンドは結果で記録し、同じ HEAD で打ち直すと実行せずに再利用する。"""
    start = _head(work)
    head = _commit(work, {"lib/foo.py": "def f():\n    return 3\n", "lib/bar.py": "def g():\n    return 4\n"}, "実装")
    suites = [
        {"name": "bar", "scope_command": "pytest -q {paths}", "paths": ["tests/test_bar.py"]},
        {"name": "foo", "scope_command": "pytest -x {paths}", "paths": ["tests/test_foo.py"]},
    ]
    run = _Run(work, suites=suites)
    launched.codes.extend([0, slots.Stopped(slots.GAVE_UP, 10.0, None)])
    with pytest.raises(round_tests.NotRun) as caught:
        round_tests.run_round_tests(run, start, [], lambda failed: True)
    record = caught.value.record
    assert [(r["command"], r["code"], r["passed"], r["head"]) for r in record["runs"]] == [
        ("pytest -q tests/test_bar.py", 0, True, head),
        ("pytest -x tests/test_foo.py", None, False, head),
    ]
    again = round_tests.run_round_tests(run, start, round_tests.carried_of(record, record["settings"]), lambda failed: True, [record])
    assert [c["command"] for c in launched] == ["pytest -q tests/test_bar.py", "pytest -x tests/test_foo.py", "pytest -x tests/test_foo.py"]
    assert again["status"] == "passed"
    assert [(r["command"], r["reused"]) for r in again["runs"]] == [
        ("pytest -q tests/test_bar.py", True),
        ("pytest -x tests/test_foo.py", False),
    ]


def _carried_from_a_failed_round(files: list[str]) -> list[str]:
    """`files` で落ちた前のラウンドの記録から、次のラウンドへ引き継ぐファイル。"""
    digest = round_tests.settings_hash(SUITES)
    record = {"settings": digest, "status": "failed", "runs": [{"command": "c", "files": files, "passed": False}]}
    return round_tests.carried_of(record, digest)


def test_run_round_tests_removes_a_support_file_left_in_the_previous_record(work, launched):
    head = _commit(work, {"tests/core/_durable_run.py": "import sys\n"}, "補助のファイル")
    carried = _carried_from_a_failed_round(["tests/core/_durable_run.py", "tests/test_foo.py"])
    record = round_tests.run_round_tests(_Run(work), head, carried, lambda failed: True)
    assert [c["command"] for c in launched] == ["pytest -q tests/test_foo.py"]
    assert record["carried"] == ["tests/test_foo.py"]  # 前に落ちたテストは引き継いで実行する
    assert record["status"] == "passed"


def test_run_round_tests_does_not_warn_about_a_carried_support_file_with_a_runner(work, launched):
    """suite が `runner` を持つと補助のファイルはどの suite にも入らない。外したファイルは警告にも載せない。"""
    support = ["tests/core/_durable_run.py", "tests/conftest.py"]
    head = _commit(work, {path: "import sys\n" for path in support}, "補助のファイル")
    run = _Run(work, suites=[{**SUITES[0], "runner": "pytest"}])
    record = round_tests.run_round_tests(run, head, [*support, "tests/test_foo.py"], lambda failed: True)
    assert [c["command"] for c in launched] == ["pytest -q tests/test_foo.py"]
    assert record["unrunnable"] == []
    assert run.warnings == []


def test_run_round_tests_for_an_untrusted_pr_starts_nothing(work, launched):
    start, _ = _changed(work)
    run = _Run(work, local_ok=False)
    record = round_tests.run_round_tests(run, start, [], lambda failed: True)
    assert launched == []
    assert record["untrusted"] is True
    assert record["status"] == "unrunnable"
    assert record["unrunnable"] == ["tests/test_foo.py"]
    assert record["runs"] == []
    assert any("書き込みの権限" in w for w in run.warnings)


def test_run_round_tests_tells_unrunnable_and_unmapped_files(work, launched):
    start = _head(work)
    _commit(work, {"web/button.ts": "export const b = 2\n", "README.md": "# s\n"}, "画面と文書")
    run = _Run(work)
    record = round_tests.run_round_tests(run, start, [], lambda failed: True)
    assert record["status"] == "unrunnable"
    assert record["unrunnable"] == ["web/button.test.ts"]
    assert record["unmapped"] == 1
    assert any("web/button.test.ts" in w for w in run.warnings)
    assert any("対応するテストが無い" in w for w in run.warnings)


def test_run_round_tests_with_a_documents_only_change_is_none(work, launched):
    start = _head(work)
    _commit(work, {"README.md": "# s\n"}, "文書")
    record = round_tests.run_round_tests(_Run(work), start, [], lambda failed: True)
    assert record["status"] == "none"
    assert launched == []


def test_fix_attempts_and_run_policy_come_from_the_limits():
    assert limits.value(round_tests.FIX_ATTEMPTS, "count") == 2
    assert round_tests.RUN_POLICY == "test-run.test"  # cross-refactoring の検証と同じ方針
    assert "ndf.domains.crossreview.round_tests" in limits.policy(round_tests.RUN_POLICY).read_by


# --- slots.allowed_env ---------------------------------------------------------------------------


def test_allowed_env_keeps_only_the_default_and_allowed_names():
    environ = {
        "PATH": "/bin",
        "HOME": "/h",
        "LC_ALL": "C",
        "GH_TOKEN": "t",
        "AWS_SECRET_ACCESS_KEY": "s",
        "JAVA_HOME": "/j",
        "ANDROID_HOME": "/a",
        "ANDROID_SDK_ROOT": "/r",
    }
    got = slots.allowed_env(environ, allow=("JAVA_HOME", "ANDROID_*"))
    assert got == {"PATH": "/bin", "HOME": "/h", "LC_ALL": "C", "JAVA_HOME": "/j", "ANDROID_HOME": "/a", "ANDROID_SDK_ROOT": "/r"}


def test_allowed_env_without_allow_keeps_the_default_list():
    assert slots.allowed_env({"PATH": "/bin", "NODE_OPTIONS": "x"}) == {"PATH": "/bin"}


def test_run_command_passes_the_given_environment(tmp_path, monkeypatch):
    """`env` を受けたら、その辞書にスロットの変数を足して子へ渡す（親の環境を渡さない）。子のプロセスは起動しない。"""
    monkeypatch.setenv("GH_TOKEN", "secret")
    seen: dict[str, Any] = {}

    class FakePopen:
        returncode = 0

        def __init__(self, command: str, **kwargs: Any) -> None:
            seen["env"] = kwargs["env"]

        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            return "", ""

    @contextlib.contextmanager
    def fake_gate(command: Any, cwd: Path, *, options: Any = None):
        yield slots.Held(env={"NDF_TEST_SLOT": "1"})

    monkeypatch.setattr(slots.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(slots, "gate", fake_gate)
    slots.run_command("pytest tests", tmp_path, 30, suites=[], env={"PATH": "/bin"})
    assert seen["env"] == {"PATH": "/bin", "NDF_TEST_SLOT": "1"}
