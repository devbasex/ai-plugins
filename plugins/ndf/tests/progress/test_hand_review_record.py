"""工程「ドキュメントレビュー」を手で終えた回答待ちの承認の記録（#5039）。

標準の並び（承認ゲートがドキュメントレビューの終わりにある）で、事象の列を本物の DB に書いて確かめる。
"""

from __future__ import annotations

import importlib.util
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import merge_hub
import pytest
from result_json import last_result

from ndf.adapters.github import Authored
from ndf.core import merge_approval
from ndf.progress import approval_decide, command, design_record, gate, invoke, model, run, store
from ndf.progress.gate import answering, asking, delivery_check, finishing, rechecking, release, targets
from ndf.progress.run_view import APPROVAL_POSTING

ISSUE = 4520
DESIGN = "設計"
DETAIL = "詳細設計"
DESIGN_PR = 7


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lanes = _load("lanes")


@pytest.fixture
def env(repo, st, monkeypatch):
    """作業と GitHub の偽物の `Env`。`finish` が読む GitHub も同じ偽物にする。"""
    # `present` は打った側の環境変数を読むので、実行した人のオーガナイザーへリクエストを書かない
    monkeypatch.delenv("NDF_ORGANIZER_DIR", raising=False)
    values = {**lanes.values(repo, "sprint/s1"), "reviewed": _reviewed(), "design_units": _design_units()}
    calls: list[str] = []
    script: dict[str, list] = {}
    hub = merge_hub.MergeHub()
    hub.pulls_of[8] = merge_hub.pull(8)  # 偽の作業が出すスプリントの PR（リリース承認ゲートの対象）

    def invoker(r, cwd, work_dir, answer):
        calls.append(r.step)
        queued = script.get(r.step)
        return queued.pop(0)(r) if queued else lanes.ok_result(r, values)

    reader = targets.TargetReader(lambda *repo: hub)
    e = run.Env(
        facts=lambda words, ctx, cwd: {w: True for w in words},
        launch=lambda st_, tid, cwd: None,
        invoker=invoker,
        prepare=lambda r, work_dir, cwd: None,
        records=lambda cwd: lanes._NoRecords(),
        sleep=lambda s: None,
        standing=rechecking.standing(reader, st.root),
        confirm=delivery_check.held_check(lambda: hub, repo, reader),
        forget=reader.forget,
    )
    monkeypatch.setattr(finishing, "shared_hub", lambda cwd: lambda: hub)
    # 手で終える操作の MVV 判定は、省かない結果を返す偽物にする
    monkeypatch.setattr(finishing, "judge_invoker", lambda r, cwd, work_dir, answer=None: lanes.ok_result(r, values))
    return SimpleNamespace(env=e, calls=calls, script=script, hub=hub, reader=reader)


def _new(capsys, mode: str = "standard") -> str:
    code = command.main(["new", "s1", "--mode", mode, "--issues", str(ISSUE)])
    out = last_result(capsys.readouterr().out)
    assert code == 0, out
    return out["metrics"]["machine_id"]


def _finish(capsys, repo, tid: str, stage: str, outputs: dict, *, check: bool = False) -> dict:
    path = repo.parent / "outputs.json"
    path.write_text(json.dumps({"steps": [], "summary": f"{stage} を手で行った", "outputs": outputs}))
    extra = [] if check else ["--reason", "手で"]
    finishing.main(["check" if check else "finish", tid, stage, "--output", str(path), *extra])
    return last_result(capsys.readouterr().out)


def _before_design(capsys, repo, tid: str) -> None:
    """設計より前の工程を手で終える。"""
    # 要求と受け入れ条件の工程は要求仕様書のパスを出す（#4735）
    docs = {"requirements_docs": lanes.written_docs(repo, [ISSUE])}
    assert _finish(capsys, repo, tid, "要求と受け入れ条件", docs)["status"] == "ok"
    assert _finish(capsys, repo, tid, "作業場所の用意", {"worktree": str(repo), "branch": "sprint/s1"})["status"] == "ok"


def _state(st, tid: str, stage: str):
    v = run.read(st, tid)
    return v.rows[stage].state if stage in v.rows else None


def _kinds(st, tid: str, stage: str) -> list[str]:
    return [ev.draft.kind for ev in run.read(st, tid).row_events(stage)]


def _next(st, tid, repo, env) -> dict:
    """`ndf progress next` と同じく、待ちへ戻すかを確かめてから 1 手進め、承認ゲートの待ちは質問と route にする。"""
    env.reader.forget()
    observe = answering.github_observe(repo, st.root, reader=env.reader)
    why = gate.recheck(st, tid, observe)
    out = lanes.turn(st, tid, repo, env.env)
    out = gate.present(st, tid, repo, out, observe)
    return command.with_warnings(out, before=[why] if why else [])


_FLAGS = {
    "--head": "head",
    "--material-sha256": "material",
    "--body-sha256": "body",
    "--title-sha256": "title",
    "--presentation": "presentation",
}


def _answer(
    st,
    tid,
    repo,
    env,
    shown: dict,
    value: str = "approved",
    key: str = "k-1",
    notes: Path | None = None,
    post=lambda row: True,
    by: str = "human:reviewer",
) -> dict:
    """提示した route が固定する対象を見て回答する（`ndf answer` と同じ引数）。"""
    argv = shown["routes"][value]["argv"]
    seen = gate.Target(**{_FLAGS[f]: v for f, v in zip(argv, argv[1:]) if f in _FLAGS})
    qid = shown["metrics"]["gate"]["id"]
    env.reader.forget()
    a = gate.Answer(qid, value, "回答", by, key, notes, seen=seen)
    return gate.answer(st, tid, a, answering.github_observe(repo, st.root, reader=env.reader), post)


def _merge(env, head: str = merge_hub.HEAD) -> None:
    env.hub.pulls_of[DESIGN_PR] = merge_hub.pull(DESIGN_PR, head=head, merged=True)


def _stop_design(st, tid: str) -> None:
    """回答を待つ設計の工程を失敗にする（実行中の工程は手で終えられない）。"""
    run._write(st, tid, model.EventDraft("failed", "workflow", DESIGN, payload={"step": None}, rev=1))


REVIEW = "ドキュメントレビュー"
HEAD = "a" * 40


def _reviewed() -> dict:
    return {"repo": "o/r", "pr": DESIGN_PR, "head": HEAD, "base": "main"}


def _design_units() -> dict:
    return {
        "head": HEAD,
        "branch": "sprint/s1",
        "issues": [ISSUE],
        "handling": {str(ISSUE): {"handling": "実装する", "into": None}},
        "omitted": [],
        "limits": {"target": 400, "max": 1000},
        "criteria": {str(ISSUE): 1},
        "units": [],
    }


def _outputs() -> dict:
    return {"reviewed": _reviewed(), "design_units": _design_units(), "mvv_gate": lanes.values(Path("."), "b")["mvv_gate"]}


def _held_review(st, capsys, repo, mode: str, outputs: dict) -> tuple[str, dict]:
    """ドキュメントレビューより前の工程を手で終え、ドキュメントレビューを `outputs` で手で終える。"""
    tid = _new(capsys, mode)
    if mode == "standard":
        docs = {"requirements_docs": lanes.written_docs(repo, [ISSUE])}
        assert _finish(capsys, repo, tid, "要求と受け入れ条件", docs)["status"] == "ok"
    assert _finish(capsys, repo, tid, "作業場所の用意", {"worktree": str(repo), "branch": "sprint/s1"})["status"] == "ok"
    for stage, got in (("設計", {"design_pr": DESIGN_PR}), ("詳細設計", {}), ("計画", {"plan_omitted": []}), ("ドキュメント再構成", {})):
        out = _finish(capsys, repo, tid, stage, got)
        assert out["status"] == "ok", (stage, out)
    return tid, _finish(capsys, repo, tid, REVIEW, outputs)


def _gate_question(shown: dict) -> dict:
    return shown["metrics"]["gate"]


@pytest.mark.parametrize("mode", ["standard", "legacy-refactor"])
def test_a_hand_finished_review_shows_the_approval_material_from_its_outputs(repo, st, env, capsys, mode):
    tid, out = _held_review(st, capsys, repo, mode, _outputs())
    assert out["status"] == "ok", out
    shown = _next(st, tid, repo, env)
    assert shown["status"] == "gate", shown
    gate_info = _gate_question(shown)
    assert (gate_info["kind"], gate_info["head"]) == ("design", HEAD)
    assert gate_info["material_sha256"]


@pytest.mark.parametrize("missing", ["reviewed", "design_units"])
def test_finish_refuses_when_the_record_cannot_be_built_and_names_the_missing_value(repo, st, env, capsys, missing):
    outputs = {k: v for k, v in _outputs().items() if k != missing}
    tid, out = _held_review(st, capsys, repo, "standard", outputs)
    assert out["status"] == "stopped" and missing in out["summary"], out
    kinds = _kinds(st, tid, REVIEW)
    assert "finish_held" not in kinds


def _resets(st, tid: str) -> int:
    return sum(1 for e in run.read(st, tid).row_events(REVIEW) if e.draft.kind == "step_recorded" and e.draft.payload["status"] == "reset")


def test_next_that_restarts_the_stage_drops_the_hand_finished_wait(repo, st, env, capsys, monkeypatch):
    tid, out = _held_review(st, capsys, repo, "standard", _outputs())
    assert out["status"] == "ok", out
    # 記録を持たない回答待ち（記録を載せる前に書いた事象）は、読み取りで記録を組めない
    monkeypatch.setattr(design_record, "HELD_KEY", "gone")
    first = _next(st, tid, repo, env)
    assert "承認の記録を組む値が無い" in first["summary"]
    assert run.step_progress(run.read(st, tid), REVIEW).held_finish is None
    resets = _resets(st, tid)
    assert resets > 0
    second = _next(st, tid, repo, env)
    assert "承認の記録を組む値が無い" not in second["summary"]
    assert _resets(st, tid) == resets


def test_a_reset_of_another_gate_keeps_the_hand_finished_wait(repo, st, env, capsys):
    tid, out = _held_review(st, capsys, repo, "standard", _outputs())
    assert out["status"] == "ok", out
    v = run.read(st, tid)
    other = model.EventDraft(
        "step_recorded", "workflow", REVIEW,
        payload={"step": "docs-ci", "status": "reset", "report": None, "generation": 0, "reason": "別のステップ"}, rev=v.rev,
    )
    run._write(st, tid, other)
    assert run.step_progress(run.read(st, tid), REVIEW).held_finish is not None
