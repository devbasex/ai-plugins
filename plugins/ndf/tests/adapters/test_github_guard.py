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


_BAD_ROWS = [
    None,
    "x",
    {"context": "ci"},
    [{"app": None}],
    ["ci"],
    [None],
    [{"context": 1}],
    [{"context": None}],
    [{"context": "ci"}, {"context": 2}],
    [{"context": "ci"}, "e2e"],
]


@pytest.mark.parametrize("rows", _BAD_ROWS)
def test_4990_classic_required_check_rows_of_a_wrong_shape_are_unreadable(rows: Any) -> None:
    """照会の必須チェックの一覧は、一覧であり各行が context が文字列の辞書であるときだけ読める。1 行でも外れれば全体を読めない。"""
    repo = _repo(_bpr(requiresStatusChecks=True, requiredStatusChecks=rows))
    assert gm.required_rules(_view(), repo) is None
    assert gm.classic_hidden(_view(), repo) == "照会の branchProtectionRule は必須チェックを求めるが、その一覧を読めない"


@pytest.mark.parametrize("rows", _BAD_ROWS)
def test_4990_classic_rows_are_not_read_when_status_checks_are_not_required(rows: Any) -> None:
    """`requiresStatusChecks` が偽なら一覧の形を問わず必須チェックは無い。"""
    repo = _repo(_bpr(requiresStatusChecks=False, requiredStatusChecks=rows))
    req = gm.required_rules(_view(), repo)
    assert req is not None and req.checks == ()
    assert gm.classic_hidden(_view(), repo) is None


def test_4990_classic_empty_required_check_rows_are_readable() -> None:
    repo = _repo(_bpr(requiresStatusChecks=True, requiredStatusChecks=[]))
    req = gm.required_rules(_view(), repo)
    assert req is not None and req.checks == ()
    assert gm.classic_hidden(_view(), repo) is None


def test_4990_classic_rows_of_the_right_shape_are_read_with_their_apps() -> None:
    rows = [
        {"context": "ci", "app": {"databaseId": ACTIONS}},
        {"context": "lint", "app": None},
        {"context": "e2e"},
        {"context": "neg", "app": {"databaseId": -1}},
    ]
    req = gm.required_rules(_view(), _repo(_bpr(requiresStatusChecks=True, requiredStatusChecks=rows)))
    assert req is not None
    assert req.checks == (
        gm.RequiredCheck("ci", ACTIONS),
        gm.RequiredCheck("lint", None),
        gm.RequiredCheck("e2e", None),
        gm.RequiredCheck("neg", None),
    )


def _ruleset_checks(rows: Any) -> dict:
    return {"type": "required_status_checks", "parameters": {"required_status_checks": rows}}


@pytest.mark.parametrize("rows", _BAD_ROWS)
def test_4990_ruleset_required_check_rows_of_a_wrong_shape_are_unreadable(rows: Any) -> None:
    """ルールセットの必須チェックの一覧も、一覧であり各行が context が文字列の辞書であるときだけ読める。"""
    assert gm.required_rules(_view((_ruleset_checks(rows),)), _repo()) is None


def test_4990_ruleset_wrong_rows_after_a_readable_rule_still_give_none() -> None:
    rules = (_required_rule(("ci", ACTIONS)), _review_rule(1), _ruleset_checks([{"context": 3}]))
    assert gm.required_rules(_view(rules), _repo()) is None


def test_4990_ruleset_without_parameters_is_unreadable() -> None:
    assert gm.required_rules(_view(({"type": "required_status_checks"},)), _repo()) is None
    assert gm.required_rules(_view(({"type": "required_status_checks", "parameters": "x"},)), _repo()) is None


def test_4990_ruleset_empty_required_check_rows_are_readable() -> None:
    req = gm.required_rules(_view((_ruleset_checks([]),)), _repo())
    assert req is not None and req.checks == ()


def test_4990_ruleset_rows_of_the_right_shape_are_read_with_their_integrations() -> None:
    rows = [{"context": "ci", "integration_id": ACTIONS}, {"context": "lint"}, {"context": "neg", "integration_id": 0}]
    req = gm.required_rules(_view((_ruleset_checks(rows),)), _repo())
    assert req is not None
    assert req.checks == (gm.RequiredCheck("ci", ACTIONS), gm.RequiredCheck("lint", None), gm.RequiredCheck("neg", None))


def test_4990_ruleset_wrong_rows_do_not_affect_classic_hidden() -> None:
    """`classic_hidden` はルールセットを見ない（一覧の形が違っても理由を返さない）。"""
    assert gm.classic_hidden(_view((_ruleset_checks("x"),)), _repo(None)) is None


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
    head_commit = _commit(_suite([_run("ci")]))
    assert gm.evaluated_results(_commit(), head_commit) == gm.chosen_results(head_commit)


def test_4990_the_test_merge_is_used_alone_when_it_has_any_result() -> None:
    merge_commit = _commit(_suite([_run("a")]))
    head_commit = _commit(_suite([_run("b")]))
    index = gm.results_by_name(gm.evaluated_results(merge_commit, head_commit))
    assert gm.check_verdict(gm.RequiredCheck("a", None), index, NOW) is None
    assert gm.check_verdict(gm.RequiredCheck("b", None), index, NOW)[0] == "not_ci"


def test_4990_head_passing_and_test_merge_failing_stops() -> None:
    merge_commit = _commit(_suite([_run("ci", "FAILURE")]))
    head_commit = _commit(_suite([_run("ci")]))
    results = gm.evaluated_results(merge_commit, head_commit)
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


# 必須レビュー（`review_verdict`。決定 6 の条件 3）

REVIEWS_OF_TWO = [{"state": "APPROVED"}, {"state": "APPROVED"}]


def _req(**fields: Any) -> "gm.Required":
    return gm.NOTHING_REQUIRED._replace(**fields)


def test_4990_no_review_rule_has_no_review_condition() -> None:
    assert gm.review_verdict(gm.NOTHING_REQUIRED, [{"state": "CHANGES_REQUESTED"}], "CHANGES_REQUESTED") is None


@pytest.mark.parametrize("decision", [None, "APPROVED"])
def test_4990_enough_approvals_without_change_requests_pass(decision: Optional[str]) -> None:
    assert gm.review_verdict(_req(approvals=2), REVIEWS_OF_TWO, decision) is None


def test_4990_a_change_request_stops_even_with_zero_required_approvals() -> None:
    assert gm.review_verdict(_req(approvals=0), [{"state": "CHANGES_REQUESTED"}], None)[0] == "not_ci"


def test_4990_too_few_approvals_stop_even_when_the_decision_is_approved() -> None:
    reviews = [{"state": "APPROVED"}, {"state": "DISMISSED"}, {"state": "COMMENTED"}]
    kind, detail = gm.review_verdict(_req(approvals=2), reviews, "APPROVED")
    assert kind == "not_ci" and "1" in detail and "2" in detail


@pytest.mark.parametrize("decision", ["REVIEW_REQUIRED", "CHANGES_REQUESTED"])
def test_4990_a_decision_short_of_approval_stops(decision: str) -> None:
    assert gm.review_verdict(_req(approvals=0), [], decision)[0] == "not_ci"


@pytest.mark.parametrize("reviews", [None, [{"state": None}], ["APPROVED"]])
def test_4990_unreadable_reviews_are_unknown(reviews: Any) -> None:
    assert gm.review_verdict(_req(approvals=1), reviews, None)[0] == "unknown"


def test_4990_a_decision_outside_the_table_is_unknown() -> None:
    assert gm.review_verdict(_req(approvals=1), REVIEWS_OF_TWO, "SOMETHING_NEW")[0] == "unknown"


def test_4990_fine_review_conditions_are_refused() -> None:
    kind, detail = gm.review_verdict(_req(approvals=1, fine=("require_code_owner_review",)), REVIEWS_OF_TWO, None)
    assert kind == "refused" and "require_code_owner_review" in detail and gm.QUEUE_GUIDE in detail


# 下書きとマージの状態（`state_verdict`。決定 6 の条件 4）


@pytest.mark.parametrize("state", ["CLEAN", "HAS_HOOKS", "UNSTABLE"])
def test_4990_states_that_may_merge_pass(state: str) -> None:
    assert gm.state_verdict(False, state) is None


@pytest.mark.parametrize("state", ["CLEAN", "DIRTY", None])
def test_4990_a_draft_is_not_ci_whatever_the_state(state: Optional[str]) -> None:
    assert gm.state_verdict(True, state)[0] == "not_ci"


@pytest.mark.parametrize(("state", "kind"), [("BLOCKED", "not_ci"), ("BEHIND", "not_ci"), ("DIRTY", "base_conflict")])
def test_4990_states_that_block_give_their_kind(state: str, kind: str) -> None:
    assert gm.state_verdict(False, state)[0] == kind


@pytest.mark.parametrize(("draft", "state"), [(False, "UNKNOWN"), (False, "SOMETHING_NEW"), (False, None), (None, "CLEAN")])
def test_4990_states_not_yet_known_are_unknown(draft: Optional[bool], state: Optional[str]) -> None:
    assert gm.state_verdict(draft, state)[0] == "unknown"


# ページの間で確かめる値（`guard_pin`）

BASE_TIP = "b" * 40
TEST_MERGE = "c" * 40


def _pull(**fields: Any) -> dict:
    base = {
        "baseRefName": "main", "headRefOid": HEAD, "updatedAt": "2027-01-15T07:00:00Z", "isDraft": False,
        "mergeStateStatus": "CLEAN", "reviewDecision": None, "merged": False, "mergeCommit": None,
        "potentialMergeCommit": {**_commit(_suite([_run("ci")])), "oid": TEST_MERGE},
        "commits": {"nodes": [{"commit": _commit()}]},
        "latestOpinionatedReviews": {"pageInfo": {"hasNextPage": False}, "nodes": []},
    }  # fmt: skip
    return {**base, **fields}


def _full(pull: Optional[dict] = None, bpr: Optional[dict] = None, tip: Optional[str] = BASE_TIP) -> dict:
    return {
        "pullRequest": pull if pull is not None else _pull(),
        "protection": {"target": {"oid": tip} if tip is not None else None, "branchProtectionRule": bpr},
    }


def test_4990_guard_pin_reads_the_five_values() -> None:
    assert gm.guard_pin(_full()) == gm.Pin(HEAD, "main", BASE_TIP, TEST_MERGE, "2027-01-15T07:00:00Z")


def test_4990_guard_pin_keeps_an_empty_test_merge() -> None:
    assert gm.guard_pin(_full(_pull(potentialMergeCommit=None))).test_merge == ""


@pytest.mark.parametrize(
    "repo",
    [_full(_pull(headRefOid=None)), _full(_pull(baseRefName=None)), _full(_pull(updatedAt=None)), _full(tip=None), {}],
)
def test_4990_guard_pin_without_a_needed_value_is_none(repo: dict) -> None:
    assert gm.guard_pin(repo) is None


# 止める順（`protection_stop`。決定 5 の本番の先頭と、決定 6 の条件 5 → 1 → 3 → 4）

DIRECT = gm.Guard("merge", False, BASE_TIP)
STRICT = gm.Guard("merge", True, BASE_TIP)


def _stop(repo: dict, view: Optional["gm.RuleView"] = None, guard: "gm.Guard" = DIRECT) -> Optional[Any]:
    return gm.protection_stop(7, repo, view if view is not None else _view(), guard, NOW)


def _kind(repo: dict, view: Optional["gm.RuleView"] = None, guard: "gm.Guard" = DIRECT) -> Optional[str]:
    got = _stop(repo, view, guard)
    return None if got is None else got.kind


def _merge_commit(*suites: dict, statuses: tuple[dict, ...] = ()) -> dict:
    return {**_commit(*suites, statuses=statuses), "oid": TEST_MERGE}


def test_4990_all_conditions_met_send() -> None:
    view = _view((_required_rule(("ci", None)), _review_rule(1)))
    assert _stop(_full(_pull(latestOpinionatedReviews={"nodes": [{"state": "APPROVED"}]})), view) is None


def test_4990_direct_without_rules_sends_without_checks_or_reviews() -> None:
    pull = _pull(potentialMergeCommit=_merge_commit(_suite([_run("ci", "FAILURE")])), reviewDecision="REVIEW_REQUIRED")
    assert _stop(_full(pull)) is None


def test_4990_strict_with_a_moved_base_tip_is_target_moved() -> None:
    got = _stop(_full(tip="d" * 40), guard=STRICT)
    assert got.kind == github_merge.TARGET_MOVED and not got.merged


def test_4990_direct_does_not_compare_the_base_tip() -> None:
    assert _stop(_full(tip="d" * 40)) is None


def test_4990_unverifiable_rules_are_refused_before_failing_checks() -> None:
    pull = _pull(potentialMergeCommit=_merge_commit(_suite([_run("ci", "FAILURE")])))
    view = _view((_required_rule(("ci", None)), {"type": "workflows", "parameters": {}}))
    got = _stop(_full(pull), view)
    assert got.kind == "refused" and "workflows" in got.detail and gm.QUEUE_GUIDE in got.detail


def test_4990_fine_review_conditions_are_refused_before_failing_checks() -> None:
    pull = _pull(potentialMergeCommit=_merge_commit(_suite([_run("ci", "FAILURE")])))
    view = _view((_required_rule(("ci", None)), _review_rule(1, require_code_owner_review=True)))
    assert _kind(_full(pull), view) == "refused"


def test_4990_linear_history_refuses_a_merge_commit_and_allows_squash() -> None:
    view = _view(({"type": "required_linear_history", "parameters": {}},))
    assert _kind(_full(), view) == "refused"
    assert _kind(_full(), view, gm.Guard("squash", False, BASE_TIP)) is None


def test_4990_a_method_the_rules_do_not_allow_is_refused() -> None:
    view = _view((_review_rule(0, allowed_merge_methods=["squash"]),))
    assert _kind(_full(), view) == "refused"


def test_4990_direct_with_a_rule_requiring_up_to_date_is_refused_with_the_strict_guide() -> None:
    rule = {"type": "required_status_checks", "parameters": {"required_status_checks": [], "strict_required_status_checks_policy": True}}
    got = _stop(_full(), _view((rule,)))
    assert got.kind == "refused" and got.detail.endswith(gm.STRICT_GUIDE) and gm.QUEUE_GUIDE not in got.detail


@pytest.mark.parametrize(
    ("view", "bpr"),
    [
        (
            _view(
                (
                    _required_rule(),
                    {
                        "type": "required_status_checks",
                        "parameters": {"strict_required_status_checks_policy": True, "required_status_checks": []},
                    },
                )
            ),
            None,
        ),
        (_view(branch=_branch(True, True, required_status_checks={"strict": True, "contexts": [], "checks": []})), _bpr()),
        (_view(), _bpr(requiresStrictStatusChecks=True)),
    ],
)
def test_4990_requires_up_to_date_reads_rulesets_the_branch_get_and_the_query(view: "gm.RuleView", bpr: dict) -> None:
    assert gm.requires_up_to_date(view, _full(bpr=bpr))
    assert not gm.requires_up_to_date(_view(), _full())


def test_4990_strict_with_a_rule_requiring_up_to_date_is_not_refused() -> None:
    assert _kind(_full(bpr=_bpr(requiresStrictStatusChecks=True)), guard=STRICT) is None


@pytest.mark.parametrize(("pull", "kind"), [
    (_pull(potentialMergeCommit=None, isDraft=True, mergeStateStatus="UNKNOWN"), "not_ci"),
    (_pull(potentialMergeCommit=None, mergeStateStatus="DIRTY"), "base_conflict"),
    (_pull(potentialMergeCommit=None, mergeStateStatus="UNKNOWN"), "unknown"),
])  # fmt: skip
def test_4990_an_uncomputed_test_merge_judges_draft_and_conflict_first(pull: dict, kind: str) -> None:
    view = _view((_required_rule(("ci", None)),))
    assert _kind(_full(pull), view) == kind


def test_4990_failing_required_checks_are_not_ci() -> None:
    pull = _pull(potentialMergeCommit=_merge_commit(_suite([_run("ci", "FAILURE")])))
    got = _stop(_full(pull), _view((_required_rule(("ci", None)),)))
    assert got.kind == "not_ci" and "ci" in got.detail


def test_4990_a_check_required_only_by_is_required_is_judged() -> None:
    pull = _pull(potentialMergeCommit=_merge_commit(_suite([_run("hidden", "FAILURE", required=True)])))
    assert _kind(_full(pull)) == "not_ci"


def test_4990_a_refused_check_comes_before_a_not_ci_check() -> None:
    merge = _merge_commit(_suite([_run("a", "FAILURE")]), statuses=(_status("b"),))
    view = _view((_required_rule(("a", None), ("b", ACTIONS)),))
    assert _kind(_full(_pull(potentialMergeCommit=merge)), view) == "refused"


def test_4990_a_check_only_on_head_is_not_reported_when_the_test_merge_has_results() -> None:
    pull = _pull(
        potentialMergeCommit=_merge_commit(_suite([_run("a")])),
        commits={"nodes": [{"commit": _commit(_suite([_run("b")]))}]},
    )
    assert _kind(_full(pull), _view((_required_rule(("a", None), ("b", None)),))) == "not_ci"


def test_4990_results_left_on_another_page_are_unknown() -> None:
    merge = _merge_commit(_suite([_run("ci")]))
    merge["checkSuites"]["pageInfo"] = {"hasNextPage": True}
    assert _kind(_full(_pull(potentialMergeCommit=merge)), _view((_required_rule(("ci", None)),))) == "unknown"


def _without_runs(commit: dict) -> dict:
    commit["checkSuites"]["nodes"][0]["checkRuns"] = None
    return commit


@pytest.mark.parametrize(
    "fields",
    [
        {"potentialMergeCommit": _without_runs(_merge_commit(_suite([_run("ci", "FAILURE")])))},
        {"potentialMergeCommit": {"oid": TEST_MERGE, "checkSuites": None}},
        {"potentialMergeCommit": {**_merge_commit(), "status": {"contexts": None}}},
        {"potentialMergeCommit": {k: v for k, v in _merge_commit().items() if k != "status"}},
        {"potentialMergeCommit": _merge_commit(), "commits": {"nodes": []}},
    ],
)
def test_4990_unreadable_result_lists_are_unknown_not_empty(fields: dict) -> None:
    pull = _pull(commits={"nodes": [{"commit": _commit(_suite([_run("ci")]))}]})
    assert _kind(_full({**pull, **fields}), _view((_required_rule(("ci", None)),))) == "unknown"


def test_4990_a_commit_without_statuses_is_an_empty_list() -> None:
    merge = {**_merge_commit(_suite([_run("ci")])), "status": None}
    assert _kind(_full(_pull(potentialMergeCommit=merge)), _view((_required_rule(("ci", None)),))) is None


def test_4990_results_read_from_another_head_are_unknown() -> None:
    moved = {**_commit(_suite([_run("ci")])), "oid": "d" * 40}
    pull = _pull(potentialMergeCommit=_merge_commit(), commits={"nodes": [{"commit": moved}]})
    got = _stop(_full(pull), _view((_required_rule(("ci", None)),)))
    assert got.kind == "unknown" and "head" in got.detail


def test_4990_failing_checks_come_before_missing_reviews() -> None:
    pull = _pull(potentialMergeCommit=_merge_commit(_suite([_run("ci", "FAILURE")])), mergeStateStatus="BLOCKED")
    got = _stop(_full(pull), _view((_required_rule(("ci", None)), _review_rule(1))))
    assert got.kind == "not_ci" and "必須チェック" in got.detail


def test_4990_missing_reviews_come_before_the_merge_state() -> None:
    got = _stop(_full(_pull(mergeStateStatus="DIRTY")), _view((_review_rule(1),)))
    assert got.kind == "not_ci" and "承認" in got.detail


def test_4990_reviews_left_on_another_page_are_unknown() -> None:
    reviews = {"pageInfo": {"hasNextPage": True}, "nodes": [{"state": "APPROVED"}]}
    assert _kind(_full(_pull(latestOpinionatedReviews=reviews)), _view((_review_rule(1),))) == "unknown"


@pytest.mark.parametrize(("pull", "kind"), [(_pull(isDraft=True), "not_ci"), (_pull(mergeStateStatus="BEHIND"), "not_ci")])
def test_4990_the_merge_state_is_judged_last(pull: dict, kind: str) -> None:
    assert _kind(_full(pull)) == kind


def test_4990_unreadable_rules_or_a_hidden_classic_protection_are_unknown() -> None:
    assert _kind(_full(), _view(("not a rule",))) == "unknown"  # type: ignore[arg-type]
    hidden = _stop(_full(bpr=None), _view(branch=_branch(True, True)))
    assert hidden.kind == "unknown" and "branchProtectionRule" in hidden.detail


def test_4990_a_missing_pin_is_unknown() -> None:
    assert _kind(_full(_pull(headRefOid=None))) == "unknown"
