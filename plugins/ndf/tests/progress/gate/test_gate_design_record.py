"""承認ゲートと承認の記録のつなぎ（docs/specifications/ndf-review-units-file-and-design-gate.md の「承認の記録」）。

配る standard の定義でステートマシンを流す。設計承認ゲートは工程「ドキュメントレビュー」にある。
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import git_sandbox
import pytest

from ndf.adapters.git import Git
from ndf.contracts import result
from ndf.progress import approval_decide, definition, gate, invoke, model, run, run_view, stage_inputs
from ndf.progress import design_record as dr
from ndf.progress.gate import finishing

REVIEW = "ドキュメントレビュー"
PR = 4565
HEAD_STEPS = ["design-pr-review", "units-check", "docs-ci", "design-mvv", "design-reading"]
SKIP_WHY = ["進め方 normal は承認ゲートを MVV 判定で省かない"]


def _load_lanes():
    """レーンの部品（tests/progress/lanes.py。偽の作業の結果）。"""
    spec = importlib.util.spec_from_file_location("lanes", Path(__file__).parents[1] / "lanes.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _unit_doc(*issues: int) -> dict:
    tasks = [
        {"id": f"T{i}", "title": "作業", "files": [f"{n}.py"], "lines": 10, "criteria": [], "after": [], "issue": n}
        for i, n in enumerate(issues, 1)
    ]
    units = [{"name": f"単位{issues[0]}", "tasks": [t["id"] for t in tasks], "after": []}]
    return {"version": 1, "issues": list(issues), "tasks": tasks, "units": units}


def _unit_item(name: str, issue: int, order: int) -> dict:
    return {
        "kind": "unit",
        "file": f"issues/issue-{issue}-plan.units.json",
        "name": name,
        "order": order,
        "merge": order,
        "after": [],
        "issues": [issue],
        "tasks": [{"id": "T1", "issue": issue}],
        "criteria": [f"{issue}:1"],
        "lines": 10,
        "touches": [f"{issue}.py"],
    }


@pytest.fixture
def work(repo):
    """単位のファイル（課題 7・8）をコミットしたスプリントの作業場所。HEAD の SHA を持つ。"""
    (repo / "issues").mkdir()
    for n in (7, 8):
        (repo / "issues" / f"issue-{n}-plan.units.json").write_text(json.dumps(_unit_doc(n)), encoding="utf-8")
    git_sandbox.sh(repo, "add", "-A", identity=True)
    git_sandbox.sh(repo, "commit", "-q", "-m", "c", identity=True)
    return Git(repo).run("rev-parse", "HEAD").strip()


class Fake:
    """作業の偽物。ステップごとの outputs を返し、`script[ステップ]` があればその結果を返す。"""

    def __init__(self, repo, head: str, review_steps: set[str], lanes) -> None:
        self.review_steps, self.lanes = review_steps, lanes
        self.reviewed = {"repo": "o/r", "pr": PR, "head": head, "base": "main"}
        self.units = {
            "head": head,
            "branch": "sprint/s1",
            "issues": [7, 8],
            "handling": {str(n): {"handling": "実装する", "into": None} for n in (7, 8)},
            "omitted": [],
            "limits": {"target": 400, "max": 1000},
            "criteria": {"7": 1, "8": 1},
            "units": [_unit_item("単位7", 7, 1), _unit_item("単位8", 8, 2)],
        }
        self.mvv = {"gate": "design", "skip": False, "verdict": None, "why": SKIP_WHY}
        self.values = {**lanes.values(repo, "sprint/s1"), "design_pr": PR}
        self.calls: list[invoke.StageRun] = []
        self.script: dict[str, invoke.StageResult] = {}

    def __call__(self, r, cwd, work_dir, answer):
        if r.step not in self.review_steps:
            return self.lanes.ok_result(r, self.values)
        self.calls.append(r)
        if r.step in self.script:
            return self.script.pop(r.step)
        outputs = {
            "design-pr-review": {"reviewed": self.reviewed},
            "units-check": {"design_units": self.units},
            "design-mvv": {"mvv_gate": self.mvv},
        }
        out = outputs[r.step] if r.step in outputs else None
        warnings = ["W1 単位8: 目安を超える"] if r.step == "units-check" else None
        return invoke.finished(r, result.result("plan", "ok", f"{r.step} を終えた", outputs=out, warnings=warnings))

    def record(self) -> dict:
        return dr.build(self.reviewed, self.units)


@pytest.fixture
def machine(monkeypatch, repo, work, st, env, lane_sprint, flow):
    """レーンにあるステートマシンを、配る定義で作り、偽の作業と合わせて返す。"""
    review = definition.load_definition("standard").stage(REVIEW)
    fake = Fake(repo, work, {step.id for step in review.steps}, _load_lanes())
    _, tid = lane_sprint("--issues", "7", "8")
    fenv = run.Env(**{**vars(env), "invoker": fake, "standing": _unread})
    return SimpleNamespace(tid=tid, fake=fake, env=fenv, head=work, turn=lambda: flow.turn(tid, fenv))


def _unread(v, gate_kind, pr, answered) -> approval_decide.Standing:
    """対象を読まない偽の作業の照らす口。記録した承認を有効な先の承認として使わない（#4520 の先の承認の再利用の前の扱い）。"""
    return approval_decide.Standing(["対象を読まない偽の作業"], False)


def _observe(m, **change):
    """今の設計 PR を読む口（`change` で head・base などを差し替える）。"""

    def observe(q, *, material=True, config=False):
        got = {**m.fake.reviewed, **change}
        return gate.Target(got["head"], None, got["repo"], got["pr"], got["base"], False)

    return observe


def _done(st, tid, stage: str = REVIEW) -> list[str]:
    return list(run.step_progress(run.read(st, tid), stage).done)


def _answers(st, tid) -> list[dict]:
    return [run.event_payload(e) for e in run.read(st, tid).events if e.draft.kind == run.ANSWERED]


def _present(st, tid, repo, observe):
    v = run.read(st, tid)
    return gate.present(st, tid, repo, run.report(v, run.decide(v)), observe)


def _answer(st, tid, observe, value: str = "approved", key: str = "k1", **extra):
    q = gate.waiting(run.read(st, tid))
    seen = observe(q)
    a = gate.Answer(q.id, value, "理由", "human:reviewer", key, seen=gate.Target(seen.head), **extra)
    return gate.answer(st, tid, a, observe)


def test_the_reading_is_started_with_the_design_pr_at_first_and_after_a_retry(st, machine, capsys):
    """設計 PR の head は作業場所のブランチと違うので、どちらの起動も工程が持つ番号で PR を決める（#4912 の決定 6）。"""
    machine.fake.script["design-reading"] = invoke.StageResult(result.stopped("script", "incomplete", "欠けがある"), {})
    machine.turn()
    assert finishing.main(["retry", machine.tid, REVIEW, "--reason", "直した"]) == 0, capsys.readouterr().out
    machine.turn()

    argvs = [c.args["argv"] for c in machine.fake.calls if c.step == "design-reading"]
    assert [a[a.index("--pr") + 1] for a in argvs] == [str(PR)] * 2


# --- 承認資料と質問 ------------------------------------------------------------------------------


def test_the_material_has_the_unit_table_the_warnings_and_the_reviewed_pr(st, repo, machine):
    machine.fake.units["omitted"] = [9]
    machine.fake.units["issues"] = [7, 8, 9]
    machine.turn()

    shown = _present(st, machine.tid, repo, _observe(machine))

    assert (shown["status"], shown["metrics"]["gate"]["pr"]) == ("gate", PR)
    text = open(shown["presentation_path"], encoding="utf-8").read()
    for word in ("## レビューの単位", "単位7", "単位8", "W1 単位8: 目安を超える", "実装計画を省いた課題", "#9"):
        assert word in text, word


@pytest.mark.parametrize("change", [{"head": "b" * 40}, {"base": "sprint/x"}, {"pr": 1}])
def test_a_pr_that_moved_after_the_review_is_not_presented(st, repo, machine, change):
    machine.turn()

    shown = _present(st, machine.tid, repo, _observe(machine, **change))

    assert shown["status"] == "ok" and shown["next"]["argv"][1:3] == ["progress", "next"], shown
    assert "presentation_path" not in shown
    assert _done(st, machine.tid) == []
    assert run.decide(run.read(st, machine.tid)).step.id == "design-pr-review"


def test_outputs_that_cannot_make_a_record_are_not_presented(st, repo, machine):
    machine.fake.units["head"] = "b" * 40
    machine.turn()

    shown = _present(st, machine.tid, repo, _observe(machine))

    assert shown["status"] == "ok" and "design_units.head" in shown["summary"]
    assert _done(st, machine.tid) == []


def test_a_pr_that_cannot_be_read_keeps_the_gate_waiting(st, repo, machine):
    machine.turn()

    with pytest.raises(model.Refused):
        _present(st, machine.tid, repo, gate.no_observe)
    with pytest.raises(model.Refused):
        _answer(st, machine.tid, gate.no_observe)

    assert _done(st, machine.tid) == HEAD_STEPS
    assert _answers(st, machine.tid) == []


# --- 回答 ----------------------------------------------------------------------------------------


def test_the_approval_carries_the_record(st, machine):
    machine.turn()

    _answer(st, machine.tid, _observe(machine))

    record = machine.fake.record()
    assert _answers(st, machine.tid)[-1][dr.TARGET_KEY] == record
    v = run.read(st, machine.tid)
    assert dr.approved_of(v) == record
    assert run.approved_seen(run_view.StageAnswers(v, REVIEW), st.root)[dr.TARGET_KEY] == record


@pytest.mark.parametrize("change", [{"head": "b" * 40}, {"base": "sprint/x"}])
def test_an_answer_to_a_moved_pr_is_not_written_and_the_review_starts_over(st, machine, change):
    machine.turn()

    with pytest.raises(model.Refused, match="progress next"):
        _answer(st, machine.tid, _observe(machine, **change))

    assert _answers(st, machine.tid) == []
    assert _done(st, machine.tid) == []
    assert run.step_progress(run.read(st, machine.tid), REVIEW).waiting is None


def test_dropping_an_issue_narrows_the_record(st, machine):
    machine.turn()

    _answer(st, machine.tid, _observe(machine), drop=(8,))

    record = _answers(st, machine.tid)[-1][dr.TARGET_KEY]
    assert record["targets"]["issues"] == [7]
    assert [u["name"] for u in record["units"]] == ["単位7"]


def test_dropping_one_side_of_a_merged_issue_is_refused(st, machine):
    machine.fake.units["handling"]["8"] = {"handling": "マージする", "into": 7}
    machine.turn()

    with pytest.raises(model.Refused, match="分け直す"):
        _answer(st, machine.tid, _observe(machine), drop=(8,))

    assert _answers(st, machine.tid) == []
    assert _done(st, machine.tid) == HEAD_STEPS


@pytest.mark.parametrize("change", [{"head": "b" * 40}, {"base": "sprint/x"}])
def test_a_move_after_the_approval_starts_the_review_over(st, machine, change):
    machine.turn()
    _answer(st, machine.tid, _observe(machine), drop=(8,))

    why = gate.recheck(st, machine.tid, _observe(machine, **change))

    assert why is not None
    assert _done(st, machine.tid) == []
    v = run.read(st, machine.tid)
    assert v.context()["issues"] == [7, 8]
    assert run.step_progress(v, REVIEW).waiting is None
    assert run.decide(v).step.id == "design-pr-review"


@pytest.mark.parametrize("change", [{"head": "b" * 40}, {"base": "sprint/x"}])
def test_a_rejection_stops_the_sprint_even_if_the_pr_moved_afterwards(st, machine, change):
    machine.turn()
    _answer(st, machine.tid, _observe(machine), "rejected")

    assert gate.recheck(st, machine.tid, _observe(machine, **change)) is None
    machine.turn()

    assert run.decide(run.read(st, machine.tid)).action == run.Action.FAILED


def test_a_change_request_returns_to_the_review_when_it_is_answered(st, machine, tmp_path):
    machine.turn()
    notes = tmp_path / "notes.md"
    notes.write_text("直す", encoding="utf-8")

    _answer(st, machine.tid, _observe(machine), "request_changes", notes=notes)

    v = run.read(st, machine.tid)
    assert _done(st, machine.tid) == []
    assert run.step_progress(v, REVIEW).notes == "直す"
    assert run.decide(v).step.id == "design-pr-review"


def test_an_unchanged_pr_is_not_reset_after_the_approval(st, machine):
    machine.turn()
    _answer(st, machine.tid, _observe(machine))

    assert gate.recheck(st, machine.tid, _observe(machine)) is None
    assert _done(st, machine.tid) == HEAD_STEPS


# --- MVV 判定で省く回答 ----------------------------------------------------------------------------


def _skipping(m, **change) -> None:
    target = {**m.fake.reviewed, "production": False, **change}
    m.fake.mvv = {"gate": "design", "skip": True, "verdict": None, "why": [], "holds": [], "pr": PR, "head": m.head, "target": target}


def test_the_mvv_answer_carries_the_record(st, machine):
    _skipping(machine)

    machine.turn()

    assert _answers(st, machine.tid)[-1][dr.TARGET_KEY] == machine.fake.record()


@pytest.mark.parametrize("change", [{"base": "sprint/x"}, {"head": "b" * 40}, {"repo": "o/other"}])
def test_a_judgement_of_another_target_does_not_skip_the_gate(st, machine, change):
    _skipping(machine, **change)

    machine.turn()

    assert _answers(st, machine.tid) == []
    assert _done(st, machine.tid) == []


# --- approval_stale ------------------------------------------------------------------------------


def _stale(step: str) -> invoke.StageResult:
    return invoke.StageResult(result.stopped("plan", "approval_stale", f"{step}: HEAD が違う"), {})


def _fail_and_retry(st, machine, step: str) -> None:
    v = run.read(st, machine.tid)
    assert run.decide(v).action == run.Action.FAILED
    assert _done(st, machine.tid) == []
    run.append(
        st, machine.tid, lambda now: [model.EventDraft(run_view.RETRY_EVENT, run.CONDUCTOR, REVIEW, reason="approval_stale", rev=now.rev)]
    )
    machine.fake.calls.clear()
    machine.turn()
    assert machine.fake.calls[0].step == "design-pr-review", step


@pytest.mark.parametrize("step", ["design-pr-review", "units-check", "docs-ci", "design-mvv"])
def test_a_stale_check_returns_to_the_review(st, machine, step):
    machine.fake.script[step] = _stale(step)

    machine.turn()

    _fail_and_retry(st, machine, step)


def test_a_stale_merge_returns_to_the_review(st, machine):
    machine.turn()
    _answer(st, machine.tid, _observe(machine))
    machine.fake.script["design-merge-approved"] = _stale("design-merge-approved")

    machine.turn()

    _fail_and_retry(st, machine, "design-merge-approved")


def test_a_stale_merge_found_before_the_start_returns_to_the_review(st, machine, flow):
    # マージが次のステップの工程を始め直すと、起動の前の差し込みの組み立てが承認の記録の欠けを先に見つける
    machine.turn()
    _answer(st, machine.tid, _observe(machine))
    machine.fake.script["design-merge-approved"] = invoke.StageResult(result.stopped("plan", "precondition", "前提が無い"), {})
    machine.turn()
    run.append(st, machine.tid, lambda now: [model.EventDraft(run_view.RETRY_EVENT, run.CONDUCTOR, REVIEW, reason="直した", rev=now.rev)])

    def prepare(r, work_dir, cwd):
        raise invoke.ApprovalRecordMissing("承認の記録が無い")

    machine.fake.calls.clear()

    def launch(st_, tid, cwd):
        pytest.fail("作業を起動した")

    out = flow.turn(machine.tid, dataclasses.replace(machine.env, prepare=prepare, launch=launch))

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "approval_stale")
    assert machine.fake.calls == []
    _fail_and_retry(st, machine, "design-merge-approved")


# --- 入力の組み立て ------------------------------------------------------------------------------


def test_the_steps_get_the_carried_values_and_the_machine_id(monkeypatch, st, repo, machine):
    held = run_view.View.context
    # 前の回の値が文脈にあっても、ステップへは渡さない
    monkeypatch.setattr(run_view.View, "context", lambda v: {**held(v), "reviewed": {"pr": 1}, "design_units": None})

    machine.turn()

    inputs = {c.step: c.inputs for c in machine.fake.calls}
    assert "reviewed" not in inputs["design-pr-review"] and "design_units" not in inputs["design-pr-review"]
    assert inputs["units-check"]["reviewed"] == machine.fake.reviewed
    assert inputs["docs-ci"]["design_units"] == machine.fake.units
    extras = {c.step: dict(c.env_extra) for c in machine.fake.calls}
    assert extras["units-check"] == {"NDF_MACHINE_ID": machine.tid}
    assert extras["docs-ci"] == {}
    # `ndf records mvv gate --machine` も同じ入力を組む
    got = stage_inputs.stage_inputs_of(repo, machine.tid, "design-mvv")
    assert (got["reviewed"], got["design_units"]) == (machine.fake.reviewed, machine.fake.units)


def test_a_script_step_passes_the_extra_environment_to_its_child(tmp_path):
    seen = {}

    def runner(argv, cwd, env):
        seen.update(env)
        return SimpleNamespace(stdout=json.dumps(result.result("plan", "ok", "終えた")), returncode=0)

    call = invoke.StageRun(invoke.SCRIPT, "ndf", {}, (), "none", "design-sync", {"argv": ["ndf"]}, env_extra={"NDF_MACHINE_ID": "m1"})
    invoke.invoke(call, tmp_path, tmp_path, runner=runner)

    assert seen["NDF_MACHINE_ID"] == "m1"
