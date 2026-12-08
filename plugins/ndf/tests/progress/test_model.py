"""ステートマシンの型と純粋な判断（受け入れ条件 2・3・5・10）。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from ndf.progress import definition, folding, model, stages

AT = datetime(2026, 11, 14, tzinfo=UTC)


def _events(*drafts: model.EventDraft) -> list[model.Event]:
    out = []
    for i, d in enumerate(drafts, 1):
        out.append(model.Event(i, AT, model.EventDraft(**{**vars(d), "state": model.resulting_state("sprint", d)})))
    return out


def _d(kind: str, actor: str, row: str | None = "実装", reason: str | None = None, state: str | None = None) -> model.EventDraft:
    return model.EventDraft(kind, actor, row, state=state, reason=reason, rev=1)


def test_machine_id_is_stable_and_separates_repositories():
    assert model.machine_id("sprint", "git@x:a/b.git", "s1") == model.machine_id("sprint", "git@x:a/b.git", "s1")
    assert model.machine_id("sprint", "git@x:a/b.git", "s1") != model.machine_id("sprint", "git@x:a/c.git", "s1")
    assert model.machine_id("sprint", "r", "s1").startswith("sprint:") and model.machine_id("sprint", "r", "s1").endswith(":s1")


def test_fold_keeps_the_latest_state_per_row_and_skips_stateless_events():
    events = _events(
        _d("created", "conductor"),
        _d("started", "workflow"),
        _d("outputs_recorded", "workflow"),
        _d("finished", "workflow"),
    )
    rows = model.fold(events, 1)
    assert rows["実装"].state == "finished" and rows["実装"].seq == 4
    assert model.fold(events, 2) == {}


def test_six_row_states_follow_the_transitions():
    rows: dict[str, model.RowState] = {}
    for seq, draft in enumerate(
        [_d("created", "conductor"), _d("started", "workflow"), _d("failed", "workflow"), _d("retry", "conductor", reason="直した")], 1
    ):
        model.check_event("sprint", rows, "running", draft)
        rows = model.apply("sprint", rows, draft, seq)
    assert rows["実装"].state == "pending"
    assert set(model.table()["row_states"]["sprint"]) == {"pending", "running", "finished", "failed", "disabled", "cancelled"}


def test_running_row_cannot_be_disabled():
    rows = {"実装": model.RowState("running", 2, AT)}
    with pytest.raises(model.Refused, match="実行中"):
        model.check_event("sprint", rows, "running", _d("disabled", "conductor", reason="止める"))


def test_operations_need_a_reason():
    rows = {"実装": model.RowState("pending", 1, AT)}
    for kind in ("disabled", "manual_finished", "cancelled"):
        with pytest.raises(model.Refused, match="理由が要る"):
            model.check_event("sprint", rows, "running", _d(kind, "conductor", reason="  "))


def test_only_the_table_owner_writes_sprint_states():
    # 受け入れ条件 10: オーガナイザーと耐久ワークフローはスプリントのステートマシンの状態を書けない（I6）
    rows = {"実装": model.RowState("pending", 1, AT)}
    for actor in ("organizer", "durable"):
        with pytest.raises(model.Refused, match="書けない"):
            model.check_event("sprint", rows, "running", _d("disabled", actor, reason="止める"))
    with pytest.raises(model.Refused, match="書けない"):
        model.check_event("sprint", rows, "running", _d("started", "conductor"))
    model.check_event("sprint", {"実装": model.RowState("running", 2, AT)}, "running", _d("answered", "organizer"))


def test_finished_or_cancelled_table_takes_no_more_events():
    events = _events(_d("created", "conductor"), _d("cancelled", "conductor", row=None, reason="やめる"))
    whole = model.table_state("sprint", events)
    assert whole == "cancelled"
    with pytest.raises(model.Refused, match="中止"):
        model.check_event("sprint", model.fold(events, 1), whole, _d("enabled", "conductor", reason="戻す"))


def test_sprint_events_need_a_revision_and_the_right_scope():
    with pytest.raises(model.Refused, match="改訂"):
        model.check_event("sprint", {}, "running", model.EventDraft("created", "conductor", "実装"))
    with pytest.raises(model.Refused, match="全体の事象"):
        model.check_event("sprint", {}, "running", _d("completed", "workflow"))
    with pytest.raises(model.Refused, match="行のキー"):
        model.check_event("sprint", {}, "running", _d("started", "workflow", row=None))
    with pytest.raises(model.Refused, match="無い"):
        model.check_event("sprint", {}, "running", _d("no_such", "conductor"))


def test_carried_takes_its_state_from_the_draft():
    with pytest.raises(model.Refused, match="状態は"):
        model.check_event("sprint", {}, "running", _d("carried", "conductor", state="running"))
    model.check_event("sprint", {}, "running", _d("carried", "conductor", state="finished"))


def test_lane_rows_have_their_own_states():
    rows = {"1": model.RowState("running", 3, AT)}
    model.check_event("lane", rows, None, model.EventDraft("row_ended", "workflow", "1", state="completed"))
    with pytest.raises(model.Refused):
        model.check_event("lane", rows, None, model.EventDraft("row_ended", "workflow", "1", state="finished"))
    assert model.table_state("lane", []) is None


def test_enablement_priority_is_sprint_then_project_then_definition():
    snap = definition.load_definition("standard")
    facts = dict.fromkeys(
        [
            "code_in_diff",
            "code_in_unreviewed_diff",
            "docs_only_diff",
            "behavior_docs_in_diff",
            "ci_declared",
            "tests_verifiable",
            "prod_branch",
            "release_record",
            "retro_enabled",
            "design_pr",
        ],
        True,
    )
    facts["code_in_diff"] = False
    declared = {"リファクタリング": {"enabled": True, "reason": ""}, "振り返り": {"enabled": False, "reason": "プロジェクトで止めている"}}
    got = stages.resolve_enabled(snap, facts, declared, {"振り返り": "このスプリントでは止める"})
    assert got["振り返り"] == stages.Enablement(False, "このスプリントでは止める", "sprint")
    assert got["リファクタリング"] == stages.Enablement(True, None, "project")
    assert stages.resolve_enabled(snap, facts, {}, {})["リファクタリング"] == stages.Enablement(False, "code_in_diff", "definition")
    assert stages.resolve_enabled(snap, None, {}, {})["リファクタリング"].enabled


def test_refactoring_suspension_is_a_ndf_settings():
    # 受け入れ条件 3: リファクタリングの停止は .ndf/project.json の設定で表す
    snap = definition.load_definition("standard")
    declared = {"リファクタリング": {"enabled": False, "reason": "#1142 の作り直しの間は止める"}}
    assert stages.resolve_enabled(snap, None, declared, {})["リファクタリング"] == stages.Enablement(
        False, "#1142 の作り直しの間は止める", "project"
    )


def test_progress_table_contract_is_consistent():
    table = model.table()
    assert set(table["gates"]) == {"design", "release"}
    assert model.branch_prefix("sprint") == "sprint/"
    assert model.label("disabled") == "無効"


@pytest.mark.parametrize("state", ["pending", "running", "failed", "finished"])
def test_a_stage_can_be_reopened_with_a_reason(state):
    rows = {"実装": model.RowState(state, 1, AT)}
    model.check_event("sprint", rows, "running", _d("reopened", "conductor", reason="変更を求められた"))
    assert model.apply("sprint", rows, _d("reopened", "conductor", reason="r"), 2)["実装"].state == "pending"
    with pytest.raises(model.Refused, match="理由が要る"):
        model.check_event("sprint", rows, "running", _d("reopened", "conductor", reason=" "))


@pytest.mark.parametrize("state", ["disabled", "cancelled"])
def test_disabled_and_cancelled_stages_are_not_reopened(state):
    with pytest.raises(model.Refused, match="書けない"):
        model.check_event("sprint", {"実装": model.RowState(state, 1, AT)}, "running", _d("reopened", "conductor", reason="r"))


def _reopened_events() -> list[model.Event]:
    def outputs(row, values):
        return model.EventDraft("outputs_recorded", "workflow", row, payload={"outputs": values}, rev=1)

    return _events(
        outputs("設計", {"design_pr": 7, "issues": [1]}),
        outputs("実装", {"gathered": "a"}),
        _d("reopened", "conductor", row="設計", reason="r"),
        _d("reopened", "conductor", row="設計", reason="r"),
    )


def test_outputs_before_a_reopen_leave_the_context_except_the_issues():
    events = _reopened_events()
    assert stages.recorded_outputs(events, 1) == [{"issues": [1]}, {"gathered": "a"}]


def test_each_reopen_advances_the_generation_and_drops_the_progress():
    prog = folding.StepProgress(done={"design": {}}, retries=2, failed=True)
    for ev in _reopened_events():
        prog.see(ev)
    assert (prog.generation, prog.done, prog.retries, prog.failed) == (2, {}, 0, False)


def test_repo_machine_is_one_per_repository_and_takes_only_its_own_events_without_a_revision():
    """リポジトリごとの記録（階層 repo）は工程も状態も持たず、定義の改訂の無い事象を書ける（#5300 の決定 5）。"""
    assert model.repo_machine_id("git@x:a/b.git") == model.machine_id(model.REPO_LEVEL, "git@x:a/b.git", model.REPO_ISSUES)
    assert model.repo_machine_id("git@x:a/b.git") != model.repo_machine_id("git@x:a/c.git")
    assert model.table_state(model.REPO_LEVEL, []) is None
    refused = model.EventDraft("issues_refused", "conductor", None, payload={"key": "k"})
    model.check_event(model.REPO_LEVEL, {}, None, refused)
    model.check_event(model.REPO_LEVEL, {}, None, model.EventDraft("issues_purged", "conductor", None, payload={}))
    with pytest.raises(model.Refused):
        model.check_event(model.REPO_LEVEL, {}, None, model.EventDraft("issues_answered", "conductor", None, rev=1))
    with pytest.raises(model.Refused):
        model.check_event(model.REPO_LEVEL, {}, None, model.EventDraft("issues_refused", "workflow", None))


def test_issues_answered_is_a_sprint_table_event_and_cannot_follow_the_end_of_the_sprint():
    answered = model.EventDraft("issues_answered", "conductor", None, payload={"value": "approved"}, rev=1)
    model.check_event("sprint", {}, "running", answered)
    with pytest.raises(model.Refused):
        model.check_event("sprint", {}, "completed", answered)
