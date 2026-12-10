"""版上げの前に保存した既定の起動を、再実行のときに今の既定の起動へ組み直す（#4716 の決定 5・受け入れ条件 1・2）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import strategy_fixture
from sprint_fixture import sprint_repo as _sprint_repo
from sprint_fixture import with_worker as _with_worker

from ndf.contracts.worker_kinds import read_values, write_values
from ndf.core.route import launch_scripts
from ndf.progress import invoke, plan_runs, recover

PROJECT = {"branch_strategy": strategy_fixture.section("web-develop"), "ci": {"required_checks": ["test"]}}
BRANCH = "sprint/s1"
POOL = [plan_runs.POOL_FLAG, "code-review.g0.r0"]


def _legacy_review(base: str = "develop", template: str = "cross-review") -> list[str]:
    """前のバージョンの `review_launch` が組んだ並び。"""
    return ["sh", "-c", launch_scripts.LEGACY_REVIEW_WITH_PR, BRANCH, *launch_scripts.review_command(template, base)]


def _legacy_refactor(base: str = "main") -> list[str]:
    """前のバージョンの `refactor_launch` が組んだ並び（差分の起点と `--base` は同じ値）。"""
    run = ["ndf", "refactor", "run", "--branch", BRANCH, "--base", base, "--required", "test"]
    return ["bash", "-c", launch_scripts.LEGACY_REFACTOR_WITH_PR, BRANCH, base, *run]


def _stopped(tmp_path: Path, monkeypatch, template: str, name: str, launch: list[str], project: dict = PROJECT):
    """前のバージョンが起動 `launch` を差し込み `name` に保存して止まった工程の（呼び出し, 保存先, 作業場所）。"""
    _with_worker(monkeypatch)
    repo = _sprint_repo(tmp_path, project)
    work = tmp_path / "w"
    work.mkdir()
    inputs = {"worktree": str(repo), "branch": BRANCH, "issues": [1]}
    run = invoke.StageRun(invoke.PLAN, template, inputs, (), "none", template)
    values = {"repo": str(repo), "worktree": str(repo), "branch": BRANCH, "remote": "origin", "worker": ["w"], name: launch}
    write_values(work, template, values, inputs, (True, False))
    return run, work, repo


def _prepared_value(run, work: Path, repo: Path, name: str) -> list[str]:
    return invoke._prepared(run, work, repo).values[name]


def test_a_saved_legacy_review_is_rebuilt_into_the_default_launch(tmp_path, monkeypatch, capsys):
    run, work, repo = _stopped(tmp_path, monkeypatch, "cross-review", "review", _legacy_review("main"))
    want = launch_scripts.review_launch("cross-review", BRANCH, "develop", "develop")
    assert _prepared_value(run, work, repo, "review") == want
    held = read_values(work)
    assert held is not None and held["values"]["review"] == want
    assert (held["plan"], held["values"]["worker"], held["inputs"]["issues"]) == ("cross-review", ["w"], [1])
    assert (held["local_tests"], held["lint"]) == (True, False)
    assert recover.launched_by_default(work, "cross-review")
    assert "前のバージョンが組んだ既定の起動（review）" in capsys.readouterr().err


def test_a_saved_legacy_refactor_is_rebuilt_with_the_base_of_today(tmp_path, monkeypatch, capsys):
    run, work, repo = _stopped(tmp_path, monkeypatch, "cross-refactoring", "refactor", _legacy_refactor("main"))
    got = _prepared_value(run, work, repo, "refactor")
    # 追跡ブランチの無い作業場所の起点は手元の develop。保存した --base main は引き継がない
    assert got == launch_scripts.refactor_launch(BRANCH, "refs/heads/develop", "develop", "develop", ["--required", "test"])
    held = read_values(work)
    assert held is not None and held["values"]["refactor"] == got
    assert "前のバージョンが組んだ既定の起動（refactor）" in capsys.readouterr().err


def test_the_rebuilt_review_keeps_the_round_pool(tmp_path, monkeypatch):
    run, work, repo = _stopped(tmp_path, monkeypatch, "cross-review", "review", [*_legacy_review(), *POOL])
    want = [*launch_scripts.review_launch("cross-review", BRANCH, "develop", "develop"), *POOL]
    assert _prepared_value(run, work, repo, "review") == want


@pytest.mark.parametrize(
    ("template", "name", "launch"),
    [("cross-review", "review", _legacy_review()), ("cross-refactoring", "refactor", _legacy_refactor())],
)
def test_a_launch_written_in_the_settings_is_not_rebuilt(tmp_path, monkeypatch, capsys, template, name, launch):
    # 利用者が前の既定の起動と同じコマンドを設定に書いた場合は、そのまま使う
    project = {**PROJECT, "workflow": {"launch": {name: launch}}}
    run, work, repo = _stopped(tmp_path, monkeypatch, template, name, launch, project)
    before = (work / "values.json").read_text(encoding="utf-8")
    assert _prepared_value(run, work, repo, name) == launch
    assert (work / "values.json").read_text(encoding="utf-8") == before
    assert capsys.readouterr().err == ""
    assert name != "review" or not recover.launched_by_default(work, template)


@pytest.mark.parametrize("launch", [["my-review", "--pr", "5"], launch_scripts.review_launch("cross-review", BRANCH, "x", "y")])
def test_a_launch_that_is_not_the_legacy_default_is_kept(tmp_path, monkeypatch, launch):
    run, work, repo = _stopped(tmp_path, monkeypatch, "cross-review", "review", launch)
    before = (work / "values.json").read_text(encoding="utf-8")
    assert _prepared_value(run, work, repo, "review") == launch
    assert (work / "values.json").read_text(encoding="utf-8") == before


def test_unreadable_settings_leave_the_saved_values_and_are_not_the_default(tmp_path, monkeypatch):
    run, work, repo = _stopped(tmp_path, monkeypatch, "cross-review", "review", _legacy_review())
    (repo / ".ndf" / "project.json").write_text(json.dumps({"workflow": {"launch": {"review": 1}}}), encoding="utf-8")
    before = (work / "values.json").read_text(encoding="utf-8")
    with pytest.raises(invoke.route.RouteError):
        invoke._prepared(run, work, repo)
    assert (work / "values.json").read_text(encoding="utf-8") == before
    assert not recover.launched_by_default(work, "cross-review")


@pytest.mark.parametrize("template", ["cross-review", "check", "design", "document-review"])
def test_legacy_review_returns_the_branch_and_the_pool(template):
    launch = _legacy_review(template=template)
    assert launch_scripts.legacy_review(template, launch, plan_runs.POOL_FLAG) == (BRANCH, None)
    assert launch_scripts.legacy_review(template, [*launch, *POOL], plan_runs.POOL_FLAG) == (BRANCH, POOL[1])


@pytest.mark.parametrize(
    ("template", "value"),
    [
        ("cross-review", [*_legacy_review(), "--base", "x"]),
        ("cross-review", [*_legacy_review(), plan_runs.POOL_FLAG]),
        ("cross-review", _legacy_review(template="design")),
        ("cross-review", launch_scripts.review_launch("cross-review", BRANCH, "develop", "develop")),
        ("cross-review", ["my-review", "--pr", "5"]),
        ("cross-review", "sh -c"),
        ("cross-review", None),
        ("cross-review", [1]),
        ("impl", _legacy_review(template="impl")),
        ("design-pr-review", _legacy_review(template="design-pr-review")),
    ],
)
def test_legacy_review_matches_only_the_legacy_default(template, value):
    assert launch_scripts.legacy_review(template, value, plan_runs.POOL_FLAG) is None


def test_legacy_refactor_returns_the_branch():
    assert launch_scripts.legacy_refactor(_legacy_refactor()) == BRANCH
    assert launch_scripts.legacy_refactor([*_legacy_refactor(), "--candidates", "/c.md"]) == BRANCH
    local = _legacy_refactor()
    assert launch_scripts.legacy_refactor([*local[:-2], "--local-test"]) == BRANCH


def _with(value: list[str], index: int, word: str) -> list[str]:
    return [*value[:index], word, *value[index + 1 :]]


@pytest.mark.parametrize(
    "value",
    [
        _with(_legacy_refactor(), 3, "sprint/other"),
        _with(_legacy_refactor(), 4, "other"),
        _legacy_refactor()[:-2],
        [*_legacy_refactor()[:-2], "--scope", "a"],
        launch_scripts.refactor_launch(BRANCH, "refs/heads/develop", "develop", "develop", ["--local-test"]),
        ["ndf-refactor"],
        None,
    ],
)
def test_legacy_refactor_matches_only_the_legacy_default(value):
    assert launch_scripts.legacy_refactor(value) is None
