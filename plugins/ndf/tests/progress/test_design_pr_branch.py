"""設計 PR をスプリントブランチと別のブランチから出す（#4912）。

`standard`・`legacy-refactor` の工程から組んだ設計のプランが、head を `design/<スプリントブランチ名>` にした PR を作って読むことを縛る。
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
import sprint_fixture

from ndf.core import route
from ndf.progress import invoke, issue_values

BRANCH = "sprint/s1"
DESIGN_BRANCH = f"design/{BRANCH}"
# 承認した文書をスプリントブランチへ反映する（設計 PR の head を分ける）モード
SPLIT_MODES = ("standard", "legacy-refactor")
PROJECT = {
    "test": {"suites": [{"name": "pytest", "command": "pytest -q"}]},
    "ci": {"required_checks": ["pytest"]},
    "workflow": {"launch": {"rebuild": ["ndf-rebuild"]}},
}


@pytest.fixture
def sprint_repo(tmp_path: Path, monkeypatch) -> Path:
    """スプリントブランチに居る作業場所。課題の本文とマージの方式・設計 PR のマージ先は GitHub から読まない。"""
    repo = sprint_fixture.sprint_repo(tmp_path, PROJECT)
    held = route.params()
    patched = {**held, "worker": replace(held["worker"], default=["ndf-worker"])}
    monkeypatch.setattr(route, "params", lambda: patched)
    monkeypatch.setattr(route, "default_merge_method", lambda repo, base, remote=None, **_: "squash")
    monkeypatch.setattr(issue_values, "issue_text", lambda location, n, repo=None: (f"#{n} の題", f"#{n} の本文"))
    sprint_fixture.with_github_remote(repo)
    sprint_fixture.with_design_pr_base(monkeypatch)
    return repo


def _steps(repo: Path, work: Path, name: str, mode: str | None, **inputs) -> dict[str, dict]:
    """工程から `name` のプランを組み、ステップの id → ステップを返す。"""
    held = {"worktree": str(repo), "issues": [4912], "run": "5d1c9e0a44b7", **({} if mode is None else {"mode": mode}), **inputs}
    run = invoke.StageRun(invoke.PLAN, name, held, (), "none", name, gated=True)
    plan = json.loads(invoke.plan_path(run, work, repo).read_text(encoding="utf-8"))
    return {s["id"]: s for s in plan["steps"]}


def _arg0(argv: list[str]) -> str:
    """`sh -c <本文> <$0> ...` の `$0`。"""
    return argv[argv.index("-c") + 2]


@pytest.mark.parametrize("mode", SPLIT_MODES)
def test_the_design_pr_is_made_from_its_own_branch(sprint_repo, tmp_path, mode):
    pr = _steps(sprint_repo, tmp_path / "work", "design", mode)["pr"]
    assert '--head "$0"' in pr["run"][pr["run"].index("-c") + 1]
    assert _arg0(pr["run"]) == _arg0(pr["probe"]) == DESIGN_BRANCH != BRANCH
