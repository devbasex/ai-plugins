"""設計 PR をスプリントブランチと別のブランチから出す（#4912）。

`standard`・`legacy-refactor` の工程から組んだ設計のプランが、head を `design/<スプリントブランチ名>` にした PR を作って読むことを縛る。
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import git_sandbox
import pytest
import sprint_fixture

from ndf.adapters.git import Git
from ndf.core import branch_strategy, route
from ndf.core.route import launch_scripts
from ndf.domains.docrebuild import gate
from ndf.progress import definition, folding, invoke, issue_values, recover, run_view, stages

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
    """`push-design` が送り、届いたかを確かめるブランチ（`sh -c <本文> <リモート> <git ref>...`）。"""
    assert step["run"][3] == step["probe"][3] == "origin"
    assert step["run"][4:] == [f"HEAD:{ref}" for ref in step["probe"][4:]]
    return [ref.removeprefix("refs/heads/") for ref in step["probe"][4:]]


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


@pytest.mark.parametrize("branches", [[], [""]])
def test_a_push_without_a_branch_is_refused_when_the_plan_is_made(sprint_repo, branches):
    """空のまま流すと、git の既定の push 先へ送るか、送らずに済んだとみなす。"""
    values = {"repo": str(sprint_repo), "worktree": str(sprint_repo), "branch": BRANCH, "remote": "origin", "push_branches": branches}
    with pytest.raises(route.RouteError, match="push_branches"):
        route.render(route.templates()["implementation-plan"], values)


def test_braces_in_a_branch_name_are_not_read_as_a_placeholder(sprint_repo):
    """git が受けるブランチ名の波括弧を、差し込みとしてもう一度読まない。"""
    values = {"repo": str(sprint_repo), "worktree": str(sprint_repo), "branch": BRANCH, "remote": "origin"}
    names = ["feature/{{branch}}", "feature/{{topic}}"]
    plan = route.render(route.templates()["implementation-plan"], {**values, "push_branches": names})
    assert _pushed(next(s for s in plan["steps"] if s["id"] == "push")) == names


# --- 承認の前の確認が読む PR と、直しを送る先（決定 6・7） ------------------------------------------------------

DESIGN_PR = 12


def _reading_argv(gate_name: str, inputs: dict, *given: str) -> list[str]:
    """工程「ドキュメントレビュー」の読み手役のステップが打つ argv（保存先と結果ファイルの後ろに足した分）。"""
    stage = definition.load_definition("standard").stage("ドキュメントレビュー")
    step = replace(next(s for s in stage.steps if s.kind == stages.READING_KIND), gate=gate_name)
    argv = ["ndf", "document-rebuild", "gate", "--gate", gate_name, *given]
    view = run_view.View("m", 0, definition.load_definition("standard"), {"context": {}}, [])
    call = invoke.StageRun(invoke.SCRIPT, "ndf", inputs, (), "none", step.id, {"argv": argv})
    got = folding.reading_run(view, stage, step, call, Path("/w")).args["argv"]
    assert got[: len(argv) + 4] == [*argv, "--state-dir", "/w", "--out", f"/w/{stages.READING_OUT}"]
    return got[len(argv) + 4 :]


@pytest.mark.parametrize(
    ("gate_name", "inputs", "given", "added"),
    [
        ("design", {"design_pr": DESIGN_PR}, [], ["--pr", "12"]),
        ("design", {"design_pr": DESIGN_PR}, ["--pr", "7"], []),
        ("design", {"design_pr": DESIGN_PR}, ["--pr=7"], []),
        ("design", {"design_pr": "12"}, [], []),
        ("design", {}, [], []),
        ("release", {"design_pr": DESIGN_PR}, [], []),
    ],
    ids=["設計", "指定あり", "= での指定あり", "整数でない", "design_pr が無い", "リリース"],
)
def test_the_design_reading_is_told_the_design_pr_of_the_stage(gate_name, inputs, given, added):
    assert _reading_argv(gate_name, inputs, *given) == added


class _Hub:
    """スプリントブランチを head にする別の PR #99 と、設計 PR #12 が開いているリポジトリ。"""

    repo = "o/r"

    def __init__(self, tips: dict[str, str] | None = None) -> None:
        self.tips = tips if tips is not None else {}

    def repository(self, query: str, variables: dict | None = None) -> dict:
        def node(number: int, head: str) -> dict:
            return {
                "number": number, "url": f"https://github.com/o/r/pull/{number}", "title": "題", "body": "", "headRefOid": self.tips.get(head, "a" * 40),
                "headRefName": head, "baseRefName": "develop", "changedFiles": 1, "additions": 1, "deletions": 0,
                "commits": {"totalCount": 1}, "comments": {"nodes": []},
            }  # fmt: skip

        found = node(DESIGN_PR, DESIGN_BRANCH) if f"number: {DESIGN_PR})" in query else {"nodes": [node(99, BRANCH)]}
        if f'beside: ref(qualifiedName: "refs/heads/{BRANCH}")' not in query:
            return {"found": found}
        return {"found": found, "beside": {"target": {"oid": self.tips[BRANCH]}} if BRANCH in self.tips else None}


def _gate_run(repo: Path, pr: int | None = DESIGN_PR, inputs: dict | None = None, g=None, tips: dict[str, str] | None = None) -> gate.Run:
    """作業場所 `repo` で打った `ndf document-rebuild gate --gate design` の、PR を固定した後の文脈。"""
    held = {"branch": BRANCH, "design_pr": DESIGN_PR} if inputs is None else inputs
    args = gate.GateArgs("design", pr, None, None, False, repo / "state", repo, held)
    g = Git(repo) if g is None else g
    run = gate.Run(args, g, _Hub(tips), lambda number, cwd: {"status": "ok"}, repo="o/r", remote="origin")  # type: ignore[arg-type]
    gate.fix_head(run)
    return run


@pytest.fixture
def pushed_repo(tmp_path: Path, monkeypatch) -> Path:
    """スプリントブランチと設計 PR のブランチをリモートへ送った後、手元に直しのコミットが 1 つある作業場所。"""
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    repo = sprint_fixture.sprint_repo(tmp_path, PROJECT)
    sprint_fixture.with_remote(repo)
    git_sandbox.sh(repo, "add", "-A")
    git_sandbox.sh(repo, "commit", "-q", "-m", "設計")
    git_sandbox.sh(repo, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}", f"HEAD:refs/heads/{DESIGN_BRANCH}")
    git_sandbox.sh(repo, "commit", "-q", "--allow-empty", "-m", "直し")
    return repo


def _tips(repo: Path) -> dict[str, str]:
    """リモートのブランチ → コミット。"""
    rows = git_sandbox.sh(repo, "ls-remote", "--heads", "origin").splitlines()
    return {ref.removeprefix("refs/heads/"): sha for sha, ref in (row.split("\t") for row in rows)}


def test_the_reading_sees_the_design_pr_even_if_the_sprint_branch_has_another_pr(pushed_repo):
    assert _gate_run(pushed_repo).pr.number == DESIGN_PR
    assert _gate_run(pushed_repo, pr=None).pr.number == 99


def test_the_fix_of_the_reading_reaches_both_branches(pushed_repo):
    run = _gate_run(pushed_repo)
    assert gate._push_refs(run) == [DESIGN_BRANCH, BRANCH]
    gate._push_head(run)
    head = git_sandbox.sh(pushed_repo, "rev-parse", "HEAD", strip=True)
    assert _tips(pushed_repo) == {BRANCH: head, DESIGN_BRANCH: head}
    # 後に続く設計のプランの最後の push は、届いていると分かって打たない
    values = {"repo": str(pushed_repo), "worktree": str(pushed_repo), "branch": BRANCH, "remote": "origin"}
    plan = route.render(route.templates()["implementation-plan"], {**values, "push_branches": [BRANCH, DESIGN_BRANCH]})
    probe = next(s for s in plan["steps"] if s["id"] == "push")["probe"]
    assert subprocess.run(probe, cwd=pushed_repo, check=False).returncode == 0


def test_a_rejected_fix_moves_neither_branch(pushed_repo):
    """スプリントブランチだけが先へ進んでいても、設計 PR のブランチだけを進めない。"""
    git_sandbox.sh(pushed_repo, "switch", "-q", "--detach", "HEAD~1")
    git_sandbox.sh(pushed_repo, "commit", "-q", "--allow-empty", "-m", "別の人")
    git_sandbox.sh(pushed_repo, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    git_sandbox.sh(pushed_repo, "switch", "-q", BRANCH)
    before = _tips(pushed_repo)
    with pytest.raises(gate.Precondition, match="push できない"):
        gate._push_head(_gate_run(pushed_repo))
    assert _tips(pushed_repo) == before


@pytest.mark.parametrize("design_moved", [False, True], ids=["どちらにも未着", "設計 PR だけ先へ進んだ"])
def test_resuming_sends_only_the_recorded_fix_to_the_branches_without_it(pushed_repo, monkeypatch, design_moved):
    """再レビュー待ちからの再開は、記録した修正だけを未着のブランチへ送る。後で積まれた手元のコミットは送らない。"""
    fix = git_sandbox.sh(pushed_repo, "rev-parse", "HEAD", strip=True)
    git_sandbox.sh(pushed_repo, "commit", "-q", "--allow-empty", "-m", "利用者の別の変更")
    if design_moved:
        git_sandbox.sh(pushed_repo, "push", "-q", "origin", f"HEAD:refs/heads/{DESIGN_BRANCH}")
    design = _tips(pushed_repo)[DESIGN_BRANCH]
    row = {"kind": "review_pending", "repo": "o/r", "check": "c0", "branch": DESIGN_BRANCH, "commit": fix, "docs": ["d.md"]}
    monkeypatch.setattr(gate.reading, "doc_rows", lambda: [row])
    got = gate.open_review_again(_gate_run(pushed_repo, tips=_tips(pushed_repo)))
    assert got is not None and got["outputs"]["review_again"]["commit"] == fix
    assert _tips(pushed_repo) == {BRANCH: fix, DESIGN_BRANCH: design if design_moved else fix}


class _ResumeGit:
    """記録した修正 `FIX` が設計 PR に届いている作業場所の git。`local` は手元にあるコミット。プロセスは起動しない。"""

    FIX, AHEAD = "f" * 40, "b" * 40

    def __init__(self, local: set[str]) -> None:
        self.local, self.calls = local, []

    def run(self, *args: str) -> str:
        assert args == ("branch", "--show-current")
        return BRANCH + "\n"

    def commit_or_none(self, ref: str) -> str | None:
        return ref if ref in self.local else None

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        return ancestor == self.FIX and descendant in (self.FIX, self.AHEAD, f"refs/remotes/origin/{BRANCH}")

    def fetch_branch_or_raise(self, remote: str, name: str) -> None:
        self.calls.append(("fetch", remote, name))


@pytest.mark.parametrize(
    ("tip", "calls"),
    [(_ResumeGit.FIX, []), (_ResumeGit.AHEAD, [("fetch", "origin", BRANCH)])],
    ids=["手元にある", "手元に無い"],
)
def test_resuming_fetches_the_sprint_branch_only_when_its_head_is_not_local(tmp_path, monkeypatch, tip, calls):
    """届いているかは PR と一緒に読んだ head で確かめ、そのコミットが手元に無いときだけ取得する。届いていれば送らない。"""
    fix = _ResumeGit.FIX
    row = {"kind": "review_pending", "repo": "o/r", "check": "c0", "branch": DESIGN_BRANCH, "commit": fix, "docs": ["d.md"]}
    monkeypatch.setattr(gate.reading, "doc_rows", lambda: [row])
    g = _ResumeGit({fix})
    got = gate.open_review_again(_gate_run(tmp_path, g=g, tips={DESIGN_BRANCH: fix, BRANCH: tip}))
    assert got is not None and got["outputs"]["review_again"]["commit"] == fix
    assert g.calls == calls


@pytest.mark.parametrize("case", ["工程の入力が無い", "別の PR", "別のブランチの作業場所", "規則と違う head", "detached HEAD"])
def test_the_fix_goes_only_to_the_pr_outside_the_split_stage(pushed_repo, case):
    run = _gate_run(pushed_repo, inputs={} if case == "工程の入力が無い" else None)
    if case == "別の PR":
        run.view = run.pr._replace(number=99)
    elif case == "別のブランチの作業場所":
        git_sandbox.sh(pushed_repo, "switch", "-q", "-c", "topic")
    elif case == "規則と違う head":
        run.view = run.pr._replace(head_ref="design/other")
    elif case == "detached HEAD":
        git_sandbox.sh(pushed_repo, "switch", "-q", "--detach")
    before = _tips(pushed_repo)
    assert gate._push_refs(run) == [run.pr.head_ref]
    gate._push_head(run)
    assert _tips(pushed_repo) == {**before, run.pr.head_ref: git_sandbox.sh(pushed_repo, "rev-parse", "HEAD", strip=True)}
