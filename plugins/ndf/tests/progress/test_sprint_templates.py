"""`ndf progress next` が本物の工程から作業を呼ぶ層（`invoke.invoke`）と本物のテンプレートで 1 スプリントを流すテスト（#3474）。

工程の作業の偽物（`test_run.Fake`）を使わず、各行のプランはテンプレートを差し込みの出所（課題・`.ndf/project.json`・既定）で
埋めて書く。差し替えるのは、埋めたプランを打つ子プロセス（`ndf plan next`）だけである。worker と承認ゲートの起動は、
プランに載ったことを見分けられるようにテストの中で偽の名前を与える（worker の既定は `params.json` が持つ。#3908）。
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import sprint_fixture
import strategy_fixture

from ndf.adapters import git
from ndf.contracts import result, worker_kinds
from ndf.core import durable, issue_docs, loop, route, worker_outcome
from ndf.core.route import launch_scripts
from ndf.core.plan import records, runner, steps, transition_decide
from ndf.progress import command, definition, gate, invoke, issue_values, plan_runs, run, store

ISSUE = 3474
BRANCH = "sprint/s1"
PROJECT = {
    "test": {"suites": [{"name": "pytest", "command": "pytest -q"}]},
    "ci": {"required_checks": ["pytest"]},
    "workflow": {"launch": {"review": ["ndf-review"], "rebuild": ["ndf-rebuild"], "refactor": ["ndf-refactor"]}},
}
DEFAULTS = {"worker": ["ndf-worker"], "gate": ["ndf-gate"]}
# 手の数の上限（どのモードの行の数とゲートの数の和よりも大きい）
MAX_TURNS = 100


class Records:
    def read(self, number: int) -> str:
        return "本文\n"

    def write(self, number: int, body: str) -> None:
        return None


@pytest.fixture
def st(repo):
    root = durable.prepare_store(command.store_root_of(repo)).root
    with store.open_store(store.default_url(root), root) as opened:
        yield opened


@pytest.fixture
def sprint(repo, monkeypatch):
    """スプリントのブランチに居るリポジトリと、本物の `invoke.invoke` を呼ぶ作業。埋めたプランを `plans` に集める。"""
    subprocess.run(["git", "symbolic-ref", "HEAD", f"refs/heads/{BRANCH}"], cwd=repo, check=True)
    # 集めた時点（工程「実装」の出力 gathered）はスプリントブランチのコミット。コードレビューがつなぎ目の起点に確かめる（#3879）
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "集めた"], cwd=repo, check=True)
    gathered = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    sprint_fixture.with_remote(repo)
    # 承認した単位を流す経路（開始前の確かめと単位ごとのプラン）は test_units_invoke.py が確かめる。ここは各行のテンプレートを組む
    monkeypatch.setattr(invoke.units_invoke, "prepare", lambda run_, work_dir, cwd: None)
    monkeypatch.setattr(invoke.units_invoke, "run_stage", lambda run_, work_dir, cwd, ports: None)
    return _sprint(repo, monkeypatch, gathered)


@pytest.fixture
def early_sprint(repo, monkeypatch):
    """工程「作業場所の用意」で止まるまでを流す `sprint`。そこまでの工程はブランチもコミットも読まないので、Git を打たない。"""
    return _sprint(repo, monkeypatch, "0" * 40)


def _sprint(repo: Path, monkeypatch, gathered: str, defaults: dict = DEFAULTS, project: dict = PROJECT) -> SimpleNamespace:
    strategy_fixture.write(repo, "web-develop", project)
    held = route.params()
    patched = {n: replace(p, default=defaults[n]) if n in defaults else p for n, p in held.items()}
    monkeypatch.setattr(route, "params", lambda: patched)
    monkeypatch.setattr(route, "default_merge_method", lambda repo, base, remote=None, **_: "squash")
    monkeypatch.setattr(issue_values, "issue_text", lambda location, n, repo=None: (f"#{n} の題", f"#{n} の本文"))
    # 設計 PR のレビューはマージ先を GitHub から読む（#3702）。origin は取得に使う裸のリポジトリか無いので、リポジトリ名を偽る
    monkeypatch.setattr(git.Git, "remote_repo", lambda self, remote=None: "o/r")
    sprint_fixture.with_design_pr_base(monkeypatch)
    values = {"worktree": str(repo), "branch": BRANCH, "design_pr": 7, "pr": 8, "product_version": "11.0.0", "gathered": gathered}
    # 要求と受け入れ条件の工程が書いた要求仕様書（#4735）。工程の出力を照らすところがメインディレクトリから読む
    values["requirements_docs"] = [issue_docs.requirements_path(ISSUE)]
    (repo / "issues").mkdir(exist_ok=True)
    (repo / values["requirements_docs"][0]).write_text("# 要求仕様書\n", encoding="utf-8")
    values["delivery"] = {"target": "t", "kind": "auto", "trigger": "cd", "channel": "production", "versioned": True}
    # 工程「計画」と、設計の PR のレビュー・単位の確かめの出力（#3702）
    values.update(sprint_fixture.review_values(ISSUE, gathered))
    # 承認ゲートの直前の MVV 判定は人へ問う側（省かない）に倒す（#3745）
    values["mvv_gate"] = {"gate": "design", "skip": False, "verdict": None, "why": ["テストでは判定しない"]}
    plans: list[dict] = []

    def runner_for(r: invoke.StageRun):
        def runner(argv, cwd, env):
            if r.kind == invoke.SCRIPT and argv[-1] == "gathered":
                # 工程「実装」の最後のステップ（ndf progress gathered）は集めた時点を返す
                out = result.result("progress", "ok", "集めた時点", outputs={"gathered": values["gathered"]})
                return subprocess.CompletedProcess(argv, 0, json.dumps(out) + "\n", "")
            if r.step in ("units-check", "design-sync"):
                held = {"design_units": values["design_units"]} if r.step == "units-check" else None
                out = result.result("progress", "ok", f"{r.step} を終えた", outputs=held)
                return subprocess.CompletedProcess(argv, 0, json.dumps(out) + "\n", "")
            if r.kind == invoke.SCRIPT:
                # 承認ゲートの直前の MVV 判定（ndf records mvv gate）は人へ問う側の結果を返す
                held = {**values["mvv_gate"], "gate": argv[argv.index("--gate") + 1]}
                out = result.result("records", "ok", "承認ゲートを人へ問う", outputs={"mvv_gate": held})
                return subprocess.CompletedProcess(argv, 0, json.dumps(out) + "\n", "")
            plans.append(json.loads(Path(argv[argv.index("next") + 1]).read_text(encoding="utf-8")))
            out = result.result("plan", "ok", f"{r.step} を終えた", outputs={k: values[k] for k in r.outputs} or None)
            return subprocess.CompletedProcess(argv, 0, json.dumps(out) + "\n", "")

        return runner

    def invoker(r, cwd, work_dir, answer):
        return invoke.invoke(r, cwd, work_dir, answer, runner=runner_for(r))

    env = run.Env(
        facts=lambda words, ctx, cwd: {w: True for w in words},
        launch=lambda st_, tid, cwd: None,
        invoker=invoker,
        records=lambda cwd: Records(),
        sleep=lambda s: None,
    )
    return SimpleNamespace(env=env, plans=plans, observe=sprint_fixture.observed(values))


def _new(capsys, mode: str) -> str:
    code = command.main(["new", "s1", "--mode", mode, "--issues", str(ISSUE)])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert code == 0, out
    return out["metrics"]["machine_id"]


def _turn(st, tid: str, repo: Path, env: run.Env, observe=gate.no_observe) -> dict:
    """`next` を打ち、作業を起動したらその作業を同じプロセスで流す。承認ゲートには承認で回答する。

    承認ゲート（`ndf.listen`）への回答は、質問の id を持つ `ndf answer` だけが受ける（3364-2）。"""
    out = run.advance(st, tid, repo, env)
    if out["status"] == "ok" and "next" in out and out["next"]["argv"][2] == "wait":
        out = run.work(st, tid, repo, env)
    if out["status"] != "gate":
        return out
    v = run.read(st, tid)
    m = run.decide(v)
    if m.step is not None and invoke.is_listen(m.step):
        q = gate.question(v, m)
        # 承認の記録を持つ承認ゲート（standard の設計）は、今の PR を読めなければ回答できない
        recorded = observe is not gate.no_observe and m.stage is not None and m.stage.name == "ドキュメントレビュー"
        seen = gate.Target(observe(q).head) if recorded else None
        a = gate.Answer(q.id, "approved", "人が回答した", "human:test", f"test-{q.id}", seen=seen or gate.Target())
        gate.answer(st, tid, a, observe if recorded else gate.no_observe)
    else:
        run.answer(st, tid, out["metrics"]["stage"], "approved", "人が回答した", None)
    return out


def _called_plans(mode: str) -> set[str]:
    return {s.args["plan"] for stage in definition.load_definition(mode).stages for s in stage.steps if s.call == "ndf.plan"}


@pytest.mark.parametrize("mode", ["light", "standard"])
def test_next_carries_a_sprint_to_the_last_row_with_the_real_templates(repo, st, sprint, capsys, mode):
    tid = _new(capsys, mode)
    for _ in range(MAX_TURNS):
        out = _turn(st, tid, repo, sprint.env, sprint.observe)
        assert out["status"] in ("ok", "gate"), out
        if out["metrics"].get("state") == "completed":
            break
    else:
        pytest.fail(f"{mode} のスプリントが最後の行まで進まない")
    v = run.read(st, tid)
    assert {v.rows[s.name].state for s in v.snap.stages} == {"finished"}
    # 工程の定義が呼ぶどのプランもテンプレートから埋め切れ、差し込みの出所（課題・設定・既定）の値が載る
    # 設計の PR の CI の待ちと承認した PR のマージのプランは、名前がブランチでなく PR の番号で終わる
    assert {p["name"].removesuffix(f"-{BRANCH}").removesuffix("-7") for p in sprint.plans} == _called_plans(mode)
    text = json.dumps(sprint.plans, ensure_ascii=False)
    assert "{{" not in text and "ndf-worker" in text and "ndf-review" in text and f"#{ISSUE} の題" in text
    if mode == "standard":
        assert "ndf-refactor" in text and "ndf-rebuild" in text
    # 設計と実装のプランは、PR を作る直前に工程の入力の課題とモードで本文を要求仕様書から作り直す（#4735 の Task 12）
    rebuilt = [p for p in sprint.plans if p["name"] in (f"design-{BRANCH}", f"impl-{BRANCH}")]
    assert len(rebuilt) == 2
    for plan in rebuilt:
        assert _pr_step(plan)["run"][:6] == [*PR_BODY, f"--issue={ISSUE}", f"--mode={mode}"]


# `workflow.launch.rebuild` の無いリポジトリの設定（#4337）
PROJECT_WITHOUT_REBUILD = {**PROJECT, "workflow": {"launch": {k: v for k, v in PROJECT["workflow"]["launch"].items() if k != "rebuild"}}}


def _rebuild_step(plan: dict) -> list[str]:
    return next(step["run"] for step in plan["steps"] if step["id"] == "rebuild")


def test_standard_sprint_without_the_rebuild_setting_launches_the_default_command(repo, st, capsys, monkeypatch):
    """#4337 の条件 1・2: 設定 `workflow.launch.rebuild` が無くても、工程「設計」と「ドキュメント再構成」のプランが組め、
    組み直すステップに `ndf document-rebuild run` と `--out` が入る。

    確かめるのはプランの引数だけなので、ブランチ名は git の境界（`invoke._branch_of`）の偽物から返し、2 つのプランを
    組んだ手で止める。設計の承認の後の 1 手は工程「コードレビュー」まで続けて流れ、集めた時点（`gathered`）が偽の SHA
    なのでそこで止まるが、2 つのプランはその前に組み終わっている。そのため SHA は git から求めず、止まったかは
    2 つのプランが組まれていないときだけ確かめる。
    """
    monkeypatch.setattr(invoke, "_branch_of", lambda run: BRANCH)
    s = _sprint(repo, monkeypatch, "0" * 40, project=PROJECT_WITHOUT_REBUILD)
    tid = _new(capsys, "standard")
    wanted = {"design", "document-rebuild"}
    for _ in range(MAX_TURNS):
        out = _turn(st, tid, repo, s.env, s.observe)
        if wanted <= {p["name"].removesuffix(f"-{BRANCH}") for p in s.plans}:
            break
        assert out["status"] in ("ok", "gate"), out
    else:
        pytest.fail("設計とドキュメント再構成のプランが組まれない")
    plans = {p["name"].removesuffix(f"-{BRANCH}"): p for p in s.plans}
    design, rebuild = _rebuild_step(plans["design"]), _rebuild_step(plans["document-rebuild"])
    for argv in (design, rebuild):
        assert argv[:3] == ["ndf", "document-rebuild", "run"] and argv[-2:] == ["--out", "{state_dir}/rebuild.json"]
        assert argv[argv.index("--issue") + 1] == str(ISSUE) and argv[argv.index("--state-dir") + 1] == "{state_dir}"
    assert [design[i + 1] for i, w in enumerate(design) if w == "--kind"] == ["design"]
    assert [rebuild[i + 1] for i, w in enumerate(rebuild) if w == "--kind"] == ["design", "plan"]
    assert design[design.index("--base") + 1] == "develop"
    assert design[design.index("--remote") + 1] == "origin"


def test_next_stops_naming_the_stage_whose_plan_has_no_template(repo, st, sprint, capsys, monkeypatch):
    # テンプレートの無い名前を呼ぶ工程は、プランを打たずに工程名とテンプレートの名前を示して止まる
    held = route.templates()
    monkeypatch.setattr(route, "templates", lambda: {n: t for n, t in held.items() if n != "worktree"})
    tid = _new(capsys, "light")
    for _ in range(MAX_TURNS):
        out = _turn(st, tid, repo, sprint.env)
        if out["status"] not in ("ok", "gate"):
            break
    else:
        pytest.fail("止まらない")
    assert out["status"] == "stopped" and out["cause"]["kind"] == "precondition"
    assert out["summary"] == "工程 作業場所の用意 が失敗した: プランのテンプレート worktree が無い"
    assert out["metrics"]["stage"] == "作業場所の用意"
    assert [p["name"] for p in sprint.plans] == ["requirements"]


def test_requirements_stage_starts_the_worker_by_the_default_of_params(repo, st, capsys, monkeypatch):
    # #3908 の受け入れ条件 1: 差し込み worker を与えなくても、standard の工程「要求と受け入れ条件」が params.json の既定で
    # worker を起動する。作業場所は作業の定義（kinds.json の cwd）が決めるので、既定の並びに --cwd を置かない
    s = _sprint(repo, monkeypatch, "0" * 40, {"gate": DEFAULTS["gate"]})
    tid = _new(capsys, "standard")
    out = _turn(st, tid, repo, s.env, s.observe)
    assert out["status"] in ("ok", "gate"), out
    assert s.plans[0]["name"] == "requirements"
    work = next(step["run"] for step in s.plans[0]["steps"] if step["id"] == "work")
    assert work == ["ndf", "answer", "work", "--state-dir", "{state_dir}", "requirements"]


def _worktree_plan(repo: Path, plan_path: Path, report: dict, monkeypatch) -> dict:
    """プラン worktree を同じプロセスで流した結果。worker のステップは `report` を書いた結果ファイルで差し替える。

    `ndf worker run` の結果を組む関数（必須の名前は作業の定義の outputs）→ ステップの結果 → 状態の保存先の記録 →
    遷移の判断 → プランの結果の順につなぐ（子のプロセスも耐久ワークフローも起動しない）。
    """
    checked, outputs, _ = worker_outcome.require_outputs(report, worker_kinds.work_kinds()["worktree"]["outputs"])
    said = worker_outcome.outcome_of("worktree", repo / "result.json", checked, [], {"attempts": 1}, outputs=outputs)
    return _flowed(repo, plan_path, lambda step: said, monkeypatch)


def _flowed(repo: Path, plan_path: Path, said_of: Callable[[str], dict], monkeypatch) -> dict:
    """プランを同じプロセスで流した結果。ステップ `<id>` の結果 JSON は `said_of(<id>)` で差し替える。"""
    # HEAD は回のキーに入るだけで、出力の伝搬と停止理由に関わらない。git rev-parse を打たずに決まった値を返す
    monkeypatch.setattr(runner, "_head", lambda plan: "0" * 40)
    inv = runner.prepare(command.store_root_of(repo), plan_path, None, None, repo)
    inv.state_dir.mkdir(parents=True, exist_ok=True)

    def perform(act: transition_decide.RunStep) -> transition_decide.Outcome:
        said = said_of(act.step)
        out = steps.outcome_of(inv.plan.step(act.step), result.code_for(said), result.dumps_line(said))
        if out["outputs"]:
            records._add_outputs(inv.state_dir, act.step, out["status"], out["outputs"])
        records._keep_step_gaps(inv.state_dir, act.step, out["gaps"])
        return transition_decide.Outcome(out["status"], out["kind"], out["retry_after"])

    decide = lambda state, done: transition_decide.decide(inv.plan, state, done)  # noqa: E731
    final = loop.run(decide, perform, transition_decide.start_state(inv.plan, None))
    ended = {"status": final.status, "kind": final.kind, "detail": final.detail, "last": final.last, "count": final.count}
    return runner.final_result(inv, ended, "SUCCESS")


def _run_to_worktree(repo, st, sprint, capsys, monkeypatch, report: dict) -> tuple[dict, run.View]:
    """light のスプリントを、工程「作業場所の用意」が終わるか止まるまで流す。プラン worktree だけ `_worktree_plan` で流す。"""

    def invoker(r, cwd, work_dir, answer):
        if r.name != "worktree":
            return sprint.env.invoker(r, cwd, work_dir, answer)

        def plan_runner(argv, cwd_, env):
            out = _worktree_plan(repo, Path(argv[argv.index("next") + 1]), report, monkeypatch)
            return subprocess.CompletedProcess(argv, result.code_for(out), result.dumps_line(out) + "\n", "")

        return invoke.invoke(r, cwd, work_dir, answer, runner=plan_runner)

    env = replace(sprint.env, invoker=invoker)
    tid = _new(capsys, "light")
    for _ in range(MAX_TURNS):
        out = _turn(st, tid, repo, env)
        v = run.read(st, tid)
        if out["status"] not in ("ok", "gate") or v.rows["作業場所の用意"].state == "finished":
            return out, v
    pytest.fail("工程「作業場所の用意」まで進まない")


def test_worktree_plan_hands_the_outputs_of_the_result_file_to_its_stage(repo, st, sprint, capsys, monkeypatch):
    # #3908 の受け入れ条件 1: worker が結果ファイルの outputs に書いた作業場所とブランチが、工程の出力の検査を通って文脈へ渡る
    # 工程「作業場所の用意」を終えた手は工程「コードレビュー」まで進み、つなぎ目の起点に gathered を読むので `sprint` を使う
    report = {"status": "ok", "summary": "用意した", "outputs": {"worktree": str(repo), "branch": BRANCH}}
    out, v = _run_to_worktree(repo, st, sprint, capsys, monkeypatch, report)
    assert out["status"] in ("ok", "gate"), out
    assert v.rows["作業場所の用意"].state == "finished"
    assert {k: v.context()[k] for k in ("worktree", "branch")} == {"worktree": str(repo), "branch": BRANCH}


def test_worktree_plan_without_the_outputs_stops_its_stage_naming_them(repo, st, early_sprint, capsys, monkeypatch):
    # 結果ファイルが outputs を持たない ok は、bad_report でなく欠けの名前付きの incomplete で工程を止める
    out, v = _run_to_worktree(repo, st, early_sprint, capsys, monkeypatch, {"status": "ok", "summary": "用意した"})
    assert out["status"] == "stopped" and out["cause"]["kind"] == "incomplete", out
    assert out["summary"].startswith("工程 作業場所の用意 が失敗した: ") and out["summary"].endswith("（欠け: branch, worktree）")
    assert v.rows["作業場所の用意"].state == "failed"


# 工程「クリーンアップ」のプラン（merged.json）が今打つ引数（#3908 の受け入れ条件 5）
MERGED_RUN = [
    "sh",
    "-c",
    'n=$(gh pr list --head "$0" --state merged --json number --jq \'.[0].number // empty\') || exit 2; [ -n "$n" ] || exit 2; '
    'ndf worktree merged "$n"',
    BRANCH,
]


@pytest.fixture
def planned(repo, monkeypatch):
    """プランを組むだけに要る設定と差し込み。スプリントのブランチへの切り替え・コミット・HEAD の取得はしない（`sprint` と違う）。"""
    strategy_fixture.write(repo, "web-develop", PROJECT)
    held = route.params()
    patched = {n: replace(p, default=DEFAULTS[n]) if n in DEFAULTS else p for n, p in held.items()}
    monkeypatch.setattr(route, "params", lambda: patched)
    monkeypatch.setattr(route, "default_merge_method", lambda repo, base, remote=None, **_: "squash")
    monkeypatch.setattr(issue_values, "issue_text", lambda location, n, repo=None: (f"#{n} の題", f"#{n} の本文"))
    # 設計 PR のレビューはマージ先を origin の GitHub のリポジトリから読む（#3702）
    sprint_fixture.with_github_remote(repo)
    sprint_fixture.with_design_pr_base(monkeypatch)
    return repo


def _plan_of(name: str, repo: Path, work: Path) -> dict:
    stage = next(s for s in definition.load_definition("standard").stages if s.name == "クリーンアップ")
    held = invoke.stage_run(stage, stage.steps[0], {"worktree": str(repo), "branch": BRANCH, "issues": [ISSUE]})
    r = replace(held, name=name)
    return json.loads(invoke.plan_path(r, work, repo).read_text(encoding="utf-8"))


def test_cleanup_plan_runs_the_same_argv(planned, tmp_path):
    plan = _plan_of("merged", planned, tmp_path)
    assert [s["run"] for s in plan["steps"]] == [MERGED_RUN]


@pytest.mark.parametrize("name", ["merged", "fix"])
def test_plans_without_the_worker_keep_their_argv_whether_the_worker_has_a_default(planned, tmp_path, monkeypatch, name):
    # merged.json と fix.json は差し込み worker を使わないので、worker の既定の有無で組んだ argv が変わらない
    with_default = _plan_of(name, planned, tmp_path)
    held = route.params()
    monkeypatch.setattr(route, "params", lambda: {**held, "worker": replace(held["worker"], default=None)})
    assert _plan_of(name, planned, tmp_path) == with_default
    assert "ndf-worker" not in json.dumps(with_default)


# --- PR の本文を要求仕様書の参照にする（#4735 の Task 12） ---

PR_BODY = ["ndf", "records", "requirements", "pr-body"]


def _pr_step(plan: dict) -> dict:
    return next(step for step in plan["steps"] if step["id"] == "pr")


def _pr_rendered(name: str, refs: list[str], mode: str, unit: bool = False) -> dict:
    t = route.templates()[name]
    if unit:
        t = route.unit_template(t, "o/r", ["done-check"])
    given = {n: ([f"<{n}>"] if route.params()[n].is_list else f"<{n}>") for n in t.params}
    plan = route.render(t, {**given, "refs": refs, "mode": mode, "branch": "feat/x", "remote": "origin", "body_file": "/s/body.md"})
    assert all("body_from" not in step for step in plan["steps"])
    return plan


@pytest.mark.parametrize(("name", "unit"), [("design", False), ("impl", False), ("impl", True)])
def test_the_pr_step_rebuilds_the_body_from_the_requirements_first(name, unit):
    # 単位の経路（route.unit_template）の実装のプランも同じ
    step = _pr_step(_pr_rendered(name, ["7", "9"], "standard", unit))
    assert step["run"][: len(PR_BODY) + 6] == [
        *PR_BODY, "--issue=7", "--issue=9", "--mode=standard", "--branch=feat/x", "--remote=origin", "--out=/s/body.md",
    ]  # fmt: skip
    rest = step["run"][len(PR_BODY) + 7 :]
    assert step["run"][len(PR_BODY) + 6] == "--" and rest == _pr_step(_pr_rendered(name, [], "standard", unit))["run"]
    # 既にある PR は probe が番号を使い、本文を書き換えない（probe は共有のまま）
    assert step["probe"] == _pr_step(_pr_rendered(name, [], "standard", unit))["probe"]


@pytest.mark.parametrize("name", ["design", "impl"])
@pytest.mark.parametrize(("refs", "mode"), [([], "standard"), (["7"], "legacy-refactor")])
def test_the_pr_step_keeps_the_shared_run_without_issues_or_requirements(name, refs, mode):
    run = _pr_step(_pr_rendered(name, refs, mode))["run"]
    assert run[:2] == ["sh", "-c"] and "pr-body" not in run


def test_an_empty_mode_asks_for_the_requirements():
    assert _pr_step(_pr_rendered("design", ["7"], ""))["run"][: len(PR_BODY)] == PR_BODY


# --- 工程「ドキュメントレビュー」の 3 つのテンプレート（#3702） ---------------------------------

REVIEWED = {"repo": "o/r", "pr": 12, "head": "a" * 40, "base": "sprint/x"}


def _review_run(repo: Path, name: str, step: str, **kwargs) -> invoke.StageRun:
    inputs = {"worktree": str(repo), "branch": BRANCH, "issues": [ISSUE], **kwargs.pop("inputs", {})}
    return invoke.StageRun(invoke.PLAN, name, inputs, (), "none", step, gated=True, **kwargs)


def _rendered(run_: invoke.StageRun, repo: Path, work: Path) -> dict:
    plan = json.loads(invoke.plan_path(run_, work, repo).read_text(encoding="utf-8"))
    return {s["id"]: s for s in plan["steps"]}


@pytest.mark.parametrize(
    ("notes", "count"),
    [(None, 0), ("単位を分け直す", 1)],
)
def test_design_pr_review_plan_follows_the_base_and_hands_the_change_request(planned, tmp_path, monkeypatch, notes, count):
    sprint_fixture.with_design_pr_base(monkeypatch, "sprint/x")
    run_ = _review_run(planned, "design-pr-review", "design-pr-review", notes=notes, inputs={"design_pr": 12})
    steps_ = _rendered(run_, planned, tmp_path)
    checks = ["design-check", "design-check-repeat", "design-check-fix", "design-check-fixed", "push-fixed", "fix-push-fixed"]
    assert list(steps_) == ["review", *checks, "review-fixed", "push", "fix-push"]
    reviewed = ["ndf-review", "--follow-base", "--findings", "{state_dir}/findings.json"]
    assert steps_["review"]["run"] == steps_["review-fixed"]["run"] == reviewed
    assert steps_["review"]["on_cause"] == {"incomplete": "design-check"}
    # 設計の検査の起点は、ブランチ戦略のマージ先（develop）でなく設計 PR の今のマージ先である
    check = steps_["design-check"]["run"]
    assert check[check.index("--base") + 1] == "sprint/x"
    items = json.loads((tmp_path / "findings.json").read_text(encoding="utf-8"))["items"]
    assert len(items) == count
    if notes is not None:
        assert notes in items[0]["text"] and "needs_user" in items[0]["text"]
    # 打ち直しは、同じ保存先の指摘ファイルを今の指摘で書き直す
    invoke.plan_path(replace(run_, notes=None), tmp_path, planned)
    assert json.loads((tmp_path / "findings.json").read_text(encoding="utf-8")) == {"items": []}


def test_design_pr_review_launches_the_default_review_with_the_design_purpose(planned, tmp_path, monkeypatch):
    strategy_fixture.write(planned, "web-develop", PROJECT_WITHOUT_REVIEW)
    asked = sprint_fixture.with_design_pr_base(monkeypatch, "sprint/x")
    run_ = _review_run(planned, "design-pr-review", "design-pr-review", inputs={"design_pr": 12})
    review = _rendered(run_, planned, tmp_path)["review"]["run"]
    assert review[review.index("--purpose") + 1] == "design"
    # ブランチ名でなく、決まった番号の PR を読む
    assert review[2:4] == [launch_scripts.REVIEW_WITH_PR_URL, "12"]
    assert review[-3:] == ["--follow-base", "--findings", "{state_dir}/findings.json"]
    # マージ先は origin のリポジトリの同じ番号の PR から読む
    assert asked == [("o/r", 12)]


def test_design_pr_review_without_the_design_pr_stops_before_running_the_plan(planned, tmp_path):
    # 番号が無ければプランを組まずに止まる（#3702 の詳細設計）。値の誤りの invalid で、承認を取り直す approval_stale にしない
    run_ = _review_run(planned, "design-pr-review", "design-pr-review")

    got = invoke.invoke(run_, planned, tmp_path, runner=lambda argv, cwd, env: pytest.fail("プランを流した"))

    assert (got.status, got.cause["kind"]) == ("stopped", "invalid")
    assert "レビューする設計 PR の番号が無い" in got.report["summary"]


PROJECT_WITHOUT_REVIEW = {**PROJECT, "workflow": {"launch": {k: v for k, v in PROJECT["workflow"]["launch"].items() if k != "review"}}}


def test_docs_ci_plan_watches_the_reviewed_pr_and_head(planned, tmp_path):
    run_ = _review_run(planned, "docs-ci", "docs-ci", inputs={"reviewed": REVIEWED})
    steps_ = _rendered(run_, planned, tmp_path)
    # 衝突は CI の待ちが読む PR で確かめ、マージするのはレビューしたマージ先である
    assert steps_["base-sync"]["run"][-1] == "sprint/x"
    assert steps_["ci"]["run"] == [
        "ndf", "ci", "watch", "--repo", "o/r", "--pr", "12", "--head", "a" * 40, "--base", "sprint/x",
        "--required=pytest", "--budget", "3600",
    ]  # fmt: skip


def test_docs_ci_plan_needs_the_reviewed_target(planned, tmp_path):
    with pytest.raises(invoke.TemplateValuesMissing) as got:
        invoke.plan_path(_review_run(planned, "docs-ci", "docs-ci"), tmp_path, planned)
    assert {"reviewed_repo", "reviewed_pr", "reviewed_head"} <= set(got.value.missing)


@pytest.mark.parametrize("seen_head", ["a" * 40, "b" * 40])
def test_design_merge_approved_plan_merges_only_the_recorded_target(planned, tmp_path, monkeypatch, seen_head):
    asked: list[tuple] = []
    monkeypatch.setattr(
        route, "default_merge_method", lambda repo, base, remote=None, **kw: asked.append((base, kw.get("slug"))) or "squash"
    )
    # 回答が見た対象（seen）でなく、承認の記録の値でマージする
    approved = {"head": seen_head, "base": "main", "design_target": {"review": REVIEWED}}
    run_ = _review_run(planned, "design-merge-approved", "design-merge-approved", approved=approved)
    step = _rendered(run_, planned, tmp_path)["merge"]
    assert step["run"] == [
        "ndf",
        "ci",
        "merge",
        "--repo",
        "o/r",
        "--pr",
        "12",
        "--approved-head",
        "a" * 40,
        "--approved-base",
        "sprint/x",
        "--method",
        "squash",
        "--production-gate",
        "stale",
        "--verify-merged",
    ]  # fmt: skip  補った方式には --require-method を付けない（キューの方式に従う）
    assert "probe" not in step
    assert asked == [("sprint/x", "o/r")]


def test_an_approval_without_a_record_gives_ci_merge_nothing_to_merge():
    t = route.templates()["design-merge-approved"]
    run_ = invoke.StageRun(invoke.PLAN, t.name, {}, (), "none", "s", gated=True, approved={"head": "h", "base": "main"})
    got = invoke._fill_production_gate(t, run_)
    assert [got[k] for k in ("approved_repo", "approved_pr", "approved_head", "approved_base")] == ["", "", "", ""]


@pytest.mark.parametrize("approved", [None, {"head": "h", "base": "main"}])
def test_design_merge_approved_without_a_record_stops_as_approval_stale(planned, tmp_path, monkeypatch, approved):
    # 差し込みとマージの方式を決める前に、承認を取り直す停止にする（方式を GitHub に問わず、プランも流さない）
    monkeypatch.setattr(route, "default_merge_method", lambda *a, **k: pytest.fail("マージの方式を問うた"))
    run_ = _review_run(planned, "design-merge-approved", "design-merge-approved", approved=approved)

    got = invoke.invoke(run_, planned, tmp_path, runner=lambda argv, cwd, env: pytest.fail("プランを流した"))

    assert (got.status, got.cause["kind"]) == ("stopped", "approval_stale")


@pytest.mark.parametrize(
    ("step", "outputs", "stale"),
    [
        ("design-pr-review", None, True),
        ("design-pr-review", {"reviewed": None}, True),
        ("design-pr-review", {"reviewed": REVIEWED}, False),
        ("design-review", None, False),
    ],
)
def test_a_design_pr_review_without_the_reviewed_target_stops_as_approval_stale(planned, tmp_path, step, outputs, stale):
    def runner(argv, cwd, env):
        out = result.result("plan", "ok", "終えた", outputs=outputs)
        return subprocess.CompletedProcess(argv, 0, json.dumps(out) + "\n", "")

    run_ = _review_run(planned, "design-pr-review", step, inputs={"design_pr": 12})

    got = invoke.invoke(run_, planned, tmp_path, runner=runner)

    assert (got.status, got.cause["kind"] if got.cause else None) == (("stopped", "approval_stale") if stale else ("ok", None))


NO_REASON = "再レビューが理由を返さなかった"


@pytest.mark.parametrize(
    ("outputs", "shown"),
    [
        ({"reviewed": None, "reviewed_reason": "PR の head が違う"}, "PR の head が違う"),
        ({"reviewed": None, "reviewed_reason": None}, NO_REASON),
        ({"reviewed": None, "reviewed_reason": 1}, NO_REASON),
        ({"reviewed": None}, NO_REASON),
        (None, NO_REASON),
    ],
)
def test_issue_4987_3_approval_stale_tells_why_the_target_is_missing(planned, outputs, shown):
    # #4987 の条件 3: レビューが返した理由を停止の理由に載せる。理由の無い結果（前のバージョン・差し替えた起動）はそのことを載せる
    run_ = _review_run(planned, "design-pr-review", "design-pr-review", inputs={"design_pr": 12})
    got = plan_runs.require_reviewed(run_, plan_runs.StageResult(result.result("plan", "ok", "終えた", outputs=outputs), {}), "plan")
    assert got.cause["kind"] == "approval_stale" and got.cause["detail"].endswith(f": {shown}")


@pytest.mark.parametrize(
    ("first", "second", "shown"),
    [
        ({"reviewed": REVIEWED, "reviewed_reason": None}, {"reviewed": None, "reviewed_reason": "再レビューの理由"}, "再レビューの理由"),
        ({"reviewed": None, "reviewed_reason": "最初の理由"}, {"reviewed": None}, NO_REASON),
        ({"reviewed": REVIEWED, "reviewed_reason": None}, None, NO_REASON),
    ],
    ids=["reason", "no-reason", "no-outputs"],
)
def test_issue_4987_3_the_reason_of_the_second_review_stops_the_stage(planned, tmp_path, monkeypatch, first, second, shown):
    # #4987 の条件 3: 設計の検査の直しの後の再レビューが対象を返せなければ、最初のレビューの値で補わず、再レビューの理由で止まる
    sprint_fixture.with_design_pr_base(monkeypatch, "sprint/x")
    failed = result.stopped("records", "check_failed", "番号の無い行がある")
    checked = result.result("records", "ok", "検査を通った", warnings=["検査の警告"])
    said = {
        "review": [result.result("cross-review", "ok", "収束した", outputs=first)],
        "design-check": [failed, checked],
        "review-fixed": [result.result("cross-review", "ok", "収束した", outputs=second)],
    }
    ran = []

    def said_of(step: str) -> dict:
        ran.append(step)
        return said[step].pop(0) if said.get(step) else result.result("plan", "ok", "終えた")

    def plan_runner(argv, cwd, env):
        out = _flowed(planned, Path(argv[argv.index("next") + 1]), said_of, monkeypatch)
        return subprocess.CompletedProcess(argv, result.code_for(out), result.dumps_line(out) + "\n", "")

    run_ = _review_run(planned, "design-pr-review", "design-pr-review", inputs={"design_pr": 12})
    got = invoke.invoke(run_, planned, tmp_path, runner=plan_runner)

    assert ran.index("review") < ran.index("design-check-fix") < ran.index("review-fixed"), got.report
    assert (got.status, got.cause["kind"]) == ("stopped", "approval_stale")
    assert got.cause["detail"].endswith(f": {shown}")
    assert not got.outputs


FIXED_HEAD = "b" * 40


def _design_review_flow(planned: Path, tmp_path: Path, monkeypatch, *, rejected: tuple[str, ...] = (), failures: int = 1) -> tuple:
    """設計の検査が `failures` 回落ちる設計 PR のレビューを、本物のテンプレートのプランで流し、(工程の結果, 流れたステップ) を返す。

    作業場所のコミットを PR へ送るのは push のステップだけで、`--follow-base` の再レビューは、送った後の head だけを読める。
    `rejected` のステップは 1 回だけ push を拒まれる（直す前の再試行の 1 回も拒む）。"""
    sprint_fixture.with_design_pr_base(monkeypatch, "sprint/x")
    failed = result.stopped("records", "check_failed", "番号の無い行がある")
    checks = [failed] * failures
    heads = {"local": "a" * 40, "pr": "a" * 40}
    refused = {step: 2 for step in rejected}
    ran: list[str] = []

    def said_of(step: str) -> dict:
        ran.append(step)
        if step in ("design-check", "design-check-fixed") and checks:
            return checks.pop(0)
        if step in ("design-check-fix", "fix-push", "fix-push-fixed"):
            heads["local"] = format(len(ran), "040x") if step != "design-check-fix" else FIXED_HEAD
        if step in ("push-fixed", "push"):
            if refused.get(step):
                refused[step] -= 1
                return result.stopped("git", "push_rejected", "拒まれた")
            heads["pr"] = heads["local"]
        if step.startswith("review"):
            read = {**REVIEWED, "head": heads["local"]} if heads["local"] == heads["pr"] else None
            reason = None if read else "PR の head が手元の先頭と違う"
            return result.result("cross-review", "ok", "収束した", outputs={"reviewed": read, "reviewed_reason": reason})
        return result.result("plan", "ok", "終えた")

    def plan_runner(argv, cwd, env):
        out = _flowed(planned, Path(argv[argv.index("next") + 1]), said_of, monkeypatch)
        return subprocess.CompletedProcess(argv, result.code_for(out), result.dumps_line(out) + "\n", "")

    run_ = _review_run(planned, "design-pr-review", "design-pr-review", inputs={"design_pr": 12})
    return invoke.invoke(run_, planned, tmp_path, runner=plan_runner), ran


def test_issue_4987_1_the_review_after_the_design_fix_returns_the_fixed_head(planned, tmp_path, monkeypatch):
    # #4987 の条件 1・2: 検査の直しの後の再レビューは直したコミットを指し、工程は approval_stale にならずに先へ進む
    got, ran = _design_review_flow(planned, tmp_path, monkeypatch)

    assert got.status == "ok", got.report
    assert got.report["outputs"]["reviewed"]["head"] == FIXED_HEAD
    assert ran.index("design-check-fix") < ran.index("push-fixed") < ran.index("review-fixed")


def test_issue_4987_2_the_design_fix_is_pushed_before_the_second_review(planned, tmp_path, monkeypatch):
    # #4987 の条件 2: 直しが 2 回続いても、push の前の検査を通ってから送り、送った head を再レビューする
    got, ran = _design_review_flow(planned, tmp_path, monkeypatch, failures=2)

    assert got.status == "ok", got.report
    first = ran.index("design-check-fixed")
    assert ran[first : ran.index("push-fixed")] == ["design-check-fixed", "design-check-repeat", "design-check-fix", "design-check-fixed"]
    assert ran.index("push-fixed") < ran.index("review-fixed")


def test_issue_4987_1_a_rejected_push_of_the_fix_is_resolved_and_checked_again(planned, tmp_path, monkeypatch):
    # #4987 の条件 1: push-fixed が拒まれたら fix-push-fixed が解消し、push の前の検査からやり直す
    got, ran = _design_review_flow(planned, tmp_path, monkeypatch, rejected=("push-fixed",))

    assert got.status == "ok", got.report
    at = ran.index("fix-push-fixed")
    assert ran[at : at + 4] == ["fix-push-fixed", "design-check-fixed", "push-fixed", "review-fixed"]


def test_issue_4987_1_a_rejected_last_push_reviews_the_new_head(planned, tmp_path, monkeypatch):
    # #4987 の条件 1: 最後の push の拒否を解消してコミットが変われば、新しい head を再レビューしてから終える
    got, ran = _design_review_flow(planned, tmp_path, monkeypatch, rejected=("push",), failures=0)

    assert got.status == "ok", got.report
    at = ran.index("fix-push")
    assert ran[at : at + 5] == ["fix-push", "design-check-fixed", "push-fixed", "review-fixed", "design-check"]
    assert got.report["outputs"]["reviewed"]["head"] != "a" * 40


@pytest.mark.parametrize(("mode", "split"), [("standard", True), ("light", False)])
def test_issue_4987_2_fix_push_gets_the_design_branch_only_when_it_differs(planned, tmp_path, monkeypatch, mode, split):
    # #4987 の条件 2: 2 つの git ref へ送るときだけ、push の拒否を解消する worker に設計 PR のブランチを渡す
    sprint_fixture.with_design_pr_base(monkeypatch, "sprint/x")
    run_ = _review_run(planned, "design-pr-review", "design-pr-review", inputs={"design_pr": 12, "mode": mode})
    invoke.plan_path(run_, tmp_path, planned)
    held = worker_kinds.read_values(tmp_path)

    got = worker_kinds.kind_values("fix-push", held["values"], held["inputs"])

    assert got.get("design_branch") == (f"design/{BRANCH}" if split else None)
