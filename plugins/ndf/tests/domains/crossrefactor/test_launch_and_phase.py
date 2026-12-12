"""担当の起動と工程の記録。

- #750: 提案の担当が結果ファイルを提出先に書けず結果が無い（提出先が読み取り用ディレクトリの外）
- #2057: drive が完了した回を返す案内に、持たない --reopen を書く
- #3313: テストを足す担当が結果を出さずに終わると、起点が記録されておらず範囲を確定できずに止まる
- #3747: 起動の費用が常に 0 で記録される（報告しない CLI も 0 と書く）
"""

from __future__ import annotations

import json
from pathlib import Path
from pathlib import PurePosixPath as P

import git_sandbox
import pytest

from ndf.adapters import agents, git
from ndf.contracts import facts
from ndf.domains.crossrefactor import cost_decide, finished_decide, launch, launch_decide, phase_decide

DIRS = (P("/rf/read"), P("/rf/work"), P("/tmp/rf"))


def test_propose_result_is_inside_the_read_only_dir():
    got = launch_decide.result_location("propose", "codex", "rf199-r2", DIRS)
    assert got.workdir == P("/rf/read/codex")
    assert got.submit == P("/rf/read/codex/.cross_refactoring/codex-propose-rf199-r2-result.json")
    assert got.collect == P("/tmp/rf/codex-propose-rf199-r2-result.json")


@pytest.mark.parametrize("phase", facts.ids("loop-phases", skill="cross-refactoring", launch=True))
def test_every_launched_phase_submits_inside_its_own_workdir(phase):
    got = launch_decide.result_location(phase, "claude", "rf1-r1", DIRS)
    assert got.submit.is_relative_to(got.workdir)
    # 進捗のファイルも担当が動くディレクトリの中に置く（外は書けず、無進捗で止められる）
    assert got.progress.is_relative_to(got.workdir / launch_decide.RESULT_DIR)


def test_coding_phases_run_in_the_writable_work_dir():
    assert launch_decide.workdir_of("implement", "claude", *DIRS[:2]) == P("/rf/work")


def _repo_at(path: Path) -> Path:
    """担当が動くディレクトリを git の作業場所にする（起動の前の作り直しが git を読む）。"""
    path.mkdir(parents=True)
    git_sandbox.sh(path, "init", "-q", "-b", "main")
    git_sandbox.sh(path, "commit", "-q", "--allow-empty", "-m", "初め")
    return path


def test_coding_launch_names_and_watches_a_progress_file_inside_the_work_dir(tmp_path: Path, monkeypatch):
    # claude の --output-format json は完了まで標準出力を出さないため、担当が追記する進捗のファイルで無進捗を測る
    seen: list[agents.Launch] = []

    def launcher(spec: agents.Launch) -> agents.AgentStatus:
        seen.append(spec)
        return agents.AgentStatus(spec.agent, agents.AgentState.DONE, 0, "", ())

    git_sandbox.isolate_git(tmp_path, monkeypatch)
    dirs = launch.Dirs(tmp_path / "read", _repo_at(tmp_path / "work"), tmp_path / "logs", tmp_path / "raw")
    launch.run(launch.Request("implement", "claude", "直す", "rf1-r1"), dirs, launcher)
    progress = seen[0].paths.progress
    assert progress is not None and progress in seen[0].paths.watched()
    assert progress.is_relative_to(dirs.work)
    assert str(progress.relative_to(dirs.work)) in seen[0].argv[-1]


def test_finished_guidance_without_a_reopen_flag_does_not_name_one():
    got = finished_decide.finished(
        (None, None), ("abc", ["--scope", "lib"]), reopen_flag=None, discard_hint="状態ファイルを消して init から"
    )
    assert got.keep
    assert got.notes and all("--reopen" not in n for n in got.notes)
    assert all("状態ファイルを消して init から" in n for n in got.notes)


def test_finished_guidance_names_the_flag_the_drive_has():
    got = finished_decide.finished((None, ["a"]), ("abc", ["a"]), reopen_flag="--reopen", discard_hint="x")
    assert got.keep and got.notes == ("ℹ head を比べられないため前回の結果を返す（打ち直すなら --reopen）",)


def test_finished_reruns_when_the_head_or_the_args_differ():
    assert not finished_decide.finished(("a", ["x"]), ("b", ["x"]), reopen_flag=None, discard_hint="x").keep
    assert not finished_decide.finished(("a", ["x"]), ("a", ["y"]), reopen_flag=None, discard_hint="x").keep
    assert finished_decide.finished(("a", ["x"]), ("a", ["x"]), reopen_flag=None, discard_hint="x") == finished_decide.Finished(True)


def test_phase_start_records_the_origin_before_launch():
    phases = phase_decide.start_phase({"add-tests": {"result": "old"}}, "add-tests", "c0ffee", "2026-11-14T12:00:00+09:00")
    assert phases["add-tests"] == {"base_sha": "c0ffee", "started_at": "2026-11-14T12:00:00+09:00"}


def test_no_result_without_an_origin_skips_the_item_instead_of_stopping():
    # #3313 の形: 記録 phases.add-tests に base_sha が無い
    got = phase_decide.on_no_result({}, "beef", spare=True)
    assert got.kind == phase_decide.SKIP and got.undo is None


def test_no_result_with_an_origin_undoes_and_reassigns():
    got = phase_decide.on_no_result({"base_sha": "c0ffee"}, "beef", spare=True)
    assert (got.kind, got.undo) == (phase_decide.REASSIGN, ("c0ffee", "beef"))
    nothing_written = phase_decide.on_no_result({"base_sha": "c0ffee"}, "c0ffee", spare=False)
    assert (nothing_written.kind, nothing_written.undo) == (phase_decide.SKIP, None)


@pytest.mark.parametrize(
    ("output", "want"),
    [
        ('{"result": "済んだ", "total_cost_usd": 1.5}', 1.5),
        ('{"result": "済んだ"}', None),
        ('{"total_cost_usd": true}', None),
        ("途中で切れた出力", None),
    ],
)
def test_reported_cost_is_the_usd_in_the_output_or_unknown(output, want):
    assert cost_decide.reported(output) == want


def test_phase_costs_keep_unknown_launches_apart_from_zero():
    got = cost_decide.add(cost_decide.add(cost_decide.add({}, "implement", 0.5), "implement", None), "propose", None)
    assert got == {"implement": {"usd": 0.5, "known": 1, "unknown": 1}, "propose": {"usd": 0.0, "known": 0, "unknown": 1}}
    assert cost_decide.totals(got) == {"cost": 0.5, "cost_unknown": 2}
    assert cost_decide.totals({"propose": got["propose"]}) == {"cost": None, "cost_unknown": 1}
    assert cost_decide.totals(cost_decide.add({}, "fix", 0.0)) == {"cost": 0.0, "cost_unknown": 0}


@pytest.mark.parametrize(("runtime", "want"), [("claude", 0.75), ("codex", None)])
def test_launch_cost_reads_only_the_claude_report(tmp_path: Path, monkeypatch, runtime, want):
    dirs = launch.Dirs(tmp_path / "read", tmp_path / "work", tmp_path / "logs", tmp_path / "raw")
    req = launch.Request("implement", runtime, "直す", "rf1-r1")
    assert launch.cost(req, dirs) is None  # 出力が無ければ不明

    def launcher(spec: agents.Launch) -> agents.AgentStatus:
        spec.paths.out.write_text('{"result": "済んだ", "total_cost_usd": 0.75}', encoding="utf-8")
        return agents.AgentStatus(spec.agent, agents.AgentState.DONE, 0, "", ())

    git_sandbox.isolate_git(tmp_path, monkeypatch)
    _repo_at(dirs.work)
    launch.run(req, dirs, launcher)
    assert launch.cost(req, dirs) == want


# #3955 の受け入れ条件 13: 読むだけの claude の起動を相手役を決める部品へ移しても、cross-refactoring の起動の引数と本文の取り出しは変えない
READ_ONLY_CLAUDE = [
    "claude", "-p", "--output-format", "json", "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config",
    "--disable-slash-commands", "--system-prompt", "cross-refactoring の propose の担当",
    "--tools", "Read,Grep,Glob", "--allowed-tools", "Read,Grep,Glob", "--permission-mode", "acceptEdits", "提案する",
]  # fmt: skip


def _collected(tmp_path: Path, runtime: str, output: str):
    """読み取りの工程の担当を偽の起動で動かし、起動の中身と回収した結果を返す。"""
    _repo_at(tmp_path / "read" / runtime)
    dirs = launch.Dirs(tmp_path / "read", tmp_path / "work", tmp_path / "logs", tmp_path / "raw")
    seen: list[agents.Launch] = []

    def fake(spec: agents.Launch) -> agents.AgentStatus:
        seen.append(spec)
        spec.paths.out.parent.mkdir(parents=True, exist_ok=True)
        spec.paths.out.write_text(output, encoding="utf-8")
        return agents.AgentStatus(spec.agent, agents.AgentState.DONE, 0, "", ())

    got, _ = launch.run(launch.Request("propose", runtime, "提案する", "rf1", key="proposals"), dirs, fake)
    return seen[0], got


@pytest.mark.parametrize(
    ("runtime", "output", "want"),
    [
        ("claude", json.dumps({"result": 'メモ\n{"proposals": [{"id": "p1"}]}'}), [{"id": "p1"}]),
        ("claude", '途中で切れた {"proposals": [{"id": "p2"}]}', [{"id": "p2"}]),
        ("codex", 'ログ\n{"proposals": [{"id": "p3"}]}\n', [{"id": "p3"}]),
    ],
)
def test_issue_3955_read_only_launch_is_unchanged(tmp_path: Path, monkeypatch, runtime, output, want):
    """claude の起動の引数は変えず、本文は claude なら外側の JSON の result（JSON でなければ出力のまま）、ほかは出力の末尾から取る。"""
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    spec, got = _collected(tmp_path, runtime, output)
    assert got == {"proposals": want} and spec.agent == runtime
    if runtime == "claude":
        assert list(spec.argv) == READ_ONLY_CLAUDE


# --- 担当の起動の直前の `.cross_refactoring/` の作り直し（#4244 の 11・12） ---


def _workdir_with_leftovers(tmp_path: Path, phase: str, tracked: bool) -> tuple[launch.Dirs, Path]:
    dirs = launch.Dirs(tmp_path / "read", tmp_path / "work", tmp_path / "logs", tmp_path / "raw")
    workdir = _repo_at(Path(launch.location_of(launch.Request(phase, "claude", "", "rf1"), dirs).workdir))
    old = workdir / launch_decide.RESULT_DIR / "old-progress.log"
    old.parent.mkdir()
    old.write_text("前の起動\n", encoding="utf-8")
    if tracked:
        git_sandbox.sh(workdir, "add", "-f", "-A")
        git_sandbox.sh(workdir, "commit", "-q", "-m", "作業ファイルが入った")
    return dirs, workdir


@pytest.mark.parametrize("tracked", [False, True])
@pytest.mark.parametrize("phase", ["implement", "propose"])
def test_the_result_dir_is_clean_when_the_runtime_starts(tmp_path: Path, monkeypatch, phase, tracked):
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    dirs, workdir = _workdir_with_leftovers(tmp_path, phase, tracked)
    seen: list[tuple[str, list[str]]] = []

    def launcher(spec: agents.Launch) -> agents.AgentStatus:
        results = spec.cwd / launch_decide.RESULT_DIR
        seen.append((git.Git(spec.cwd).run("ls-files", "--", launch_decide.RESULT_DIR), sorted(p.name for p in results.iterdir())))
        return agents.AgentStatus(spec.agent, agents.AgentState.DONE, 0, "", ())

    launch.run(launch.Request(phase, "claude", "する", "rf1", key="proposals"), dirs, launcher)
    assert seen == [("", [".gitignore"])]
    git_sandbox.sh(workdir, "add", "-A")
    git_sandbox.sh(workdir, "commit", "-q", "--allow-empty", "-m", "担当のコミット")
    assert git.Git(workdir).run("ls-files", "--", launch_decide.RESULT_DIR) == ""


def test_the_runtime_is_not_launched_when_the_removal_commit_fails(tmp_path: Path, monkeypatch):
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    dirs, workdir = _workdir_with_leftovers(tmp_path, "implement", True)
    hook = workdir / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    with pytest.raises(git.GitError):
        launch.run(launch.Request("implement", "claude", "する", "rf1"), dirs, lambda spec: pytest.fail("起動した"))
