"""工程「リファクタリング」の差し込み `refactor`（`ndf.progress.refactor_values`）。

実装計画のスプリントの終わりの候補を cross-refactoring へ渡し（#3879 構成要素 5）、設定が無ければ既定の起動を組む（#3908 の決定 7）。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import git_sandbox
import pytest
import strategy_fixture
from sprint_fixture import sprint_repo as _sprint_repo
from sprint_fixture import with_worker as _with_worker

from ndf.adapters.git import Git
from ndf.core import branch_strategy
from ndf.core.route import launch_scripts
from ndf.progress import command, definition, invoke, refactor_values


# #3882 の implementation-plan の「リファクタリングの時機」の表の形（時機 | 対象 | 理由）
SPRINT_END_PLAN = """# 実装計画: #{n}

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触るファイルは 120 行でテストは 8 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | {target} | {reason} |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| スプリントの終わり | 表の外の行は読まない |
"""
REFACTOR_PROJECT = {"workflow": {"launch": {"refactor": ["ndf-refactor", "--pr", "7"]}}}
# `workflow` のキーを持たないリポジトリの設定（読み込み済みの `.ndf/project.json` の中身。既定の起動を組む材料）
DEFAULT_PROJECT = {"branch_strategy": strategy_fixture.section("web-develop"), "ci": {"required_checks": ["test"]}}


def _write_plan(repo: Path, n: int, target: str, reason: str = "3 つの単位が同じ関数へ足す") -> None:
    (repo / "issues").mkdir(exist_ok=True)
    (repo / "issues" / str(n)).mkdir(parents=True, exist_ok=True)
    (repo / "issues" / str(n) / "plan.md").write_text(SPRINT_END_PLAN.format(n=n, target=target, reason=reason), encoding="utf-8")


def _refactor_values(tmp_path: Path, monkeypatch, issues: list[int], prepare, project: dict = REFACTOR_PROJECT) -> tuple[dict, Path]:
    _with_worker(monkeypatch)
    repo = _sprint_repo(tmp_path, project)
    prepare(repo)
    work = tmp_path / "w"
    work.mkdir()
    inputs = {"worktree": str(repo), "branch": "sprint/s1", "issues": issues}
    run = invoke.StageRun(invoke.PLAN, "cross-refactoring", inputs, (), "none", "refactor")
    t = invoke.template("cross-refactoring")
    assert t is not None
    return invoke.template_values(t, run, work, repo, project=project, local_tests=True), work


def test_cross_refactoring_gets_the_sprint_end_rows_of_the_implementation_plans_as_candidates(tmp_path, monkeypatch):
    # #3879 構成要素 5: 実装計画の「スプリントの終わり」の行を課題の番号を添えて書き、refactor の後ろに --candidates を足す
    def prepare(repo: Path) -> None:
        _write_plan(repo, 1, "`invoke.py` の補いの並び")
        _write_plan(repo, 3, "しない", "単位が 1 つ")

    values, work = _refactor_values(tmp_path, monkeypatch, [1, 2, 3], prepare)
    candidates = work / "refactor-candidates.md"
    assert values["refactor"] == ["ndf-refactor", "--pr", "7", "--candidates", str(candidates)]
    assert candidates.read_text(encoding="utf-8") == "- #1: `invoke.py` の補いの並び（理由: 3 つの単位が同じ関数へ足す）\n"


def test_cross_refactoring_keeps_a_sprint_end_row_with_escaped_pipes(tmp_path, monkeypatch):
    # エスケープしたパイプは列を区切らない（正しい Markdown の表の行を黙って落とさない）
    def prepare(repo: Path) -> None:
        _write_plan(repo, 1, "`a \\| b` の分岐", "A \\| B の両方で使う")

    values, work = _refactor_values(tmp_path, monkeypatch, [1], prepare)
    assert values["refactor"][-1] == str(work / "refactor-candidates.md")
    assert (work / "refactor-candidates.md").read_text(encoding="utf-8") == "- #1: `a | b` の分岐（理由: A | B の両方で使う）\n"


def test_cross_refactoring_without_sprint_end_candidates_keeps_the_launch_and_writes_no_file(tmp_path, monkeypatch):
    def prepare(repo: Path) -> None:
        _write_plan(repo, 1, "しない", "単位が 1 つ")
        # 「リファクタリングの時機」の見出しの無い実装計画（表の外のスプリントの終わりの行は読まない）
        (repo / "issues" / "2").mkdir(parents=True, exist_ok=True)
        (repo / "issues" / "2" / "plan.md").write_text("# 実装計画: #2\n\n| スプリントの終わり | x | y |\n", encoding="utf-8")

    values, work = _refactor_values(tmp_path, monkeypatch, [1, 2], prepare)
    assert values["refactor"] == ["ndf-refactor", "--pr", "7"]
    assert not (work / "refactor-candidates.md").exists()


def test_refactor_stage_of_the_workflow_builds_the_plan_with_the_candidates(tmp_path, monkeypatch):
    # 手で組んだ StageRun でなく、実際の工程の定義から入力を取り、プランを組む
    _with_worker(monkeypatch)
    repo = _sprint_repo(tmp_path, REFACTOR_PROJECT)
    _write_plan(repo, 1, "`command.py` の作成の関数")
    stage = definition.load_definition("standard").stage("リファクタリング")
    context = {"issues": [1], "worktree": str(repo), "branch": "sprint/s1", "mode": "standard"}
    run = invoke.stage_run(stage, stage.steps[0], invoke.resolve_inputs(stage, context))
    assert run.inputs["issues"] == [1]
    work = tmp_path / "w"
    work.mkdir()
    argv = invoke.plan_argv(run, work, None, repo)
    plan = json.loads(Path(argv[argv.index("next") + 1]).read_text())
    refactor = next(s for s in plan["steps"] if s["id"] == "refactor")
    assert refactor["run"][-2:] == ["--candidates", str(work / "refactor-candidates.md")]


def _default(gate: list[str]) -> list[str]:
    """追跡ブランチの無い作業場所の既定の起動（起点は手元の develop）。"""
    return launch_scripts.refactor_launch("sprint/s1", "refs/heads/develop", "develop", "develop", gate)


def _watch_load(monkeypatch) -> list[Path]:
    """`branch_strategy.load`（設定のファイルの読み直し）を呼んだら記録する見張り。"""
    seen: list[Path] = []
    held = branch_strategy.load
    monkeypatch.setattr(branch_strategy, "load", lambda root: seen.append(Path(root)) or held(root))
    return seen


def test_refactor_without_the_workflow_settings_is_the_default_launch(tmp_path, monkeypatch):
    # #3908 の決定 7・受け入れ条件 2: `.ndf/project.json` に workflow が無ければ、既定の起動（REFACTOR_WITH_SCOPE の包み）を組む。
    # 起点は読み込み済みの設定のマージ先（develop）を、工程の条件 code_in_diff と同じ規則で参照にしたもの
    seen = _watch_load(monkeypatch)
    values, _ = _refactor_values(tmp_path, monkeypatch, [1], lambda repo: None, DEFAULT_PROJECT)
    assert values["refactor"] == _default(["--required", "test"])
    assert seen == []


def test_the_default_launch_takes_the_remote_of_the_worktree_as_the_stage_condition_does(tmp_path, monkeypatch):
    # 作業場所のリモート名の追跡ブランチを起点にする（`command.base_ref` の 1 か所）
    def prepare(repo: Path) -> None:
        (repo / ".ndf" / "worktree.json").write_text(json.dumps({"version": 1, "remote": "upstream"}), encoding="utf-8")
        _commit(repo, "base.py")
        _git(repo, "update-ref", "refs/remotes/upstream/develop", "HEAD")

    values, _ = _refactor_values(tmp_path, monkeypatch, [1], prepare, DEFAULT_PROJECT)
    repo = tmp_path / "repo"
    ref = command.BaseRef("refs/remotes/upstream/develop", "upstream/develop")
    assert values["refactor"] == launch_scripts.refactor_launch("sprint/s1", *ref, "develop", ["--required", "test"])
    assert command.base_ref(Git(repo), "develop") == ref


def test_the_default_launch_gets_the_candidates_after_it(tmp_path, monkeypatch):
    values, work = _refactor_values(tmp_path, monkeypatch, [1], lambda repo: _write_plan(repo, 1, "`invoke.py`"), DEFAULT_PROJECT)
    launch = _default(["--required", "test"])
    assert values["refactor"] == [*launch, "--candidates", str(work / "refactor-candidates.md")]


def test_refactor_without_the_required_checks_is_named_as_missing(tmp_path, monkeypatch):
    # 必須のチェックが無ければ既定を組まず、refactor を欠けとして挙げて起動の前に止まる
    project = {"branch_strategy": DEFAULT_PROJECT["branch_strategy"]}
    with pytest.raises(invoke.TemplateValuesMissing) as got:
        _refactor_values(tmp_path, monkeypatch, [1], lambda repo: None, project)
    assert got.value.missing["refactor"] == invoke.FROM_PROJECT


# #4566: 既定の起動は、工程の条件 tests_verifiable と同じ手段の判定（means.decide）で確かめ先を決める（不変条件 I1）
SUITES = {"suites": [{"name": "unit", "runner": "pytest", "command": "pytest -q"}]}


@pytest.mark.parametrize("ci", [{}, {"ci": {"only": False}}])
def test_the_default_launch_without_required_checks_uses_the_local_test(tmp_path, monkeypatch, ci):
    project = {"branch_strategy": DEFAULT_PROJECT["branch_strategy"], "test": {**SUITES, **ci}}
    values, _ = _refactor_values(tmp_path, monkeypatch, [1], lambda repo: None, project)
    assert values["refactor"] == _default(["--local-test"])


@pytest.mark.parametrize("ci", [{}, {"ci": {"only": False}}, {"ci": {"only": True}}])
def test_the_default_launch_with_required_checks_waits_for_them_whatever_the_ci_test_setting(tmp_path, monkeypatch, ci):
    # 受け入れ条件 1・2・3: 必須のチェックがあれば、CI テストの設定に関わらず --required で起動する
    project = {**DEFAULT_PROJECT, "test": {**SUITES, **ci}}
    values, _ = _refactor_values(tmp_path, monkeypatch, [1], lambda repo: None, project)
    assert values["refactor"] == _default(["--required", "test"])
    assert "--local-test" not in values["refactor"]


def test_ci_tests_without_required_checks_build_no_launch(tmp_path, monkeypatch):
    # 決定 2: CI テストの設定があり必須のチェックが無ければ、手段は無し（条件の語も偽）
    project = {"branch_strategy": DEFAULT_PROJECT["branch_strategy"], "test": {**SUITES, "ci": {"only": True}}}
    with pytest.raises(invoke.TemplateValuesMissing):
        _refactor_values(tmp_path, monkeypatch, [1], lambda repo: None, project)


def test_a_given_launch_is_used_even_without_means(tmp_path, monkeypatch):
    # 起動の指定は手段から組む起動より先に使う（優先順位の表の 3 行目）
    values, _ = _refactor_values(tmp_path, monkeypatch, [1], lambda repo: None, REFACTOR_PROJECT)
    assert values["refactor"] == ["ndf-refactor", "--pr", "7"]


# --- 範囲はスプリントで変えたファイルだけ（#4634） ---

ORIGIN_DEVELOP = "refs/remotes/origin/develop"


def _git(repo: Path, *args: str) -> str:
    return git_sandbox.sh(repo, *args, identity=True, strip=True)


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(f"# {name}\n", encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-qm", name)


def _advance_origin(repo: Path, name: str) -> None:
    """ベースブランチの側だけにファイル `name` のコミットを足し、追跡ブランチ origin/develop をそこへ進める（手元の develop は動かさない）。"""
    _git(repo, "checkout", "-q", "--detach", ORIGIN_DEVELOP)
    _commit(repo, name)
    _git(repo, "update-ref", ORIGIN_DEVELOP, "HEAD")
    _git(repo, "checkout", "-q", "sprint/s1")


def _stale_develop(repo: Path) -> None:
    """手元の develop が origin/develop より古く、スプリントブランチ（s.py を足した）が origin/develop をマージした作業場所にする。"""
    _commit(repo, "base.py")
    _git(repo, "branch", "develop")
    _git(repo, "update-ref", ORIGIN_DEVELOP, "HEAD")
    _commit(repo, "s.py")
    _advance_origin(repo, "other.py")
    _git(repo, "merge", "-q", "--no-edit", ORIGIN_DEVELOP)


def _launch(repo: Path) -> list[str]:
    """今の作業場所の既定の起動の並び（`bash -c 台本 差分の起点 ...`）。"""
    launch = refactor_values._default_launch({"branch": "sprint/s1"}, DEFAULT_PROJECT, str(repo))
    assert launch is not None
    return launch


def _base_and_scope(repo: Path) -> tuple[str, list[str]]:
    """既定の起動の `--base` の値と、台本が `--scope` に渡すファイル（差分の起点 `launch[3]` からの 3 ドットの差分）。

    台本は打たず、範囲は本物の git で台本と同じ差分を読んで確かめる（子のプロセスを起動するテストを増やさない）。
    """
    launch = _launch(repo)
    diff = Git(repo).run("diff", "--name-only", "--diff-filter=d", f"{launch[3]}...HEAD")
    return launch[launch.index("--base") + 1], [f"./{name}" for name in diff.splitlines()]


def _run_launch(tmp_path: Path, repo: Path) -> list[str]:
    """既定の起動を偽のエントリポイントで打ち、エントリポイントが受けた引数を返す（台本の失敗の扱いを見る 1 件だけに使う）。"""
    launch = _launch(repo)
    tools = tmp_path / "bin"
    tools.mkdir(exist_ok=True)
    for name, body in (("entry", 'printf "%s\\n" "$@" > "$ARGS_FILE"'),):
        (tools / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (tools / name).chmod(0o755)
    launch[launch.index("ndf")] = str(tools / "entry")
    args = tmp_path / "args"
    env = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "ARGS_FILE": str(args)}
    subprocess.run(launch, cwd=repo, env=env, check=True, capture_output=True)
    return args.read_text(encoding="utf-8").splitlines()


def test_the_scope_leaves_out_the_base_side_files_when_the_local_base_is_stale(tmp_path):
    # 受け入れ条件 1
    repo = _sprint_repo(tmp_path)
    _stale_develop(repo)
    assert _launch(repo)[3] == ORIGIN_DEVELOP
    assert _base_and_scope(repo) == ("origin/develop", ["./s.py"])


def test_the_scope_is_taken_from_the_merge_base_when_the_local_base_is_up_to_date(tmp_path):
    # 受け入れ条件 2: 手元と追跡ブランチが同じコミットなら、範囲は手元を起点にした 3 ドットの差分と同じ
    repo = _sprint_repo(tmp_path)
    _commit(repo, "base.py")
    _git(repo, "update-ref", ORIGIN_DEVELOP, "HEAD")
    _commit(repo, "s.py")
    _advance_origin(repo, "other.py")
    _git(repo, "branch", "develop", ORIGIN_DEVELOP)
    before = [f"./{name}" for name in _git(repo, "diff", "--name-only", "--diff-filter=d", "develop...HEAD").splitlines()]
    assert _base_and_scope(repo) == ("origin/develop", before) == ("origin/develop", ["./s.py"])


def test_the_scope_is_taken_from_the_local_base_without_a_remote(tmp_path):
    # 受け入れ条件 3
    repo = _sprint_repo(tmp_path)
    _commit(repo, "base.py")
    _git(repo, "branch", "develop")
    _commit(repo, "s.py")
    assert _launch(repo)[3] == "refs/heads/develop"
    assert _base_and_scope(repo) == ("develop", ["./s.py"])


def test_moving_the_local_base_keeps_the_arguments_of_the_stopped_run(tmp_path):
    # 受け入れ条件 4: 手元の develop を、マージ済みの origin/develop まで進めても --base と --scope は同じ（再開を断られない）
    repo = _sprint_repo(tmp_path)
    _stale_develop(repo)
    stopped = (_launch(repo), _base_and_scope(repo))
    _git(repo, "update-ref", "refs/heads/develop", ORIGIN_DEVELOP)
    assert (_launch(repo), _base_and_scope(repo)) == stopped


def test_merging_the_base_into_the_sprint_branch_keeps_the_arguments_of_the_stopped_run(tmp_path):
    # 受け入れ条件 5
    repo = _sprint_repo(tmp_path)
    _stale_develop(repo)
    stopped = (_launch(repo), _base_and_scope(repo))
    _advance_origin(repo, "later.py")
    _git(repo, "merge", "-q", "--no-edit", ORIGIN_DEVELOP)
    assert (_launch(repo), _base_and_scope(repo)) == stopped


def test_the_default_launch_stops_without_running_when_the_diff_cannot_be_read(tmp_path):
    # 受け入れ条件 7: 追跡ブランチも手元のベースブランチも無ければ、refactor run を打たずに precondition の停止を出す
    repo = _sprint_repo(tmp_path)
    _commit(repo, "s.py")
    got = _run_launch(tmp_path, repo)
    assert got[:6] == ["contracts", "emit", "--tool", "refactor", "--status", "stopped"]
    assert got[got.index("--cause") + 1 :] == ["precondition", "git diff が失敗"]
