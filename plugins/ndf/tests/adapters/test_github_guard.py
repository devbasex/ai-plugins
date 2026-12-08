"""承認に結び付いた通常のマージの、送る直前の保護の判定（#4990 の決定 6）。応答の dict を受ける純粋な関数を代役なしで確かめる。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

import pytest

from ndf.adapters import github_guard as gm
from ndf.adapters import github_merge

HEAD = "a" * 40
NOW = 1_800_000_000.0
ACTIONS = 15368
OTHER_APP = 99


def _iso(seconds_before: float) -> str:
    return datetime.fromtimestamp(NOW - seconds_before, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _run(
    name: str,
    conclusion: Optional[str] = "SUCCESS",
    *,
    rid: int = 1,
    status: str = "COMPLETED",
    at: Optional[str] = None,
    required: bool = False,
) -> dict:
    return {
        "databaseId": rid,
        "name": name,
        "status": status,
        "conclusion": conclusion if status == "COMPLETED" else None,
        "completedAt": at if at is not None else _iso(3600),
        "isRequired": required,
    }


def _suite(
    runs: list[dict],
    *,
    sid: int = 1,
    app: int = ACTIONS,
    workflow: Optional[int] = 1,
    event: Optional[str] = "pull_request",
    created: str = "2027-01-15T07:00:00Z",
) -> dict:
    run = {"event": event, "workflow": {"databaseId": workflow}} if workflow is not None else None
    return {"databaseId": sid, "createdAt": created, "app": {"databaseId": app}, "workflowRun": run, "checkRuns": {"nodes": runs}}


def _status(name: str, state: str = "SUCCESS", *, at: Optional[str] = None, required: bool = False) -> dict:
    return {"context": name, "state": state, "createdAt": at if at is not None else _iso(3600), "isRequired": required}


def _commit(*suites: dict, statuses: tuple[dict, ...] = ()) -> dict:
    return {"oid": HEAD, "checkSuites": {"nodes": list(suites)}, "status": {"contexts": list(statuses)}}


def _verdict(req: "gm.RequiredCheck", commit: dict) -> Optional[tuple[str, str]]:
    return gm.check_verdict(req, gm.results_by_name(gm.chosen_results(commit)), NOW)


def _bpr(**fields: Any) -> dict:
    base = {
        "requiresStatusChecks": False, "requiresStrictStatusChecks": False, "requiredStatusChecks": [],
        "requiresApprovingReviews": False, "requiredApprovingReviewCount": 0, "requiresCodeOwnerReviews": False,
        "requireLastPushApproval": False, "requiresLinearHistory": False, "requiresDeployments": False,
        "requiresCommitSignatures": False, "requiresConversationResolution": False, "restrictsPushes": False, "lockBranch": False,
    }  # fmt: skip
    return {**base, **fields}


def _repo(bpr: Optional[dict] = None) -> dict:
    return {"protection": {"branchProtectionRule": bpr}}


def _branch(protected: bool = False, enabled: bool = False, **protection: Any) -> dict:
    return {"protected": protected, "protection": {"enabled": enabled, **protection}}


def _view(rules: tuple[dict, ...] = (), branch: Optional[dict] = None) -> "gm.RuleView":
    return gm.RuleView(rules, branch if branch is not None else _branch())


def _required_rule(*checks: tuple[str, Optional[int]], source: str = "o/r") -> dict:
    params = [{"context": c, **({"integration_id": a} if a is not None else {})} for c, a in checks]
    return {"type": "required_status_checks", "ruleset_source": source, "parameters": {"required_status_checks": params}}


def _review_rule(count: int, **extra: Any) -> dict:
    return {"type": "pull_request", "parameters": {"required_approving_review_count": count, **extra}}


# 規則の種類による扱い・従来の保護との重ね方（`required_of`）


def test_4990_rulesets_of_org_and_repo_add_their_required_checks() -> None:
    view = _view((_required_rule(("ci", None), source="org"), _required_rule(("lint", ACTIONS), source="o/r")))
    req = gm.required_rules(view, _repo())
    assert req is not None
    assert set(req.checks) == {gm.RequiredCheck("ci", None), gm.RequiredCheck("lint", ACTIONS)}
    assert req.approvals is None and req.unverifiable == () and req.fine == ()


def test_4990_two_pull_request_rules_take_the_larger_count() -> None:
    req = gm.required_rules(_view((_review_rule(2), _review_rule(1))), _repo())
    assert req is not None and req.approvals == 2


def test_4990_classic_count_takes_the_larger_of_query_and_branch_get() -> None:
    """照会で 1、ブランチの GET で 2 → 2 で判定する。承認が 1 件では足りない（止めるのは Task 3 の `review_verdict`）。"""
    repo = _repo(_bpr(requiresApprovingReviews=True, requiredApprovingReviewCount=1))
    branch = _branch(True, True, required_pull_request_reviews={"required_approving_review_count": 2})
    req = gm.required_rules(_view(branch=branch), repo)
    assert req is not None and req.approvals == 2
    assert 1 < req.approvals


def test_4990_classic_code_owner_on_the_branch_get_is_a_fine_condition() -> None:
    repo = _repo(_bpr(requiresApprovingReviews=True, requiredApprovingReviewCount=1))
    branch = _branch(True, True, required_pull_request_reviews={"required_approving_review_count": 1, "require_code_owner_reviews": True})
    req = gm.required_rules(_view(branch=branch), repo)
    assert req is not None and req.fine


def test_4990_classic_reviews_missing_on_the_get_use_the_query() -> None:
    repo = _repo(_bpr(requiresApprovingReviews=True, requiredApprovingReviewCount=1))
    req = gm.required_rules(_view(branch=_branch(True, True)), repo)
    assert req is not None and req.approvals == 1


def test_4990_classic_checks_of_query_and_get_are_joined() -> None:
    repo = _repo(_bpr(requiresStatusChecks=True, requiredStatusChecks=[{"context": "ci", "app": {"databaseId": ACTIONS}}]))
    branch = _branch(
        True,
        True,
        required_status_checks={
            "contexts": ["ci", "e2e"],
            "checks": [{"context": "ci", "app_id": ACTIONS}, {"context": "e2e", "app_id": None}],
        },
    )
    req = gm.required_rules(_view(branch=branch), repo)
    assert req is not None
    assert set(req.checks) == {gm.RequiredCheck("ci", ACTIONS), gm.RequiredCheck("e2e", None)}


def test_4990_classic_contexts_only_on_the_get_take_the_app_of_the_query() -> None:
    """GET が `contexts` だけを返し、照会が同じ名前に送り手を指定 → 送り手つきの 1 件。別の App の同名の失敗では止めない。"""
    repo = _repo(_bpr(requiresStatusChecks=True, requiredStatusChecks=[{"context": "ci", "app": {"databaseId": ACTIONS}}]))
    branch = _branch(True, True, required_status_checks={"contexts": ["ci"]})
    req = gm.required_rules(_view(branch=branch), repo)
    assert req is not None and req.checks == (gm.RequiredCheck("ci", ACTIONS),)
    commit = _commit(_suite([_run("ci")], app=ACTIONS), _suite([_run("ci", "FAILURE", rid=2)], sid=2, app=OTHER_APP, workflow=None))
    assert [_verdict(c, commit) for c in req.checks] == [None]


@pytest.mark.parametrize("app_id", [-1, None])
def test_4990_classic_any_sender_on_the_get_and_an_app_in_the_query_keep_both(app_id: Optional[int]) -> None:
    """GET が `checks` で送り手を問わないと明示し、照会が App を指定 → 両方の条件を残し、食い違いとして止める。
    別の App の同名の失敗を見落とさない。"""
    repo = _repo(_bpr(requiresStatusChecks=True, requiredStatusChecks=[{"context": "ci", "app": {"databaseId": ACTIONS}}]))
    branch = _branch(True, True, required_status_checks={"contexts": ["ci"], "checks": [{"context": "ci", "app_id": app_id}]})
    req = gm.required_rules(_view(branch=branch), repo)
    assert req is not None and set(req.checks) == {gm.RequiredCheck("ci", ACTIONS), gm.RequiredCheck("ci", None)}
    commit = _commit(_suite([_run("ci")], app=ACTIONS), _suite([_run("ci", "FAILURE", rid=2)], sid=2, app=OTHER_APP, workflow=None))
    assert [v[0] for v in (_verdict(c, commit) for c in req.checks) if v is not None] == ["not_ci"]
    assert gm.classic_hidden(_view(branch=branch), repo)


def test_4990_no_protection_rule_without_error_has_no_classic_conditions() -> None:
    req = gm.required_rules(_view(), _repo(None))
    assert req == gm.NOTHING_REQUIRED


def test_4990_only_ignored_kinds_have_nothing_to_check() -> None:
    rules = tuple(
        {"type": t, "parameters": {}} for t in ("creation", "deletion", "non_fast_forward", "branch_name_pattern", "tag_name_pattern")
    )
    req = gm.required_rules(_view(rules), _repo())
    assert req == gm.NOTHING_REQUIRED


@pytest.mark.parametrize(
    "kind", ["workflows", "required_deployments", "merge_queue", "code_scanning", "required_signatures", "update", "new_kind"]
)
def test_4990_kinds_ndf_cannot_check_are_unverifiable(kind: str) -> None:
    req = gm.required_rules(_view(({"type": kind, "parameters": {}},)), _repo())
    assert req is not None and kind in req.unverifiable


@pytest.mark.parametrize(
    "field", ["requiresDeployments", "requiresCommitSignatures", "requiresConversationResolution", "restrictsPushes", "lockBranch"]
)
def test_4990_classic_items_ndf_cannot_check_are_unverifiable(field: str) -> None:
    req = gm.required_rules(_view(branch=_branch(True, True)), _repo(_bpr(**{field: True})))
    assert req is not None and req.unverifiable


def test_4990_linear_history_and_methods_are_read() -> None:
    rules = ({"type": "required_linear_history"}, _review_rule(0, allowed_merge_methods=["squash", "merge"]))
    req = gm.required_rules(_view(rules), _repo())
    assert req is not None and req.linear and req.methods == ("squash", "merge")


@pytest.mark.parametrize(
    "extra",
    [
        {"require_code_owner_review": True},
        {"require_last_push_approval": True},
        {"required_reviewers": [{"reviewer": {"id": 1}}]},
        {"unknown_condition": True},
    ],
)
def test_4990_fine_review_conditions_of_rulesets(extra: dict) -> None:
    req = gm.required_rules(_view((_review_rule(1, **extra),)), _repo())
    assert req is not None and req.fine


def test_4990_dismissing_stale_reviews_is_not_a_fine_condition() -> None:
    """古い承認の取り消しは、GitHub が最新のレビューを `DISMISSED` にするので承認の数で確かめられる。再承認がそろえば
    承認の数だけで判定する（細かい条件で `refused` にしない）。"""
    req = gm.required_rules(_view((_review_rule(1, dismiss_stale_reviews_on_push=True),)), _repo())
    assert req is not None and req.fine == () and req.approvals == 1


def test_4990_unreadable_rules_give_none() -> None:
    assert gm.required_rules(_view(({"type": "required_status_checks", "parameters": {"required_status_checks": "x"}},)), _repo()) is None
    assert gm.required_rules(_view(), {}) is None


# 従来の保護の読み漏れ（`classic_hidden`）


def test_4990_no_protection_at_all_is_not_hidden() -> None:
    assert gm.classic_hidden(_view(), _repo(None)) is None


def test_4990_rulesets_only_are_not_hidden() -> None:
    assert gm.classic_hidden(_view((_required_rule(("ci", None)),), _branch(protected=True)), _repo(None)) is None


def test_4990_same_classic_checks_on_both_sides_are_not_hidden() -> None:
    repo = _repo(_bpr(requiresStatusChecks=True, requiredStatusChecks=[{"context": "ci", "app": None}]))
    branch = _branch(True, True, required_status_checks={"contexts": ["ci"], "checks": [{"context": "ci", "app_id": None}]})
    assert gm.classic_hidden(_view(branch=branch), repo) is None


def test_4990_enabled_protection_without_the_query_rule_is_hidden() -> None:
    assert gm.classic_hidden(_view(branch=_branch(True, True)), _repo(None))


def test_4990_a_check_of_the_get_missing_in_the_query_is_hidden() -> None:
    repo = _repo(_bpr(requiresStatusChecks=True, requiredStatusChecks=[{"context": "ci", "app": None}]))
    branch = _branch(True, True, required_status_checks={"contexts": ["ci", "e2e"], "checks": []})
    assert gm.classic_hidden(_view(branch=branch), repo)


@pytest.mark.parametrize("app", [None, {"databaseId": OTHER_APP}])
def test_4990_an_app_of_the_get_not_matched_by_the_query_is_hidden(app: Optional[dict]) -> None:
    repo = _repo(_bpr(requiresStatusChecks=True, requiredStatusChecks=[{"context": "ci", "app": app}]))
    branch = _branch(True, True, required_status_checks={"contexts": ["ci"], "checks": [{"context": "ci", "app_id": ACTIONS}]})
    assert gm.classic_hidden(_view(branch=branch), repo)


@pytest.mark.parametrize("rows", [None, "x", [{"app": None}]])
def test_4990_classic_status_checks_required_but_unreadable_is_unknown(rows: Any) -> None:
    """従来の保護が必須チェックを求めるのに一覧を読めない → 空の一覧として送らず、読めないとして止める。"""
    repo = _repo(_bpr(requiresStatusChecks=True, requiredStatusChecks=rows))
    branch = _branch(True, True)
    assert gm.required_rules(_view(branch=branch), repo) is None
    assert gm.classic_hidden(_view(branch=branch), repo)


def test_4990_protected_without_classic_or_rules_is_hidden() -> None:
    assert gm.classic_hidden(_view(branch=_branch(protected=True)), _repo(None))


# 評価する結果の選び方（`chosen_results`）


def test_4990_only_the_latest_suite_of_a_workflow_counts() -> None:
    old = _suite([_run("ci", "SUCCESS", rid=1)], sid=1, created="2027-01-15T06:00:00Z")
    new = _suite([_run("ci", "FAILURE", rid=2)], sid=2, created="2027-01-15T07:00:00Z")
    assert _verdict(gm.RequiredCheck("ci", None), _commit(old, new))[0] == "not_ci"
    pending = _suite([_run("ci", None, rid=3, status="IN_PROGRESS")], sid=3, created="2027-01-15T07:30:00Z")
    assert _verdict(gm.RequiredCheck("ci", None), _commit(old, pending))[0] == "not_ci"


def test_4990_a_tie_on_created_at_takes_the_largest_suite_id() -> None:
    a = _suite([_run("ci", "FAILURE", rid=1)], sid=1)
    b = _suite([_run("ci", "SUCCESS", rid=2)], sid=2)
    assert _verdict(gm.RequiredCheck("ci", None), _commit(b, a)) is None


def test_4990_the_latest_run_of_a_name_in_a_suite_counts() -> None:
    suite = _suite([_run("ci", "SUCCESS", rid=2), _run("ci", "FAILURE", rid=5)])
    assert _verdict(gm.RequiredCheck("ci", None), _commit(suite))[0] == "not_ci"


@pytest.mark.parametrize("event", ["push", "pull_request", "pull_request_review", "pull_request_target", "deployment", "deployment_status"])
def test_4990_eligible_events_count(event: str) -> None:
    assert _verdict(gm.RequiredCheck("ci", None), _commit(_suite([_run("ci")], event=event))) is None


@pytest.mark.parametrize("event", ["workflow_dispatch", "schedule", None])
def test_4990_an_ineligible_latest_suite_hides_older_successes(event: Optional[str]) -> None:
    old = _suite([_run("ci", rid=1)], sid=1, created="2027-01-15T06:00:00Z")
    new = _suite([_run("ci", rid=2)], sid=2, event=event, created="2027-01-15T07:00:00Z")
    assert gm.chosen_results(_commit(old, new)) == []
    assert _verdict(gm.RequiredCheck("ci", None), _commit(old, new))[0] == "not_ci"


def test_4990_one_app_reporting_two_checks_in_two_suites_keeps_both() -> None:
    a = _suite([_run("lint", rid=1)], sid=1, app=OTHER_APP, workflow=None)
    b = _suite([_run("e2e", rid=2)], sid=2, app=OTHER_APP, workflow=None)
    names = {r.name for r in gm.chosen_results(_commit(a, b))}
    assert names == {"lint", "e2e"}


def test_4990_an_app_keeps_its_latest_run_of_a_name_across_suites() -> None:
    a = _suite([_run("e2e", "SUCCESS", rid=1)], sid=1, app=OTHER_APP, workflow=None)
    b = _suite([_run("e2e", "FAILURE", rid=2)], sid=2, app=OTHER_APP, workflow=None)
    assert _verdict(gm.RequiredCheck("e2e", OTHER_APP), _commit(a, b))[0] == "not_ci"


@pytest.mark.parametrize("workflow", [1, None])
def test_4990_a_run_without_database_id_among_same_names_is_unread(workflow: Optional[int]) -> None:
    """同じ名前（外部の App は App と名前）の結果の新旧を ID で決められない → 古い成功を採らず、判定できないとして止める。"""
    app = ACTIONS if workflow is not None else OTHER_APP
    redo = _run("ci", "FAILURE")
    redo["databaseId"] = None
    commit = _commit(_suite([_run("ci", rid=5), redo], app=app, workflow=workflow))
    assert _verdict(gm.RequiredCheck("ci", None), commit) is not None
    ok = _run("ci")
    ok["databaseId"] = None
    assert _verdict(gm.RequiredCheck("ci", None), _commit(_suite([_run("ci", rid=5), ok], app=app, workflow=workflow)))[0] == "unknown"


def test_4990_a_single_run_without_database_id_still_counts() -> None:
    run = _run("ci")
    run["databaseId"] = None
    assert _verdict(gm.RequiredCheck("ci", None), _commit(_suite([run]))) is None


def test_4990_pages_left_on_a_suite_or_the_suite_list_are_reported() -> None:
    """suite の CheckRun か suite の一覧に次のページがあれば、読み終えるまで判定しない。続きは suite ごとの照会で読める。"""
    suite = _suite([_run("ci")])
    assert gm.pages_left(_commit(suite)) is None
    suite["id"] = "CS_1"
    suite["checkRuns"]["pageInfo"] = {"hasNextPage": True, "endCursor": "r1"}
    assert "CS_1" in gm.pages_left(_commit(suite))
    commit = _commit(_suite([_run("ci")]))
    commit["checkSuites"]["pageInfo"] = {"hasNextPage": True, "endCursor": "s1"}
    assert gm.pages_left(commit)
    text = gm.suite_runs_query("r1")
    assert "node(id: $suite)" in text and 'after: "r1"' in text and "isRequired(pullRequestNumber: $number)" in text


# 合格とする結果・7 日の有効期間・送り手と同じ名前の結果（`check_verdict`）


@pytest.mark.parametrize("conclusion", ["SUCCESS", "NEUTRAL", "SKIPPED"])
def test_4990_passing_conclusions(conclusion: str) -> None:
    assert _verdict(gm.RequiredCheck("ci", None), _commit(_suite([_run("ci", conclusion)]))) is None


@pytest.mark.parametrize("conclusion", ["FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED"])
def test_4990_failing_conclusions(conclusion: str) -> None:
    assert _verdict(gm.RequiredCheck("ci", None), _commit(_suite([_run("ci", conclusion)])))[0] == "not_ci"


def test_4990_a_missing_check_is_not_reported() -> None:
    assert _verdict(gm.RequiredCheck("ci", None), _commit())[0] == "not_ci"


@pytest.mark.parametrize("at", [_iso(gm.CHECK_TTL), _iso(gm.CHECK_TTL + 60), ""])
def test_4990_results_seven_days_old_or_without_time_do_not_count(at: str) -> None:
    assert _verdict(gm.RequiredCheck("ci", None), _commit(_suite([_run("ci", at=at)])))[0] == "not_ci"
    assert _verdict(gm.RequiredCheck("ci", None), _commit(statuses=(_status("ci", at=at),)))[0] == "not_ci"


def test_4990_a_result_just_inside_seven_days_counts() -> None:
    assert _verdict(gm.RequiredCheck("ci", None), _commit(_suite([_run("ci", at=_iso(gm.CHECK_TTL - 60))]))) is None


def test_4990_a_check_and_a_status_of_the_same_name_must_both_pass() -> None:
    commit = _commit(_suite([_run("ci")]), statuses=(_status("ci", "FAILURE"),))
    assert _verdict(gm.RequiredCheck("ci", None), commit)[0] == "not_ci"
    assert _verdict(gm.RequiredCheck("ci", None), _commit(_suite([_run("ci")]), statuses=(_status("ci"),))) is None


@pytest.mark.parametrize("status", [(), (_status("ci"),)])
def test_4990_the_named_app_passing_with_no_or_passing_status_passes(status: tuple) -> None:
    commit = _commit(_suite([_run("ci")], app=ACTIONS), statuses=status)
    assert _verdict(gm.RequiredCheck("ci", ACTIONS), commit) is None


@pytest.mark.parametrize("state", ["FAILURE", "PENDING"])
def test_4990_the_named_app_passing_with_a_failing_status_stops(state: str) -> None:
    commit = _commit(_suite([_run("ci")], app=ACTIONS), statuses=(_status("ci", state),))
    kind, detail = _verdict(gm.RequiredCheck("ci", ACTIONS), commit)
    assert kind == "not_ci" and "送り手" in detail


@pytest.mark.parametrize("run", [_run("ci", "FAILURE"), _run("ci", None, status="QUEUED")])
def test_4990_the_named_app_failing_or_running_stops(run: dict) -> None:
    assert _verdict(gm.RequiredCheck("ci", ACTIONS), _commit(_suite([run], app=ACTIONS)))[0] == "not_ci"


def test_4990_another_app_passing_does_not_count_for_the_named_app() -> None:
    commit = _commit(_suite([_run("ci")], app=OTHER_APP, workflow=None))
    assert _verdict(gm.RequiredCheck("ci", ACTIONS), commit)[0] == "not_ci"


def test_4990_the_named_app_reported_only_by_status_is_refused() -> None:
    kind, detail = _verdict(gm.RequiredCheck("ci", ACTIONS), _commit(statuses=(_status("ci"),)))
    assert kind == "refused" and gm.QUEUE_GUIDE in detail


# 結果を読むコミット（`evaluated_results`）


def test_4990_head_results_are_used_when_the_test_merge_has_none() -> None:
    head = gm.chosen_results(_commit(_suite([_run("ci")])))
    assert gm.evaluated_results([], False, head) == head


def test_4990_the_test_merge_is_used_alone_when_it_has_any_result() -> None:
    merge_commit = _commit(_suite([_run("a")]))
    head_commit = _commit(_suite([_run("b")]))
    results = gm.evaluated_results(gm.chosen_results(merge_commit), gm.any_results(merge_commit), gm.chosen_results(head_commit))
    index = gm.results_by_name(results)
    assert gm.check_verdict(gm.RequiredCheck("a", None), index, NOW) is None
    assert gm.check_verdict(gm.RequiredCheck("b", None), index, NOW)[0] == "not_ci"


def test_4990_head_passing_and_test_merge_failing_stops() -> None:
    merge_commit = _commit(_suite([_run("ci", "FAILURE")]))
    head_commit = _commit(_suite([_run("ci")]))
    results = gm.evaluated_results(gm.chosen_results(merge_commit), gm.any_results(merge_commit), gm.chosen_results(head_commit))
    assert gm.check_verdict(gm.RequiredCheck("ci", None), gm.results_by_name(results), NOW)[0] == "not_ci"


def test_4990_a_test_merge_with_only_ineligible_results_still_has_results() -> None:
    merge_commit = _commit(_suite([_run("ci")], event="workflow_dispatch"))
    assert gm.any_results(merge_commit) and not gm.any_results(_commit())


# 条件 1 の判定対象（`flagged_required`・`required_targets`）


def test_4990_checks_flagged_required_are_added_to_the_rule_checks() -> None:
    commit = _commit(
        _suite([_run("ci", required=True), _run("extra", rid=2, required=True), _run("free", rid=3)]),
        statuses=(_status("deploy", required=True),),
    )
    flagged = gm.flagged_required(commit)
    assert flagged == frozenset({"ci", "extra", "deploy"})
    req = gm.Required((gm.RequiredCheck("ci", ACTIONS),), None, (), False, None, ())
    assert gm.required_targets(req, flagged) == (
        gm.RequiredCheck("ci", ACTIONS),
        gm.RequiredCheck("deploy", None),
        gm.RequiredCheck("extra", None),
    )


def test_4990_a_failing_check_known_required_only_by_is_required_stops() -> None:
    commit = _commit(_suite([_run("ci"), _run("hidden", "FAILURE", rid=2, required=True)]))
    req = gm.Required((gm.RequiredCheck("ci", None),), None, (), False, None, ())
    targets = gm.required_targets(req, gm.flagged_required(commit))
    index = gm.results_by_name(gm.chosen_results(commit))
    verdicts = [gm.check_verdict(t, index, NOW) for t in targets]
    assert gm.RequiredCheck("hidden", None) in targets
    assert [v[0] for v in verdicts if v is not None] == ["not_ci"]


def test_4990_is_required_only_on_an_old_suite_keeps_the_name() -> None:
    old = _suite([_run("ci", rid=1, required=True)], sid=1, created="2027-01-15T06:00:00Z")
    new = _suite([_run("ci", "FAILURE", rid=2)], sid=2, created="2027-01-15T07:00:00Z")
    commit = _commit(old, new)
    assert "ci" in gm.flagged_required(commit)
    targets = gm.required_targets(gm.NOTHING_REQUIRED, gm.flagged_required(commit))
    assert gm.check_verdict(targets[0], gm.results_by_name(gm.chosen_results(commit)), NOW)[0] == "not_ci"


# 照会の文（`guarded_verify_query`）


def test_4990_the_guarded_query_asks_is_required_and_keeps_the_plain_query() -> None:
    text = gm.guarded_verify_query()
    for item in (
        "isRequired(pullRequestNumber: $number)",
        "branchProtectionRule",
        "potentialMergeCommit",
        "workflowRun",
        "event",
        "latestOpinionatedReviews",
        "isDraft",
        "mergeStateStatus",
        "updatedAt",
        "checkType: ALL",
    ):
        assert item in text
    assert "isRequired" not in github_merge.verify_query()
    assert 'after: "c1"' in gm.guarded_verify_query(after=gm.PageCursors(reviews="c1"))
