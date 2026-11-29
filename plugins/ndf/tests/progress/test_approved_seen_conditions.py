"""最新の承認が有効かを決める条件（`run.approved_seen` と `gate.approved_head`）の今の振る舞い。

I-002（3 条件 — 閉じるだけの確認・別の PR を見た回答・後に却下の投稿 — を `approval_decide` の関数 1 つにまとめ、
`gate.records.approved_head` と共有する）の前に固定する。両者が今違う点（承認でない最新の回答・数えない MVV 判定の回答）も
そのまま固定し、まとめた後も変わらないことを確かめる。

ステートマシンは本物の DB で作り、承認の回答などの事象は読んだビューの後ろへ足す（GitHub も作業も使わない）。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from result_json import last_result

from ndf.progress import command, gate, model, run, stages
from ndf.progress.run_view import AFTER_RELEASE, APPROVAL_POSTING, NO_RELEASE, REJECTING_KEY, work_root, write_accepted_head

DESIGN = "設計"
DETAIL = "詳細設計"
DEPLOY = "デプロイ"
PR = 7
SEEN = {"repo": "o/r", "pr": PR, "base": "main", "head": "h1", "production": True}


def _answered(stage=DESIGN, gate_kind="design", step="design-gate", answer="approved", seen=SEEN, **extra) -> model.EventDraft:
    payload = {"answer": answer, "by": "human:x", "kind": "listen", "gate": gate_kind, "step": step, "gate_id": "g1", "seen": seen, **extra}
    return model.EventDraft(run.ANSWERED, run.CONDUCTOR, stage, reason="回答", payload=payload, rev=1)


def _outputs(stage=DESIGN, **outputs) -> model.EventDraft:
    return model.EventDraft(stages.OUTPUTS_EVENT, "workflow", stage, payload={"outputs": outputs}, rev=1)


def _posting(stage=DESIGN, rejecting="design") -> model.EventDraft:
    return model.EventDraft(APPROVAL_POSTING, run.CONDUCTOR, stage, payload={REJECTING_KEY: rejecting, "record": "r-1"}, rev=1)


def _waiting(stage=DESIGN, step="design-gate") -> model.EventDraft:
    payload = {"step": step, "status": "waiting", "report": None, "generation": 0}
    return model.EventDraft(run.STEP_EVENT, run.ACTOR, stage, payload=payload, rev=1)


@pytest.fixture
def machine(st, repo, capsys):
    """標準のモードで作ったステートマシンのビューに、事象を足したビューを返す口。"""
    assert command.main(["new", "s1", "--mode", "standard", "--issues", "4520"]) == 0
    tid = last_result(capsys.readouterr().out)["metrics"]["machine_id"]
    base = run.read(st, tid)

    def view(*drafts: model.EventDraft) -> run.View:
        start = base.events[-1].seq
        added = [model.Event(start + i + 1, datetime.now(UTC), d) for i, d in enumerate(drafts)]
        return replace(base, events=[*base.events, *added])

    return view


def _seen(v: run.View, stage=DESIGN, root=None):
    return run.approved_seen(run.StageAnswers(v, stage), root)


def test_the_latest_approval_gives_its_seen_and_its_head(machine, st):
    v = machine(_outputs(design_pr=PR), _answered())
    assert _seen(v, root=st.root) == SEEN
    assert gate.approved_head(v, "design", st.root) == "h1"


def test_the_seen_is_a_copy(machine, st):
    v = machine(_answered())
    got = _seen(v, root=st.root)
    assert got == SEEN and got is not SEEN


def test_without_an_answer_both_are_none(machine, st):
    v = machine()
    assert _seen(v, root=st.root) is None
    assert gate.approved_head(v, "design", st.root) is None


# 条件 1: 工程を閉じるだけの確認（`closes_only`）


@pytest.mark.parametrize("key", [AFTER_RELEASE, NO_RELEASE])
def test_an_answer_that_only_closes_the_stage_is_not_an_approval(machine, st, key):
    v = machine(_answered(DEPLOY, "release", "release-gate", **{key: True}))
    assert _seen(v, DEPLOY, st.root) is None
    assert gate.approved_head(v, "release", st.root) is None


@pytest.mark.parametrize("key", [AFTER_RELEASE, NO_RELEASE])
@pytest.mark.parametrize("value", [False, "true", 1, None])
def test_a_close_flag_that_is_not_true_does_not_close(machine, st, key, value):
    v = machine(_answered(DEPLOY, "release", "release-gate", **{key: value}))
    assert _seen(v, DEPLOY, st.root) == SEEN
    assert gate.approved_head(v, "release", st.root) == "h1"


# 条件 2: 工程の今の対象と違う PR を見た回答（`saw_another_pr`）


def test_an_answer_that_saw_another_pr_is_not_an_approval(machine, st):
    v = machine(_outputs(design_pr=PR + 1), _answered())
    assert _seen(v, root=st.root) is None
    assert gate.approved_head(v, "design", st.root) is None


def test_the_target_pr_may_be_moved_after_the_answer(machine, st):
    v = machine(_answered(), _outputs(design_pr=PR + 1))
    assert _seen(v, root=st.root) is None
    assert gate.approved_head(v, "design", st.root) is None


def test_the_design_gate_reads_design_pr_not_pr(machine, st):
    v = machine(_outputs(pr=PR + 1, design_pr=PR), _answered())
    assert _seen(v, root=st.root) == SEEN
    assert gate.approved_head(v, "design", st.root) == "h1"


@pytest.mark.parametrize("seen", [{**SEEN, "pr": None}, {k: SEEN[k] for k in SEEN if k != "pr"}])
def test_an_answer_whose_pr_is_unknown_is_not_another_pr(machine, st, seen):
    v = machine(_outputs(design_pr=PR + 1), _answered(seen=seen))
    assert _seen(v, root=st.root) == seen
    assert gate.approved_head(v, "design", st.root) == "h1"


def test_a_stage_without_a_target_pr_is_not_another_pr(machine, st):
    v = machine(_answered())
    assert _seen(v, root=st.root) == SEEN
    assert gate.approved_head(v, "design", st.root) == "h1"


# 条件 3: 回答の後に却下か変更要求の投稿を試みた記録（`rejection_posted_after`）


def test_a_rejection_posted_after_the_answer_voids_it(machine, st):
    v = machine(_answered(), _posting())
    assert _seen(v, root=st.root) is None
    assert gate.approved_head(v, "design", st.root) is None


def test_a_rejection_posted_before_the_answer_does_not_void_it(machine, st):
    v = machine(_posting(), _answered())
    assert _seen(v, root=st.root) == SEEN
    assert gate.approved_head(v, "design", st.root) == "h1"


def test_a_rejection_posted_for_another_gate_does_not_void_it(machine, st):
    v = machine(_answered(), _posting(rejecting="release"))
    assert _seen(v, root=st.root) == SEEN
    assert gate.approved_head(v, "design", st.root) == "h1"


def test_a_rejection_posted_on_another_stage_does_not_void_it(machine, st):
    v = machine(_answered(), _posting(stage=DETAIL))
    assert _seen(v, root=st.root) == SEEN
    assert gate.approved_head(v, "design", st.root) == "h1"


def test_a_posting_that_is_not_a_rejection_does_not_void_it(machine, st):
    approving = model.EventDraft(APPROVAL_POSTING, run.CONDUCTOR, DESIGN, payload={"record": "r-1"}, rev=1)
    v = machine(_answered(), approving)
    assert _seen(v, root=st.root) == SEEN
    assert gate.approved_head(v, "design", st.root) == "h1"


# 境界と、対象の値の読み方


def test_an_approval_before_the_question_is_asked_again_is_not_read(machine, st):
    v = machine(_answered(), _waiting())
    assert _seen(v, root=st.root) is None
    assert gate.approved_head(v, "design", st.root) is None


@pytest.mark.parametrize("seen", [None, "h1", ["h1"]])
def test_an_approval_without_a_seen_object_has_no_seen(machine, st, seen):
    v = machine(_answered(seen=seen))
    assert _seen(v, root=st.root) is None
    assert gate.approved_head(v, "design", st.root) is None


def test_a_carried_head_overlays_an_approval_that_is_not_released(machine, st):
    seen = {**SEEN, "production": False}
    v = machine(_answered(seen=seen))
    write_accepted_head(work_root(st.root, v.machine_id), "g1", "h2")
    assert _seen(v, root=st.root) == {**seen, "head": "h2"}
    assert gate.approved_head(v, "design", st.root) == "h2"


@pytest.mark.parametrize("production", [True, None])
def test_a_carried_head_is_not_overlaid_unless_the_approval_is_not_released(machine, st, production):
    seen = {**SEEN, "production": production}
    v = machine(_answered(seen=seen))
    write_accepted_head(work_root(st.root, v.machine_id), "g1", "h2")
    assert _seen(v, root=st.root) == seen
    # 区分で読む側は、本番へ反映されるかを見ずに繰り上げた head を返す
    assert gate.approved_head(v, "design", st.root) == "h2"


# 両者が今違う点（まとめた後も変えない）


def test_a_later_rejection_leaves_the_earlier_approval_to_approved_seen_only(machine, st):
    v = machine(_answered(), _answered(answer="rejected", seen={**SEEN, "head": "h9"}))
    assert _seen(v, root=st.root) == SEEN
    assert gate.approved_head(v, "design", st.root) is None


def test_an_uncounted_mvv_approval_is_read_by_approved_seen_only(machine, st):
    v = machine(_answered(by=model.MVV_SERVICE))
    assert model.mvv_answer_void(v.events[-1].draft.payload, "design")
    assert _seen(v, root=st.root) == SEEN
    assert gate.approved_head(v, "design", st.root) is None


# `gate.approved_head` が最後の回答の head を読む形（I-001: 全回答を組み直さずに読む前に固定する）


def test_the_head_comes_from_the_last_answer_of_the_kind(machine, st):
    v = machine(_answered(seen={**SEEN, "head": "h1"}), _answered(seen={**SEEN, "head": "h2"}))
    assert gate.approved_head(v, "design", st.root) == "h2"


def test_an_answer_of_another_kind_after_it_is_not_read(machine, st):
    v = machine(_answered(), _answered(DEPLOY, "release", "release-gate", seen={**SEEN, "head": "h9"}))
    assert gate.approved_head(v, "design", st.root) == "h1"
    assert gate.approved_head(v, "release", st.root) == "h9"


def test_the_last_answer_of_the_kind_on_another_stage_is_read(machine, st):
    v = machine(_answered(), _answered(DETAIL, seen={**SEEN, "head": "h3"}))
    assert gate.approved_head(v, "design", st.root) == "h3"


@pytest.mark.parametrize("answer", ["rejected", "changes_requested", "other"])
def test_a_last_answer_that_is_not_an_approval_gives_none(machine, st, answer):
    v = machine(_answered(answer=answer))
    assert gate.approved_head(v, "design", st.root) is None


@pytest.mark.parametrize("head", [None, ""])
def test_an_approval_without_a_head_gives_none(machine, st, head):
    v = machine(_answered(seen={**SEEN, "head": head}))
    assert gate.approved_head(v, "design", st.root) is None


def test_an_approval_whose_seen_has_no_head_key_gives_none(machine, st):
    v = machine(_answered(seen={k: SEEN[k] for k in SEEN if k != "head"}))
    assert gate.approved_head(v, "design", st.root) is None


def test_a_head_that_is_not_a_string_is_given_as_a_string(machine, st):
    v = machine(_answered(seen={**SEEN, "head": 5}))
    assert gate.approved_head(v, "design", st.root) == "5"


def test_without_a_root_the_carried_head_is_not_read(machine, st):
    v = machine(_answered())
    write_accepted_head(work_root(st.root, v.machine_id), "g1", "h2")
    assert gate.approved_head(v, "design") == "h1"


@pytest.mark.parametrize("gate_id", [None, ""])
def test_without_a_gate_id_the_carried_head_is_not_read(machine, st, gate_id):
    v = machine(_answered(gate_id=gate_id))
    write_accepted_head(work_root(st.root, v.machine_id), "g1", "h2")
    assert gate.approved_head(v, "design", st.root) == "h1"


def test_the_carried_head_is_read_by_the_last_answers_gate_id(machine, st):
    v = machine(_answered(), _answered(gate_id="g2", seen={**SEEN, "head": "h3"}))
    root = work_root(st.root, v.machine_id)
    write_accepted_head(root, "g1", "h2")
    assert gate.approved_head(v, "design", st.root) == "h3"
    write_accepted_head(root, "g2", "h4")
    assert gate.approved_head(v, "design", st.root) == "h4"


def test_a_carried_head_does_not_revive_a_void_answer(machine, st):
    v = machine(_answered(), _posting())
    write_accepted_head(work_root(st.root, v.machine_id), "g1", "h2")
    assert gate.approved_head(v, "design", st.root) is None


def test_a_carried_head_does_not_revive_a_rejection(machine, st):
    v = machine(_answered(answer="rejected"))
    write_accepted_head(work_root(st.root, v.machine_id), "g1", "h2")
    assert gate.approved_head(v, "design", st.root) is None
