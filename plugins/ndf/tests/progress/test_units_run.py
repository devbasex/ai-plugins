"""工程「実装」を実装計画のレビューの単位ごとに流す処理（#4369）の、単位を順に流す部分（`run_stage`）のテスト。

git は手元の作業場所と裸のリモートで本物を打つ。プランの実行（`Ports.call_plan`）とコマンド（`ndf worktree create`・
`ndf ci merge`）は偽にする。偽の `impl` は単位の作業場所にコミットを足し、回の保存先へ実行の記録・PR の番号・レビューした
HEAD を書く。偽のマージは単位のブランチをリモートのスプリントブランチへ fast-forward で送り、マージ済みの PR として残す。
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
import sprint_fixture

from ndf.adapters import git, github, github_pulls
from ndf.contracts import result
from ndf.core import durable
from ndf.core.route import launch_scripts
from ndf.core.plan import files as plan_files
from ndf.core.plan import inputs_decide as inputs
from ndf.core.plan import review_units_decide
from ndf.core.plan import runner as plan_runner
from ndf.core.plan.review_units_decide import unit_key
from ndf.core.requirements_decide import Doc, parse_doc
from ndf.domains.loop import acceptance_decide as acc
from ndf.progress import definition, invoke, issue_values, plan_runs, units_conflict, units_flow, units_invoke, units_queue
from ndf.progress.plan_runs import StageResult, StageRun

BRANCH = "sprint/s1"
RUN = "5d1c9e0a44b7"
PROJECT = {"ci": {"required_checks": ["pytest"]}}
PLAN = "issues/3/plan.md"
PLAN_WITH_UNITS = """# 3: 実装計画

## タスク分解

### Task 1: 読む

### Task 2: 書く

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 |
| --- | --- | --- |
| 読み手 | Task 1 | 1 |
| 書き手 | Task 2 | 2 |
"""
BODIES = {3: "## 受け入れ条件\n\n- [ ] 1. 読める\n- [ ] 2. 書ける\n", 4: "## 受け入れ条件\n\n- [ ] 1. 動く\n"}


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)
    return done.stdout.strip()


class _Hub:
    states: dict = {}  # PR の番号 → `pulls` が返す PR（テストが差し替える）

    def __init__(self, repo, api):
        self.repo = repo

    def pulls(self, numbers, spare=(), *, rest_fallback=True):
        assert rest_fallback is False, "キューの状態は REST へ読み替えない"
        return {n: self.states.get(n) for n in numbers}

    def nodes(self, numbers, node, fields, batch="github.graphql-batch"):
        return {n: {"body": BODIES[n]} for n in numbers}


class World:
    """スプリントの作業場所・リモートと、偽のプランとコマンドの記録。`fail` は単位の名前 → `impl` が返す止まった結果、
    `merge` はマージが返す結果の並び（先頭から使い、尽きれば ok）、`merged` はマージ済みと読む head → PR（偽のマージが足す）。"""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.sprint = sprint_fixture.sprint_repo(tmp_path, PROJECT)
        for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
            _git(self.sprint, "config", key, value)
        _git(self.sprint, "commit", "-q", "--allow-empty", "-m", "start")
        self.remote = tmp_path / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.remote)], check=True)
        _git(self.sprint, "remote", "add", "origin", str(self.remote))
        (self.sprint / PLAN).parent.mkdir(parents=True, exist_ok=True)
        (self.sprint / PLAN).write_text(PLAN_WITH_UNITS, encoding="utf-8")
        _git(self.sprint, "add", "issues")
        _git(self.sprint, "commit", "-q", "-m", "plan")
        self.work = tmp_path / "w"
        self.runs: list[tuple[StageRun, Path]] = []
        self.commands: list[list[str]] = []
        self.fail: dict[str, dict] = {}
        self.merge: list[dict] = []
        self.merged: dict[str, github_pulls.MergedPull] = {}
        self.lookups: list[list[str]] = []
        self.answer_sha = True
        # 既定は Issue の本文から条件を数える legacy-refactor（要求仕様書を読む経路は mode を変えて試す。#4735）
        self.mode = "legacy-refactor"
        self.now = 1000.0
        self.slept: list[float] = []
        self.on_sleep = None  # 眠りの間に GitHub で起きること

    def stage_run(self) -> StageRun:
        stage = definition.load_definition("standard").stage("実装")
        context = {"issues": [3, 4], "worktree": str(self.sprint), "mode": self.mode, "branch": BRANCH, "run": RUN}
        return invoke.stage_run(stage, stage.steps[0], invoke.resolve_inputs(stage, context))

    def ports(self) -> units_invoke.Ports:
        return units_invoke.Ports(self.call_plan, self.command, clock=lambda: self.now, sleep=self.sleep)

    def sleep(self, seconds: float) -> None:
        """本物の時間を待たず、偽の時計を進める。"""
        self.slept.append(seconds)
        self.now += seconds
        if self.on_sleep is not None:
            self.on_sleep()

    def call_plan(self, run: StageRun, round_dir: Path) -> StageResult:
        self.runs.append((run, round_dir))
        if run.name == "pr":
            return StageResult(result.result("plan", result.OK, "PR を開いた"), {})
        name = run.overrides["branch"]
        worktree = Path(run.inputs["worktree"])
        (worktree / f"{len(self.runs)}.txt").write_text(name, encoding="utf-8")
        _git(worktree, "add", ".")
        _git(worktree, "commit", "-q", "-m", f"実装 {name}")
        unit = next((u for u, b in self.unit_names().items() if b == name), "")
        done = self.fail[unit] if unit in self.fail else result.result("plan", result.OK, "通った")
        plan_files.write_json(round_dir / plan_runner.RUN_FILE, {"key": f"k{len(self.runs)}", "name": f"impl-{name}"})
        plan_files.write_json(plan_runner.result_path(round_dir, durable.run_name(f"k{len(self.runs)}")), done)
        (round_dir / "pr-number").write_text(f"{100 + len(self.runs)}\n", encoding="utf-8")
        if done["status"] == result.OK:
            (round_dir / "reviewed-head").write_text(_git(worktree, "rev-parse", "HEAD") + "\n", encoding="utf-8")
        return StageResult(done, {})

    def command(self, argv: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        words = argv[argv.index("worktree") :] if "worktree" in argv else argv[argv.index("ci") :]
        self.commands.append(words)
        if words[:2] == ["worktree", "create"]:
            return self._create(words[2], cwd)
        flag = _flags(words)
        out = self.merge.pop(0) if self.merge else None
        if out is None:
            landed = self.land(cwd, flag["--branch"], int(flag["--pr"]))
            row = {"kind": "pr", "number": landed.number, **({"merge_sha": landed.merge_sha} if self.answer_sha else {})}
            out = result.result("ci", result.OK, "マージした", items=[row], metrics={"merge": "merged"})
        return subprocess.CompletedProcess(argv, 0, json.dumps(out) + "\n", "")

    def land(self, worktree: Path, branch: str, number: int) -> github_pulls.MergedPull:
        """単位の作業場所の HEAD をリモートのスプリントブランチへ送り、マージ済みの PR として残す（GitHub のマージの代わり）。"""
        _git(worktree, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
        self.merged[branch] = github_pulls.MergedPull(number, _git(worktree, "rev-parse", "HEAD"))
        return self.merged[branch]

    def lookup(self, hub, heads, base) -> dict[str, github_pulls.MergedPull]:
        """GitHub のマージ済みの PR の照会の代わり。照会した head の並びを `lookups` に残す。"""
        self.lookups.append(list(heads))
        return {h: m for h, m in self.merged.items() if h in set(heads)}

    def _create(self, branch: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        path = self.tmp / "wt" / branch
        if _git(cwd, "branch", "--list", branch):
            _git(cwd, "worktree", "add", "-q", str(path), branch)
        elif _git(cwd, "branch", "-r", "--list", f"origin/{branch}"):
            _git(cwd, "worktree", "add", "-q", "-b", branch, str(path), f"origin/{branch}")
        else:
            _git(cwd, "worktree", "add", "-q", "-b", branch, str(path), f"origin/{BRANCH}")
        out = result.result("worktree", result.OK, "作った", outputs={"worktree": str(path), "branch": branch})
        return subprocess.CompletedProcess([], 0, json.dumps(out) + "\n", "")

    def unit_names(self) -> dict[str, str]:
        units = [("読み手", 3), ("書き手", 3), ("issue-4", 4)]
        return {n: units_invoke.unit_branch(BRANCH, _unit(n, i)) for n, i in units}

    def impl_runs(self) -> list[tuple[StageRun, Path]]:
        return [(r, d) for r, d in self.runs if r.name == "impl"]

    def run(self) -> StageResult | None:
        return units_invoke.run_stage(self.stage_run(), self.work, self.sprint, self.ports())


def _flags(words: list[str]) -> dict[str, str]:
    """`ndf ci merge` の引数の旗 → 値（`--旗=値` の形も分ける）。"""
    pairs = [w.split("=", 1) for w in words[2:] if "=" in w and w.startswith("--")]
    rest = [w for w in words[2:] if not ("=" in w and w.startswith("--"))]
    return {**dict(zip(rest[::2], rest[1::2])), **dict(pairs)}


def _unit(name: str, issue: int):
    from ndf.core.plan.review_units_decide import Unit

    return Unit(name, issue, PLAN, (), (), False)


@pytest.fixture
def world(tmp_path, monkeypatch, request) -> World:
    """`World`。間接の引数（`indirect=True`）で `tmp_path` の下の場所の名前を渡せば、そこに作る（空白を含む場所を試す）。"""
    w = World(tmp_path / request.param if hasattr(request, "param") else tmp_path)
    monkeypatch.setattr(_Hub, "states", {})
    monkeypatch.setattr(git.Git, "remote_repo", lambda self, remote=None: "o/r")
    monkeypatch.setattr(github, "GitHub", _Hub)
    monkeypatch.setattr(github, "client", lambda *a, **k: None)
    monkeypatch.setattr(github_pulls, "merged_pulls", w.lookup)
    monkeypatch.setattr(issue_values, "issue_text", lambda location, n, repo=None: (f"#{n} の題", f"#{n} の本文"))
    return w


def _pull(number: int, *, queued: bool = False, merged: bool = False, state: str = "open", merge_sha: str = "") -> github_pulls.Pull:
    return github_pulls.Pull(number, "closed" if merged else state, merged, "h", "b", BRANCH, "", "clean", "a", "OWNER", merge_sha, queued)


def _stopped_at(step: str, kind: str = "check_failed") -> dict:
    return result.stopped("plan", kind, f"{step} で止まった", items=[{"kind": "plan", "name": "impl-x", "step": step}])


# --- 順に流してマージする（受け入れ条件 1・3・4） -------------------------------------------------------


def test_units_run_in_order_on_their_own_branches_and_each_is_cut_after_the_previous_merge(world):
    got = world.run()

    assert got is not None and got.status == "ok", got.report
    names = world.unit_names()
    impl = world.impl_runs()
    assert [r.overrides["branch"] for r, _ in impl] == [names["読み手"], names["書き手"], names["issue-4"]]
    first, round_dir = impl[0]
    assert first.overrides["base"] == BRANCH and first.overrides["remote"] == "origin"
    assert first.overrides["acceptance"] == ["--issue", "3", "--criteria", "3:1", "--run", RUN, "--mode", "legacy-refactor"]
    assert first.overrides["required"] == ["pytest"]
    assert first.overrides["title"] == "#3 の題" and first.per_unit is False and "branch" not in first.inputs
    steps = [s["id"] for s in first.template.plan["steps"]]
    assert "done-check" not in steps
    assert next(s for s in first.template.plan["steps"] if s["id"] == "ci")["run"][-2:] == ["--repo", "o/r"]
    assert first.overrides["review"][:5] == ["sh", "-c", launch_scripts.UNIT_REVIEW, "o/r", "{state_dir}"]
    assert first.env_extra == {"GH_REPO": "o/r", "NDF_UNIT_FILE": first.overrides["unit_file"]}
    assert "Task 1" in Path(first.overrides["unit_file"]).read_text(encoding="utf-8") and round_dir.name == "1"
    # 補った単位は単位の指示を持たず、課題の全条件を確かめる
    last = impl[2][0]
    assert last.overrides["unit_file"] == "" and "NDF_UNIT_FILE" not in last.env_extra
    assert last.overrides["acceptance"] == ["--issue", "4", "--run", RUN, "--mode", "legacy-refactor"]
    # 次の単位の作業場所は、前の単位をマージした後のスプリントブランチから切られる
    second = Path(impl[1][0].inputs["worktree"])
    assert _git(second, "merge-base", "--is-ancestor", names["読み手"], "HEAD") == ""
    merges = [c for c in world.commands if c[:2] == ["ci", "merge"]]
    assert [m[m.index("--branch") + 1] for m in merges] == list(names.values())
    flags = _flags(merges[0])
    assert flags == {"--repo": "o/r", "--pr": "101", "--branch": names["読み手"], "--base": BRANCH,
                     "--reviewed": (round_dir / "reviewed-head").read_text().strip()}  # fmt: skip
    assert [i["status"] for i in got.report["items"]] == ["merged"] * 3 and got.report["metrics"]["unit_ci"]["base"] == BRANCH
    # スプリントの PR は最後に 1 回、push のステップなしで開く
    pr, pr_dir = world.runs[-1]
    assert pr.name == "pr" and pr_dir == world.work / units_invoke.SPRINT_PR_DIR
    assert {"push", "fix-push"}.isdisjoint(s["id"] for s in pr.template.plan["steps"]) and pr.env_extra == {"GH_REPO": "o/r"}
    assert _git(world.sprint, "rev-parse", "HEAD") == _git(world.sprint, "rev-parse", f"origin/{BRANCH}")


def test_each_unit_plan_is_recorded_as_launched_before_it_runs(world):
    """#3702 の決定 12: 実装のプランの確かめが照らす起動の記録を、単位を起動する前に残す。"""
    launched: list[tuple] = []

    def record(branch, base, *, issues, unit_file):
        launched.append((branch, base, issues[0], None if unit_file is None else str(unit_file), len(world.impl_runs())))

    plain = world.stage_run

    def with_sprint():
        return replace(plain(), sprint=plan_runs.SprintPlan(launched=record))

    world.stage_run = with_sprint
    got = world.run()

    assert got is not None and got.status == "ok", got.report
    runs = [r for r, _ in world.impl_runs()]
    assert [x[:4] for x in launched] == [
        (r.overrides["branch"], BRANCH, int(r.overrides["issue"]), r.overrides["unit_file"] or None) for r in runs
    ]
    assert [x[4] for x in launched] == [0, 1, 2]


def test_the_ci_steps_are_dropped_when_the_unit_waits_for_no_checks(world):
    (world.sprint / ".ndf" / "project.json").write_text(
        json.dumps({**json.loads((world.sprint / ".ndf" / "project.json").read_text()), "ci": {"required_checks": []}}), encoding="utf-8"
    )

    assert world.run().status == "ok"

    first = world.impl_runs()[0][0]
    assert "required" not in first.overrides
    assert set(units_invoke.CI_STEPS).isdisjoint(s["id"] for s in first.template.plan["steps"])


def test_the_implement_stage_flows_by_unit_and_records_gathered_after_it():
    stage = definition.load_definition("standard").stage("実装")

    assert stage.per_unit and "branch" in stage.optional_inputs
    assert [s.id for s in stage.steps] == ["implement", "gathered"]


# --- 止まる（受け入れ条件 4・5） ---------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["incomplete", "test_failed"])
def test_a_failing_unit_stops_the_stage_before_the_later_units_and_names_the_unit(world, kind):
    world.fail["書き手"] = _stopped_at("resolved", kind)

    got = world.run()

    assert got.status == "stopped" and got.cause["kind"] == kind
    assert "単位 書き手（課題 #3、PR #102）" in got.cause["detail"] and "resolved で止まった" in got.cause["detail"]
    assert [r.overrides["branch"] for r, _ in world.impl_runs()] == list(world.unit_names().values())[:2]
    assert len([c for c in world.commands if c[:2] == ["ci", "merge"]]) == 1
    assert all(r.name != "pr" for r, _ in world.runs)
    assert [(i["name"], i["status"]) for i in got.report["items"]] == [("読み手", "merged"), ("書き手", "stopped")]
    stopped_head = world.impl_runs()[1][1] / units_flow.STOPPED_HEAD_FILE
    assert stopped_head.read_text().strip() == _git(Path(world.impl_runs()[1][0].inputs["worktree"]), "rev-parse", "HEAD")


def test_a_unit_that_cannot_be_merged_stops_and_keeps_the_kind_of_the_merge(world):
    world.merge = [result.stopped("ci", "refused", "断った", retry_after=30)]

    got = world.run()

    assert got.status == "stopped" and got.cause["kind"] == "refused" and got.cause["retry_after"] == 30
    assert "単位 読み手" in got.cause["detail"] and "PR #101 をマージできない" in got.cause["detail"]
    assert json.loads((world.impl_runs()[0][1] / units_flow.MERGE_FILE).read_text()) == {"kind": "refused"}
    assert len(world.impl_runs()) == 1


def test_a_unit_without_the_reviewed_head_is_not_merged(world):
    original = world.call_plan

    def without_reviewed(run: StageRun, round_dir: Path) -> StageResult:
        got = original(run, round_dir)
        (round_dir / "reviewed-head").unlink(missing_ok=True)
        return got

    world.call_plan = without_reviewed

    got = world.run()

    assert got.status == "stopped" and got.cause["kind"] == "precondition" and "レビューした HEAD" in got.cause["detail"]
    assert [c for c in world.commands if c[:2] == ["ci", "merge"]] == []


def _push_from_elsewhere(world: World, other: Path, message: str) -> None:
    """別の作業場所（`other` に clone）からスプリントブランチへ空のコミットを送る。"""
    if not other.exists():
        subprocess.run(["git", "clone", "-q", "-b", BRANCH, str(world.remote), str(other)], check=True)
    _git(other, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", message)
    _git(other, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")


def _after_the_last_merge(world: World, monkeypatch, then) -> None:
    """最後の単位のマージの直後に `then()` を流す。"""
    original = units_invoke.merge_unit

    def merge_then(ctx, branch, worktree, round_dir, ports):
        done = original(ctx, branch, worktree, round_dir, ports)
        if branch == world.unit_names()["issue-4"]:
            then()
        return done

    monkeypatch.setattr(units_invoke, "merge_unit", merge_then)


@pytest.mark.parametrize("remote_moves", [False, True])
def test_local_only_commits_stop_without_a_command_to_send_them(world, monkeypatch, tmp_path, remote_moves):
    def local_commit() -> None:
        if remote_moves:
            _push_from_elsewhere(world, tmp_path / "other", "リモートで")
        _git(world.sprint, "merge", "-q", "--ff-only", world.merged[world.unit_names()["issue-4"]].merge_sha)
        _git(world.sprint, "commit", "-q", "--allow-empty", "-m", "レビューを経ていない")

    _after_the_last_merge(world, monkeypatch, local_commit)

    got = world.run()

    tip, head = _git(world.remote, "rev-parse", BRANCH), _git(world.sprint, "rev-parse", "HEAD")
    assert got.status == "stopped" and got.cause["kind"] == "precondition"
    assert f"{tip}..{head}" in got.cause["detail"] and "ndf progress next" in got.cause["detail"]
    # 手元にだけあるコミットは送らせない。未コミットの変更の保全も案内する
    assert "コマンド: " not in got.cause["detail"] and "git stash" in got.cause["detail"]
    assert all(r.name != "pr" for r, _ in world.runs) and [i["status"] for i in got.report["items"]] == ["merged"] * 3


@pytest.mark.parametrize("world", ["空白 を含む"], indirect=True)
def test_after_a_push_from_another_worktree_the_shown_command_lets_the_rerun_open_the_sprint_pr(world, tmp_path, monkeypatch):
    # 空白を含む場所の作業場所でも、停止の理由に出たコマンドをシェルへそのまま貼れば進められる
    _after_the_last_merge(world, monkeypatch, lambda: _push_from_elsewhere(world, tmp_path / "other", "別の作業場所から"))
    got = world.run()

    tip = _git(world.remote, "rev-parse", BRANCH)
    assert got.status == "stopped" and got.cause["kind"] == "precondition"
    command = got.cause["detail"].split("コマンド: ", 1)[1]
    assert command.endswith(f"merge --ff-only {tip}") and all(r.name != "pr" for r, _ in world.runs)
    # 利用者が変更を確かめ、停止の理由が示したコマンドで作業場所を進めてから打ち直す
    subprocess.run(["sh", "-c", command], check=True, capture_output=True)
    world.runs.clear()

    again = world.run()

    assert again.status == "ok", again.report
    assert world.impl_runs() == [] and world.runs[-1][0].name == "pr"


def test_a_sprint_worktree_on_another_branch_is_only_told_to_switch(world, monkeypatch, tmp_path):
    def move_away() -> None:
        _push_from_elsewhere(world, tmp_path / "other", "別の作業場所から")
        _git(world.sprint, "switch", "-q", "-c", "other")

    _after_the_last_merge(world, monkeypatch, move_away)

    got = world.run()

    assert got.status == "stopped" and got.cause["kind"] == "precondition" and "other" in got.cause["detail"]
    # 差分の範囲は示さず、切り替えだけを示す（打ち直しでスプリントブランチの HEAD から取り直す）
    assert got.cause["detail"].split("コマンド: ", 1)[1].endswith(f"switch {BRANCH}") and ".." not in got.cause["detail"]


def test_no_lookup_when_a_known_merge_commit_is_the_remote_head(world):
    original = world.command

    def only_the_last_answers_the_sha(argv, cwd, env):
        world.answer_sha = world.unit_names()["issue-4"] in argv
        return original(argv, cwd, env)

    world.command = only_the_last_answers_the_sha

    assert world.run().status == "ok"

    assert len(world.lookups) == 1  # 開始時の一覧だけ


def test_a_github_failure_on_the_lookup_of_the_last_unit_keeps_the_kind_the_wait_and_every_unit(world, monkeypatch):
    world.answer_sha = False
    first = world.lookup

    def fails_the_second(hub, heads, base):
        if world.lookups:
            raise github.GitHubError("上限に当たった", status=403, retry_after=60, quota="graphql")
        return first(hub, heads, base)

    monkeypatch.setattr(github_pulls, "merged_pulls", fails_the_second)

    got = world.run()

    assert got.status == "stopped" and got.cause["kind"] == "transient" and got.cause["retry_after"] == 60
    assert [i["status"] for i in got.report["items"]] == ["merged"] * 3 and got.report["metrics"]["unit_ci"]["base"] == BRANCH


def test_a_failed_lookup_of_the_last_unit_keeps_every_unit_and_the_ci_settings_in_the_result(world, monkeypatch):
    world.answer_sha = False
    first = world.lookup
    monkeypatch.setattr(github_pulls, "merged_pulls", lambda hub, heads, base: first(hub, heads, base) if not world.lookups else {})

    got = world.run()

    assert got.status == "stopped" and got.cause["kind"] == "precondition" and "GitHub から読めない" in got.cause["detail"]
    assert [i["status"] for i in got.report["items"]] == ["merged"] * 3 and got.report["metrics"]["unit_ci"]["base"] == BRANCH
    assert all(r.name != "pr" for r, _ in world.runs)


# --- 打ち直し（受け入れ条件 6） ---------------------------------------------------------------------


def test_a_rerun_skips_merged_units_and_reviews_the_stopped_unit_again_from_the_lint_before_push(world):
    # HEAD が同じでも、レビューの修正のコミットは静的解析を通っていないことがあるので、push の前の lint から流す
    # （静的解析のステップの無いプランは plan_argv が push へ合わせる。PR 5191 の指摘 r1-3）
    world.fail["書き手"] = _stopped_at("review")
    assert world.run().status == "stopped"
    names = world.unit_names()
    world.fail.clear()
    world.runs.clear()

    got = world.run()

    assert got.status == "ok", got.report
    assert [(i["name"], i["status"], i["pr"]) for i in got.report["items"]][0] == ("読み手", "already_merged", 101)
    again, round_dir = world.impl_runs()[0]
    assert again.overrides["branch"] == names["書き手"] and round_dir.name == "2" and again.start == "lint"


def _merges(world: World, branch: str) -> list[list[str]]:
    return [c for c in world.commands if c[:2] == ["ci", "merge"] and _flags(c)["--branch"] == branch]


def test_a_rerun_after_a_merge_wait_only_merges_again(world):
    world.merge = [result.stopped("ci", "infra_wait", "GitHub を待つ", retry_after=60)]
    assert world.run().status == "stopped"
    world.runs.clear()
    _Hub.states[101] = _pull(101)

    got = world.run()

    assert got.status == "ok", got.report
    assert [r.overrides["branch"] for r, _ in world.impl_runs()] == list(world.unit_names().values())[1:]
    assert json.loads((world.work / "units" / world.unit_names()["読み手"] / "1" / units_flow.MERGE_FILE).read_text())["kind"] == "merged"


def test_a_rerun_after_the_queue_merged_the_last_unit_moves_the_sprint_worktree_and_opens_the_sprint_pr(world):
    names = world.unit_names()
    original = world.command
    pending = {"count": 0}

    def queue_waits_on_the_last(argv, cwd, env):
        words = argv[argv.index("ci") :] if "ci" in argv and "worktree" not in argv else []
        if words[:2] == ["ci", "merge"] and _flags(words)["--branch"] == names["issue-4"]:
            pending["count"] += 1
            pending["cwd"] = cwd
            out = result.stopped("ci", "ci_pending", "マージキューで待つ")
            return subprocess.CompletedProcess(argv, 0, json.dumps(out) + "\n", "")
        return original(argv, cwd, env)

    world.command = queue_waits_on_the_last
    _Hub.states[103] = _pull(103, queued=True)
    got = world.run()
    assert got.status == "stopped" and got.cause["kind"] == "ci_pending", got.report
    # 止まった後に、マージキューが最後の単位の PR をマージした
    world.land(pending["cwd"], names["issue-4"], 103)
    world.runs.clear()

    got = world.run()

    assert got.status == "ok", got.report
    assert [i["status"] for i in got.report["items"]] == ["already_merged"] * 3 and world.impl_runs() == []
    assert world.runs[-1][0].name == "pr" and pending["count"] == 1
    assert _git(world.sprint, "rev-parse", "HEAD") == _git(world.sprint, "rev-parse", f"origin/{BRANCH}")


def test_a_rerun_from_another_branch_stops_before_any_unit(world):
    world.fail["書き手"] = _stopped_at("review")
    assert world.run().status == "stopped"
    _git(world.sprint, "switch", "-q", "-c", "other")
    world.runs.clear()

    # 文脈を組む前の停止は例外で上がり、呼び手（`invoke.plan_failure`）が `stopped` の結果に変える
    with pytest.raises(plan_runs.UnitsStopped) as raised:
        world.run()

    assert raised.value.kind == "precondition" and "other" in raised.value.detail
    assert world.runs == []


# --- マージキューの待ち（#3702 の決定 9） -----------------------------------------------------------


def _queue_first_merge(world: World) -> None:
    world.merge = [result.stopped("ci", "ci_pending", "マージキューへ入れた")]
    _Hub.states[101] = _pull(101, queued=True)


def _queue_merges_the_first(world: World) -> None:
    """キューが読み手の PR をマージする。"""
    if _Hub.states[101].merged:
        return
    worktree = Path(world.impl_runs()[0][0].inputs["worktree"])
    landed = world.land(worktree, world.unit_names()["読み手"], 101)
    _Hub.states[101] = _pull(101, merged=True, merge_sha=landed.merge_sha)


def test_a_unit_waiting_in_the_queue_is_read_until_merged_and_then_the_later_unit_starts(world):
    _queue_first_merge(world)
    world.on_sleep = lambda: _queue_merges_the_first(world)

    got = world.run()

    assert got.status == "ok", got.report
    assert len(world.slept) == 1 and len(_merges(world, world.unit_names()["読み手"])) == 1
    second = Path(world.impl_runs()[1][0].inputs["worktree"])
    assert _git(second, "merge-base", "--is-ancestor", world.merged[world.unit_names()["読み手"]].merge_sha, "HEAD") == ""
    assert [i["status"] for i in got.report["items"]] == ["merged"] * 3


def test_a_rerun_of_a_unit_in_the_queue_waits_without_sending_the_merge_again(world):
    _queue_first_merge(world)
    first = world.run()
    assert first.status == "stopped" and first.cause["kind"] == "ci_pending", first.report
    queued_at = json.loads((units_queue.queue_file(world.work / "units" / world.unit_names()["読み手"])).read_text())["queued_at"]
    assert world.now - queued_at >= 3600
    world.slept.clear()

    again = world.run()

    # 上限は最初にキューの待ちになった時刻から数えるので、1 回読むだけで待たない
    assert again.status == "stopped" and again.cause["kind"] == "ci_pending" and world.slept == []
    assert len(_merges(world, world.unit_names()["読み手"])) == 1


def test_a_pull_dropped_from_the_queue_is_sent_again_only_once_across_reruns(world):
    names = world.unit_names()
    world.merge = [result.stopped("ci", "ci_pending", "マージキューへ入れた"), result.stopped("ci", "ci_pending", "入れ直した")]
    _Hub.states[101] = _pull(101)

    got = world.run()

    assert got.status == "stopped" and got.cause["kind"] == "precondition" and "キューから外れた" in got.cause["detail"]
    assert len(_merges(world, names["読み手"])) == 2

    again = world.run()

    assert again.status == "stopped" and again.cause["kind"] == "precondition"
    assert len(_merges(world, names["読み手"])) == 2


def test_a_merged_commit_the_fetch_does_not_show_yet_is_taken_in_later_and_keeps_its_first_time(world, tmp_path):
    # GitHub の側にだけあるマージのコミット（手元はまだ取得できない）
    other = tmp_path / "github"
    names = world.unit_names()
    original = world.command
    hidden: dict = {}

    def merge_not_visible(argv, cwd, env):
        if "ci" in argv and "worktree" not in argv and names["読み手"] in argv and not hidden:
            # GitHub はマージを返すが、取得先にはまだ見えない
            subprocess.run(["git", "clone", "-q", "-b", BRANCH, str(world.remote), str(other)], check=True)
            _git(other, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "queue")
            hidden["sha"] = _git(other, "rev-parse", "HEAD")
            row = {"kind": "pr", "number": 101, "merge_sha": hidden["sha"]}
            out = result.result("ci", result.OK, "マージした", items=[row])
            return subprocess.CompletedProcess(argv, 0, json.dumps(out) + "\n", "")
        return original(argv, cwd, env)

    world.command = merge_not_visible

    got = world.run()

    ingest = world.work / "units" / units_invoke.INGEST_FILE
    assert got.status == "stopped" and got.cause["kind"] == "ci_pending", got.report
    assert len(world.impl_runs()) == 1 and all(r.name != "pr" for r, _ in world.runs)
    held = json.loads(ingest.read_text())
    assert [v["sha"] for v in held.values()] == [hidden["sha"]]

    world.slept.clear()
    world.merged[names["読み手"]] = github_pulls.MergedPull(101, hidden["sha"])
    still = world.run()

    # 打ち直しても最初に分かった時刻から数える
    assert still.status == "stopped" and still.cause["kind"] == "ci_pending" and world.slept == []
    assert json.loads(ingest.read_text()) == held
    assert len(world.impl_runs()) == 1

    _git(other, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    done = world.run()

    assert done.status == "ok", done.report
    assert json.loads(ingest.read_text()) == {}


def test_a_merge_commit_outside_the_sprint_branch_does_not_move_the_sprint_worktree(world):
    ctx = _ctx(world)
    head = _git(world.sprint, "rev-parse", "HEAD")
    _git(world.sprint, "switch", "-q", "-c", "other")
    _git(world.sprint, "commit", "-q", "--allow-empty", "-m", "別のブランチ")
    outside = _git(world.sprint, "rev-parse", "HEAD")
    _git(world.sprint, "switch", "-q", BRANCH)

    taken = units_invoke.advance(ctx, {"A": github_pulls.MergedPull(101, outside)})

    assert taken == frozenset() and _git(world.sprint, "rev-parse", "HEAD") == head


def test_a_merged_unit_the_sprint_head_already_contains_is_not_taken_in_again(world, monkeypatch):
    assert world.run().status == "ok"
    monkeypatch.setattr(units_invoke, "advance", lambda ctx, pulls: pytest.fail("反映済みの単位は渡さない"))
    # 反映待ちで止まった後に、利用者がスプリントブランチを進めた形
    ingest = world.work / "units" / units_invoke.INGEST_FILE
    branch = world.unit_names()["読み手"]
    held = {unit_key(3, "読み手"): {"sha": world.merged[branch].merge_sha, "merged_at": 0}}
    ingest.write_text(json.dumps(held), encoding="utf-8")

    again = world.run()

    assert again.status == "ok", again.report
    assert json.loads(ingest.read_text()) == {}


# --- 単位の作業場所 ---------------------------------------------------------------------------------


def _ctx(world: World) -> units_invoke.Context:
    found = units_invoke.prepare(world.stage_run(), world.work, world.sprint)
    assert found is not None
    return units_invoke._unit_context(world.stage_run(), world.work, world.sprint, found)


def test_a_worktree_with_uncommitted_changes_is_not_touched(world):
    ctx, branch = _ctx(world), world.unit_names()["読み手"]
    path = units_invoke.unit_worktree(ctx, branch, world.ports(), world.work / branch)
    (path / "利用者.txt").write_text("書きかけ", encoding="utf-8")

    with pytest.raises(plan_runs.UnitsStopped) as raised:
        units_invoke.unit_worktree(ctx, branch, world.ports(), world.work / branch)

    assert raised.value.kind == "precondition" and "利用者.txt" in raised.value.detail


def test_a_unit_branch_behind_the_remote_is_moved_forward_and_a_diverged_one_stops(world, tmp_path):
    ctx, branch = _ctx(world), world.unit_names()["読み手"]
    path = units_invoke.unit_worktree(ctx, branch, world.ports(), world.work / branch)
    _git(path, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", "-b", branch, str(world.remote), str(other)], check=True)
    _git(other, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "別のマシン")
    _git(other, "push", "-q", "origin", "HEAD")

    assert units_invoke.unit_worktree(ctx, branch, world.ports(), world.work / branch) == path
    assert _git(path, "rev-parse", "HEAD") == _git(other, "rev-parse", "HEAD")

    _git(path, "commit", "-q", "--allow-empty", "-m", "手元")
    _git(other, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "向こう")
    _git(other, "push", "-q", "origin", "HEAD")
    with pytest.raises(plan_runs.UnitsStopped) as raised:
        units_invoke.unit_worktree(ctx, branch, world.ports(), world.work / branch)
    assert raised.value.kind == "precondition" and "分かれている" in raised.value.detail


def test_including_the_sprint_branch_aborts_its_own_merge_on_a_conflict(world):
    ctx, branch = _ctx(world), world.unit_names()["読み手"]
    path = units_invoke.unit_worktree(ctx, branch, world.ports(), world.work / branch)
    (path / "a.txt").write_text("単位\n", encoding="utf-8")
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", "単位")
    (world.sprint / "a.txt").write_text("スプリント\n", encoding="utf-8")
    _git(world.sprint, "add", "a.txt")
    _git(world.sprint, "commit", "-q", "-m", "スプリント")
    _git(world.sprint, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    _git(world.sprint, "fetch", "-q", "origin")

    unit_dir = world.work / branch
    assert units_invoke.include_sprint(ctx, unit_dir, path) is False

    assert _git(path, "status", "--porcelain") == ""
    assert not (unit_dir / units_conflict.MARK_FILE).exists()


def _diverge(world: World, ctx, branch: str) -> Path:
    """単位の作業場所とスプリントブランチが a.txt で衝突する形にする。"""
    path = units_invoke.unit_worktree(ctx, branch, world.ports(), world.work / branch)
    for repo, text in ((path, "単位"), (world.sprint, "スプリント")):
        (repo / "a.txt").write_text(f"{text}\n", encoding="utf-8")
        _git(repo, "add", "a.txt")
        _git(repo, "commit", "-q", "-m", text)
    _git(world.sprint, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    return path


@pytest.mark.parametrize("solved", [True, False])
def test_a_unit_whose_start_conflicts_runs_the_solving_plan(world, solved):
    ctx = _ctx(world)
    unit = units_invoke.prepare(world.stage_run(), world.work, world.sprint).units[0]
    branch = world.unit_names()["読み手"]
    _diverge(world, ctx, branch)
    ran: list[StageRun] = []

    def call_plan(run, round_dir):
        ran.append(run)
        if not solved:
            return StageResult(result.stopped("plan", "check_failed", "解けない"), {})
        worktree = Path(run.inputs["worktree"])
        subprocess.run(["git", "-C", str(worktree), "merge", "-q", f"origin/{BRANCH}"], capture_output=True)
        (worktree / "a.txt").write_text("両方\n", encoding="utf-8")
        _git(worktree, "add", "a.txt")
        _git(worktree, "commit", "-q", "--no-edit")
        return StageResult(result.result("plan", result.OK, "解いた"), {})

    started = units_invoke._start_unit(ctx, unit, branch, world.ports()._replace(call_plan=call_plan), lambda numbers: {})
    got = started.call()

    assert [r.name for r in ran] == ["unit-base-sync"]
    assert Path(ran[0].overrides["unit_file"]).is_file()
    with pytest.raises(units_flow.Outdated if solved else plan_runs.UnitsStopped) as raised:
        started.land(got)
    assert solved or not isinstance(raised.value, units_flow.Outdated)
    unit_dir = world.work / "units" / branch
    assert not list(unit_dir.rglob("stopped-head")) and not list(unit_dir.rglob("merge.json"))


@pytest.mark.parametrize("behind", [True, False])
def test_a_merge_refused_for_a_conflict_restarts_the_unit_only_when_the_head_lacks_the_sprint(world, behind):
    ctx, branch = _ctx(world), world.unit_names()["読み手"]
    path = units_invoke.unit_worktree(ctx, branch, world.ports(), world.work / branch)
    if behind:
        _git(world.sprint, "commit", "-q", "--allow-empty", "-m", "別の単位")
        _git(world.sprint, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    round_dir = world.work / "round"
    round_dir.mkdir()
    (round_dir / "pr-number").write_text("101\n", encoding="utf-8")
    (round_dir / "reviewed-head").write_text(_git(path, "rev-parse", "HEAD") + "\n", encoding="utf-8")
    world.merge = [result.stopped("ci", "base_conflict", "衝突する", metrics={})]

    with pytest.raises(plan_runs.UnitsStopped) as raised:
        units_invoke.merge_unit(ctx, branch, path, round_dir, world.ports())

    assert isinstance(raised.value, units_flow.Outdated) is behind and raised.value.kind == "base_conflict"


# --- 工程から作業を呼ぶ層（受け入れ条件 1・7） ------------------------------------------------------------


def test_invoke_hands_a_stage_with_units_to_the_unit_run_and_prepare_writes_no_values(world):
    run = world.stage_run()

    assert invoke.prepare_plan(run, world.work, world.sprint) is None
    assert not (world.work / invoke.VALUES_FILE).exists()
    calls: list[list[str]] = []

    def runner(argv, cwd, env):
        calls.append(argv)
        return world.command(argv, cwd, env)

    world_plans: list[str] = []
    original = units_invoke.run_stage

    def run_stage(r, wd, cwd, ports):
        fake = units_invoke.Ports(lambda rr, d: world_plans.append(rr.name) or world.call_plan(rr, d), ports.command)
        return original(r, wd, cwd, fake)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(units_invoke, "run_stage", run_stage)
        got = invoke.invoke(run, world.sprint, world.work, runner=runner)

    assert got.status == "ok", got.report
    assert world_plans == ["impl", "impl", "impl", "pr"]
    assert [c[c.index("worktree") + 1] for c in calls if "worktree" in c] == ["create"] * 3


def test_invoke_stops_before_any_plan_when_the_units_cannot_be_read(world):
    (world.sprint / PLAN).write_text(PLAN_WITH_UNITS.replace("| 書き手 | Task 2 | 2 |\n", ""), encoding="utf-8")
    _git(world.sprint, "commit", "-q", "-am", "壊す")
    run = replace(world.stage_run())

    got = invoke.invoke(run, world.sprint, world.work, runner=lambda *a: pytest.fail("プランもコマンドも打たない"))

    assert got.status == "stopped" and got.cause["kind"] == "invalid" and "Task 2" in got.cause["detail"]


# --- 要求仕様書を持つモード: 条件の数とハッシュ値・単位の指示・スプリント PR の前の全件の確認（#4735 の決定 10） ---

REQUIREMENTS = {3: ("読める", "書ける"), 4: ("動く",)}


def _requirements(world: World) -> dict[int, Doc]:
    """要求仕様書をスプリントの作業場所にコミットし、実装計画にハッシュ値の行を書いて、読んだ要求仕様書を返す。"""
    docs = {}
    for issue, criteria in REQUIREMENTS.items():
        text = f"元の Issue: https://github.com/o/r/issues/{issue}\n\n## 受け入れ条件\n\n" + "".join(f"- [ ] {c}\n" for c in criteria)
        path = f"issues/{issue}/requirements.md"
        (world.sprint / path).parent.mkdir(parents=True, exist_ok=True)
        (world.sprint / path).write_text(text, encoding="utf-8")
        docs[issue] = parse_doc(path, text.encode(), source="worktree", commit=None, repo="o/r")
    (world.sprint / PLAN).write_text(review_units_decide.stamped(PLAN_WITH_UNITS, {3: docs[3].criteria_digest}), encoding="utf-8")
    _git(world.sprint, "add", "issues")
    _git(world.sprint, "commit", "-q", "-m", "要求仕様書")
    world.mode = "standard"
    return docs


def _recorded_bodies(docs, run: str = RUN) -> dict[int, str]:
    out = {}
    for issue, doc in docs.items():
        rows = tuple(inputs.TableRow("リリース後", "", c.digest, c.number) for c in doc.criteria)
        out[issue] = f"## 報告\n\nx\n\n{inputs.CHECKS_HEADING}\n\n{acc.table_text(inputs.RunTable(run, doc.path, rows))}\n"
    return out


def test_units_with_requirements_carry_the_digest_and_the_run_and_open_the_sprint_pr_when_all_are_recorded(world, monkeypatch):
    docs = _requirements(world)
    monkeypatch.setattr(sys.modules[__name__], "BODIES", _recorded_bodies(docs))
    got = world.run()
    assert got is not None and got.status == result.OK, got.report
    (first, round_dir), *_ = world.impl_runs()
    digest = docs[3].criteria_digest
    assert first.overrides["acceptance"] == [
        "--issue", "3", "--criteria", "3:1", "--criteria-digest", f"3:{digest}", "--run", RUN, "--mode", "standard",
    ]  # fmt: skip
    unit_file = Path(first.overrides["unit_file"]).read_text(encoding="utf-8")
    assert RUN in unit_file and f"#3={digest}" in unit_file
    assert world.runs[-1][0].name == "pr"
    held = json.loads((world.work / units_invoke.UNITS_FILE).read_text(encoding="utf-8"))
    assert held["units"][0]["digests"] == [[3, digest]]


def test_the_sprint_pr_waits_for_a_record_of_every_criterion(world, monkeypatch):
    docs = _requirements(world)
    bodies = _recorded_bodies(docs, run="0123456789ab")  # 別の実行の記録は数えない
    monkeypatch.setattr(sys.modules[__name__], "BODIES", bodies)
    got = world.run()
    assert got is not None and got.status == "stopped" and got.cause["kind"] == "incomplete"
    assert "#3:1・#3:2・#4:1" in got.cause["detail"] and all(r.name != "pr" for r, _ in world.runs)


def test_a_changed_criterion_rebuilds_the_held_lineup_and_stops_on_the_stale_plan(world, monkeypatch):
    docs = _requirements(world)
    monkeypatch.setattr(sys.modules[__name__], "BODIES", _recorded_bodies(docs, run="0123456789ab"))
    assert world.run().status == "stopped"
    path = world.sprint / "issues" / "3/requirements.md"
    path.write_text(path.read_text(encoding="utf-8").replace("書ける", "書ける（直した）"), encoding="utf-8")
    _git(world.sprint, "commit", "-q", "-am", "条件を直す")
    with pytest.raises(plan_runs.UnitsStopped) as stopped:
        world.run()
    assert stopped.value.kind == "invalid" and "stamp --plan" in stopped.value.detail
