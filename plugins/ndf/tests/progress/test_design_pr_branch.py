"""設計 PR をスプリントブランチと別のブランチから出す（#4912）。

`standard`・`legacy-refactor` の工程から組んだ設計のプランが、head を `design/<スプリントブランチ名>` にした PR を作って読むことを縛る。
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
import sprint_fixture
from git_sandbox import sh

from ndf.core import branch_strategy, route
from ndf.core.route import launch_scripts
from ndf.progress import invoke, issue_values, recover

BRANCH = "sprint/s1"
DESIGN_BRANCH = f"design/{BRANCH}"
# 承認した文書をスプリントブランチへ反映する（設計 PR の head を分ける）モード
SPLIT_MODES = ("standard", "legacy-refactor")
# 設計 PR を作るか、その head へ書き足すプランと、組むときに足す工程の入力
DESIGN_PLANS: dict[str, dict] = {
    "design": {},
    "document-review": {},
    "design-detail": {},
    "implementation-plan": {},
    "document-rebuild": {},
    "design-pr-review": {"design_pr": 12},
    "docs-ci": {"reviewed": {"repo": "o/r", "pr": 12, "head": "a" * 40, "base": "develop"}},
}
PROJECT = {
    "test": {"suites": [{"name": "pytest", "command": "pytest -q"}]},
    "ci": {"required_checks": ["pytest"]},
    "workflow": {"launch": {"rebuild": ["ndf-rebuild"]}},
}


@pytest.fixture
def sprint_repo(tmp_path: Path, monkeypatch) -> Path:
    """スプリントブランチに居る作業場所。Issue の本文とマージの方式・設計 PR のマージ先は GitHub から読まない。"""
    repo = sprint_fixture.sprint_repo(tmp_path, PROJECT)
    held = route.params()
    patched = {**held, "worker": replace(held["worker"], default=["ndf-worker"])}
    monkeypatch.setattr(route, "params", lambda: patched)
    monkeypatch.setattr(route, "default_merge_method", lambda repo, base, remote=None, **_: "squash")
    monkeypatch.setattr(issue_values, "issue_text", lambda location, n, repo=None: (f"#{n} の題", f"#{n} の本文"))
    sprint_fixture.with_github_remote(repo)
    sprint_fixture.with_design_pr_base(monkeypatch)
    return repo


def _steps(repo: Path, work: Path, name: str, mode: str, **inputs) -> dict[str, dict]:
    """工程から `name` のプランを組み、ステップの id → ステップを返す。"""
    held = {"worktree": str(repo), "issues": [4912], "run": "5d1c9e0a44b7", "mode": mode, **inputs}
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


def _pushed(step: dict) -> list[str]:
    """`push-design` が送るブランチ（`sh -c <本文> <リモート> <ブランチ>...`）。"""
    assert step["run"][3] == step["probe"][3] == "origin" and step["run"][4:] == step["probe"][4:]
    return step["run"][4:]


@pytest.mark.parametrize("mode", SPLIT_MODES)
@pytest.mark.parametrize("name", DESIGN_PLANS)
def test_every_design_plan_pushes_to_both_branches(sprint_repo, tmp_path, name, mode):
    steps = _steps(sprint_repo, tmp_path / "work", name, mode, **DESIGN_PLANS[name])
    pushes = [s for i, s in steps.items() if i in ("push", "push-reviewed")]
    assert len(pushes) == (2 if name == "design" else 1)
    assert all(_pushed(s) == [BRANCH, DESIGN_BRANCH] for s in pushes)


@pytest.mark.parametrize(("mode", "head"), [*((m, DESIGN_BRANCH) for m in SPLIT_MODES), *((m, BRANCH) for m in ("light", "documentation"))])
def test_the_design_plan_reads_the_pr_by_its_head_branch(sprint_repo, tmp_path, mode, head):
    """PR を作る・読むステップは PR の head のブランチを使う。範囲の外のモードでは作業場所のブランチのまま。"""
    steps = _steps(sprint_repo, tmp_path / "work", "design", mode)
    assert {_arg0(steps[i]["run"]) for i in ("pr", "head-check", "conflict-check")} == {head}
    assert all(steps[i]["run"][4] == head for i in ("ci-before-review", "ci"))
    assert _pushed(steps["push"]) == list(dict.fromkeys([BRANCH, head]))


@pytest.mark.parametrize("name", ["design", "document-review", "design-pr-review"])
@pytest.mark.parametrize(("mode", "head"), [*((m, DESIGN_BRANCH) for m in SPLIT_MODES), ("light", BRANCH)])
def test_the_review_is_told_the_head_branch_only_when_it_differs(sprint_repo, tmp_path, name, mode, head):
    review = _steps(sprint_repo, tmp_path / "work", name, mode, **DESIGN_PLANS[name])["review"]["run"]
    assert _arg0(review) == ("12" if name == "design-pr-review" else head)
    flag = launch_scripts.REVIEW_BRANCH_FLAG
    assert review[review.index(flag) + 1] == head if head != BRANCH else flag not in review
    # 止まった後の案内は、既定の起動かをこの並びから見分ける
    end = review.index("--follow-base") if "--follow-base" in review else review.index("--findings") if "--findings" in review else None
    assert recover.is_default_review(name, review[:end])


@pytest.mark.parametrize("name", ["impl", "fix"])
def test_the_implementation_pr_keeps_the_branch_of_the_worktree(sprint_repo, tmp_path, name):
    """`standard` でも、実装の PR は作業場所のブランチから出す。"""
    pr = _steps(sprint_repo, tmp_path / "work", name, "standard", branch="unit/u1")["pr"]
    assert _arg0(pr["run"]) == "unit/u1"


def test_a_plan_rendered_alone_uses_the_branch_unless_the_head_is_given(sprint_repo):
    t = route.templates()["design"]
    got = route.derived_locally(t, {"branch": "topic"}, sprint_repo)
    assert (got["pr_branch"], got["push_branches"]) == ("topic", ["topic"])
    given = {"branch": "topic", "pr_branch": branch_strategy.design_pr_branch("topic")}
    got = route.derived_locally(t, given, sprint_repo)
    assert (got["pr_branch"], got["push_branches"]) == ("design/topic", ["topic", "design/topic"])


# --- push を本物の git で流す ---------------------------------------------------------------


@pytest.fixture
def remote(sprint_repo, tmp_path) -> Path:
    """スプリントブランチの最初のコミットと、取得に使う裸のリモート origin。"""
    bare = tmp_path / "origin.git"
    sh(tmp_path, "init", "-q", "--bare", str(bare))
    sh(sprint_repo, "remote", "set-url", "origin", str(bare))
    sh(sprint_repo, "commit", "-q", "--allow-empty", "-m", "初め", identity=True)
    return bare


def _push_step(repo: Path, branches: list[str]) -> dict:
    t = route.templates()["implementation-plan"]
    values = {"repo": str(repo), "worktree": str(repo), "branch": BRANCH, "remote": "origin", "push_branches": branches}
    return next(s for s in route.render(t, values)["steps"] if s["id"] == "push")


def _code(argv: list[str], repo: Path) -> int:
    return subprocess.run(argv, cwd=repo, capture_output=True, check=False).returncode


def _tips(bare: Path) -> dict[str, str]:
    rows = sh(bare, "for-each-ref", "--format=%(refname:lstrip=2) %(objectname)", "refs/heads").splitlines()
    return dict(row.split() for row in rows)


def test_the_push_sends_one_commit_to_both_branches_and_the_sprint_branch_outlives_the_merge(sprint_repo, remote):
    step, head = _push_step(sprint_repo, [BRANCH, DESIGN_BRANCH]), sh(sprint_repo, "rev-parse", "HEAD", strip=True)
    assert _code(step["probe"], sprint_repo) == 1
    assert _code(step["run"], sprint_repo) == 0
    assert _tips(remote) == {BRANCH: head, DESIGN_BRANCH: head} and _code(step["probe"], sprint_repo) == 0
    # マージした PR の head のブランチを自動で消す設定（受け入れ条件 4）
    sh(remote, "update-ref", "-d", f"refs/heads/{DESIGN_BRANCH}")
    assert _tips(remote) == {BRANCH: head} and _code(step["probe"], sprint_repo) == 1


def test_a_branch_that_moved_ahead_rejects_the_whole_push(sprint_repo, remote):
    """片方だけが先へ進んでいれば、どちらも動かさずに push_rejected（終了コード 1）にする。"""
    step = _push_step(sprint_repo, [BRANCH, DESIGN_BRANCH])
    assert _code(step["run"], sprint_repo) == 0
    old = _tips(remote)[BRANCH]
    theirs = sh(sprint_repo, "commit-tree", "-p", "HEAD", "-m", "別のバージョン", "HEAD^{tree}", identity=True, strip=True)
    sh(sprint_repo, "push", "-q", "origin", f"{theirs}:refs/heads/{DESIGN_BRANCH}")
    sh(sprint_repo, "commit", "-q", "--allow-empty", "-m", "手元", identity=True)
    assert _code(step["probe"], sprint_repo) == 1
    assert _code(step["run"], sprint_repo) == 1 and step["exit_cause"]["1"] == "push_rejected"
    assert _tips(remote) == {BRANCH: old, DESIGN_BRANCH: theirs}


def test_one_branch_is_pushed_without_the_atomic_option(sprint_repo, remote):
    """範囲の外のモードの push は、`--atomic` を受けないリモートにも今までどおり送れる。"""
    sh(remote, "config", "receive.advertiseAtomic", "false")
    assert _code(_push_step(sprint_repo, [BRANCH, DESIGN_BRANCH])["run"], sprint_repo) != 0
    assert _code(_push_step(sprint_repo, [BRANCH])["run"], sprint_repo) == 0
    assert list(_tips(remote)) == [BRANCH]
