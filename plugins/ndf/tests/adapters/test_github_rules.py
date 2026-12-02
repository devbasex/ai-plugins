"""本番ブランチの ruleset と従来のブランチ保護の事実（`ndf.adapters.github_rules` と `GitHub.rule_facts`）。

githubkit へ `httpx.MockTransport` を渡し、ネットワークへ出ない。
"""

from __future__ import annotations

import json

import httpx
import pytest

from ndf.adapters import github_rules
from ndf.adapters.github_rules import NO_RULES, RuleFacts, merge_facts
from ndf.core.ruleset_permission import Scope

from ._github_helpers import RouteServer, hub, offline_client

REPO = "devbasex/ai-plugins"


# --- 本番ブランチの ruleset の事実（#3672 の I10。10 系の release_case.read_rule_facts と同じ値） -------------


def _rule_routes(rules: list, ruleset: dict | None, branch: dict, protection: httpx.Response) -> dict:
    routes = {
        ("GET", f"/repos/{REPO}/rules/branches/main"): [httpx.Response(200, json=rules)],
        ("GET", f"/repos/{REPO}/branches/main"): [httpx.Response(200, json=branch)],
        ("GET", f"/repos/{REPO}/branches/main/protection"): [protection],
    }
    if ruleset is not None:
        routes[("GET", f"/repos/{REPO}/rulesets/5")] = [httpx.Response(200, json=ruleset)]
    return routes


def test_rule_facts_reads_rulesets_and_bypass() -> None:
    rules = [
        {"type": "pull_request", "ruleset_id": 5, "parameters": {"required_approving_review_count": 1}},
        {"type": "merge_queue", "ruleset_id": 5, "parameters": {"merge_method": "MERGE"}},
        {"type": "required_status_checks", "ruleset_id": 5, "parameters": {"strict_required_status_checks_policy": True}},
    ]
    server = RouteServer(
        _rule_routes(rules, {"current_user_can_bypass": "pull_requests_only"}, {"protection": {"enabled": False}}, httpx.Response(404))
    )
    got = hub(REPO, server).rule_facts("main")
    assert got == RuleFacts(True, 1, True, True, "pull_requests_only", "MERGE")


def test_rule_facts_without_rules_or_protection_is_absent_and_unreadable_is_none() -> None:
    absent = RouteServer(_rule_routes([], None, {"protection": {"enabled": False}}, httpx.Response(404)))
    assert hub(REPO, absent).rule_facts("main") == NO_RULES
    # 従来の保護がある（か有無を読めない）のに詳細を読めなければ None（比べずに入れない）
    hidden = RouteServer(_rule_routes([], None, {"protection": {"enabled": True}}, httpx.Response(404, json={"message": "no"})))
    assert hub(REPO, hidden).rule_facts("main") is None


def test_rule_facts_merges_classic_protection_with_the_stricter_values() -> None:
    protection = {"required_pull_request_reviews": {"required_approving_review_count": 2}, "enforce_admins": {"enabled": True}}
    server = RouteServer(_rule_routes([], None, {"protection": {"enabled": True}}, httpx.Response(200, json=protection)))
    assert hub(REPO, server).rule_facts("main") == RuleFacts(True, 2, False, False, "never")
    a = RuleFacts(True, 1, True, False, "always", "SQUASH")
    b = RuleFacts(True, 2, False, True, "exempt")
    assert merge_facts(a, b) == RuleFacts(True, 2, True, True, "exempt", "SQUASH")


# --- マージの進め方（merge.method）の確かめ（#4795 の条件 5） --------------------------------------------------

from ndf.adapters.github_rules import MethodFacts, method_facts_of  # noqa: E402
from ndf.adapters import github  # noqa: E402
from ndf.core import merge_method  # noqa: E402

QUEUE_RULE = {"type": "merge_queue", "ruleset_id": 5, "parameters": {"merge_method": "MERGE"}}
STRICT_RULE = {"type": "required_status_checks", "ruleset_id": 5, "parameters": {"strict_required_status_checks_policy": True}}


class _Sent(github.GitHub):
    """`rest`・`graphql` の要求を残し、`answers` の応答を返す `GitHub`（ネットワークへ出ない）。"""

    def __init__(self, answers: dict) -> None:
        super().__init__(REPO, offline_client(lambda request: httpx.Response(500)))
        self.answers, self.sent = answers, []

    def rest(self, method, path, payload=None, params=None):  # type: ignore[no-untyped-def]
        self.sent.append((method, path))
        got = self.answers[(method, path)]
        if isinstance(got, Exception):
            raise got
        return got

    def graphql(self, query, variables):  # type: ignore[no-untyped-def]
        self.sent.append(("GRAPHQL", query, variables))
        got = self.answers[("GRAPHQL", query.split("(", 1)[0].strip())]
        if isinstance(got, Exception):
            raise got
        return got


def test_method_rules_reads_only_the_rule_list() -> None:
    """マージの方式の確かめの読み取り: 送る REST は規則の一覧だけで、ruleset ごと・ブランチ・従来の保護の GET を送らない。"""
    hub = _Sent({("GET", f"/repos/{REPO}/rules/branches/main"): [QUEUE_RULE]})
    assert hub.method_rules("main") == MethodFacts(True, "MERGE", False, True)
    assert hub.sent == [("GET", f"/repos/{REPO}/rules/branches/main")]


def test_method_rules_unreadable_is_none() -> None:
    hub = _Sent({("GET", f"/repos/{REPO}/rules/branches/main"): github.GitHubError("読めない", 403)})
    assert hub.method_rules("main") is None


def test_compare_tip_is_one_get_and_returns_the_compared_tip() -> None:
    """`strict` で足すのは比較の GET 1 回だけで、早送りの確かめに使う本番の HEAD も同じ応答から取る。"""
    path = f"/repos/{REPO}/compare/main...{'a' * 40}"
    hub = _Sent({("GET", path): {"status": "ahead", "base_commit": {"sha": "t" * 40}}})
    assert hub.compare_tip("main", "a" * 40) == (True, "t" * 40)
    hub = _Sent({("GET", path): {"status": "diverged", "base_commit": {"sha": "t" * 40}}})
    assert hub.compare_tip("main", "a" * 40) == (False, "t" * 40) and len(hub.sent) == 1


def _ref_hub(update: object) -> _Sent:
    return _Sent({("GRAPHQL", "query"): {"repository": {"id": "R1"}}, ("GRAPHQL", "mutation"): update})


def test_update_ref_sends_before_oid() -> None:
    """早送りは `updateRefs` に確かめた HEAD（`beforeOid`）と `force: false` を付けて送る。"""
    hub = _ref_hub({"updateRefs": {"clientMutationId": None}})
    assert hub.update_ref("main", "t" * 40, "d" * 40) is None
    _, query, variables = hub.sent[-1]
    assert "updateRefs" in query and "beforeOid: $before" in query and "force: false" in query
    assert variables == {"repo": "R1", "name": "refs/heads/main", "after": "d" * 40, "before": "t" * 40}


def test_update_ref_refused_returns_the_reason_and_unreached_raises() -> None:
    """GitHub が受けて拒んだら理由を返し（呼び手は refused）、届かない・権限の失敗は送出する。"""
    assert "Expected" in (_ref_hub(github.GitHubError("Expected main to point to tttt")).update_ref("main", "t" * 40, "d" * 40) or "")
    for failure in (github.GitHubError("届かない", unreached=True), github.GitHubError("権限", 403)):
        try:
            _ref_hub(failure).update_ref("main", "t" * 40, "d" * 40)
        except github.GitHubError:
            continue
        raise AssertionError("送出しない")


def test_strict_up_to_date_merges_classic_protection_with_rules() -> None:
    """`strict` の最新化の合成: 最新化を従来の保護だけで求め、ほかの規則を ruleset に置いた設定は最新化を求める。"""
    other = {"type": "pull_request", "ruleset_id": 5, "parameters": {"required_approving_review_count": 0}}
    assert method_facts_of([other], classic_strict=True) == MethodFacts(False, None, True, True)
    assert method_facts_of([other], classic_strict=False) == MethodFacts(False, None, False, True)
    assert method_facts_of([], classic_strict=False, classic_present=True) == MethodFacts(False, None, False, True)
    assert method_facts_of([], classic_strict=False) == MethodFacts(False, None, False, False)


def test_rule_refusal_passes_the_combinations_github_enforces() -> None:
    assert merge_method.rule_refusal("direct", "merge", method_facts_of([], False), None) is None
    assert merge_method.rule_refusal("merge-queue", "merge", method_facts_of([QUEUE_RULE], False), None) is None
    assert merge_method.rule_refusal("strict", "merge", method_facts_of([STRICT_RULE], False), True) is None
    assert merge_method.rule_refusal("strict", "merge", method_facts_of([], True), True) is None
    # 規則も保護も無い strict は、head が本番の HEAD を含むときだけ通す（早送り）
    assert merge_method.rule_refusal("strict", "merge", method_facts_of([], False), True) is None


def test_rule_refusal_stops_what_github_does_not_enforce() -> None:
    """条件 5（マージの進め方と GitHub の食い違い）: キューが無い merge-queue・キューがある direct・本番の HEAD を含まない strict・
    最新化を求めない strict・方式の違うキューで止まる。"""
    squash_queue = {"type": "merge_queue", "parameters": {"merge_method": "SQUASH"}}
    assert "merge queue が無い" in (merge_method.rule_refusal("merge-queue", "merge", method_facts_of([], False), None) or "")
    assert "squash" in (merge_method.rule_refusal("merge-queue", "merge", method_facts_of([squash_queue], False), None) or "")
    assert "merge queue がある" in (merge_method.rule_refusal("direct", "merge", method_facts_of([QUEUE_RULE], False), None) or "")
    assert "含まない" in (merge_method.rule_refusal("strict", "merge", method_facts_of([STRICT_RULE], False), False) or "")
    assert "含まない" in (merge_method.rule_refusal("strict", "merge", method_facts_of([], False), None) or "")
    other = {"type": "pull_request", "parameters": {}}
    assert "最新のマージ" in (merge_method.rule_refusal("strict", "merge", method_facts_of([other], False), True) or "")


# --- キューの検査を照らせる構成（#4795 の `merge_method.queue_checkable`） ---------------------------------------------------


def _checkable_rules(app: int = 15368, sha: object = "9" * 40, grouping: str = "ALLGREEN") -> list[dict]:
    flow = {"path": "ci/ndf-release-queue-check.yml", "repository_id": 3, "ref": "refs/heads/main"}
    if sha is not None:
        flow["sha"] = sha
    return [
        {"type": "merge_queue", "parameters": {"grouping_strategy": grouping}},
        {
            "type": "required_status_checks",
            "parameters": {"required_status_checks": [{"context": "ndf-release-config", "integration_id": app}]},
        },
        {"type": "workflows", "parameters": {"workflows": [flow]}},
    ]


def _template_text() -> str:
    from ndf import identity
    from ndf.core import merge_method

    return (identity.ROOT / merge_method.QUEUE_TEMPLATE).read_text(encoding="utf-8")


def test_queue_checkable_passes_the_three_conditions() -> None:
    from ndf.core import merge_method

    assert merge_method.queue_checkable(_checkable_rules(), 15368, _template_text()) == []
    # GitHub Enterprise Server では、読んだ GitHub Actions のアプリの ID と比べる
    assert merge_method.queue_checkable(_checkable_rules(app=42), 42, _template_text()) == []


def test_queue_checkable_lists_each_missing_condition() -> None:
    from ndf.core import merge_method

    assert len(merge_method.queue_checkable(_checkable_rules(grouping="HEADGREEN"), 15368, _template_text())) == 1
    assert len(merge_method.queue_checkable(_checkable_rules(app=1), 15368, _template_text())) == 1
    assert len(merge_method.queue_checkable(_checkable_rules(), None, _template_text())) == 1
    # ブランチ名の ref だけで SHA の無い指定は数えない
    assert merge_method.queue_workflow(_checkable_rules(sha=None)) is None
    assert len(merge_method.queue_checkable(_checkable_rules(sha=None), 15368, _template_text())) == 1
    assert len(merge_method.queue_checkable(_checkable_rules(), 15368, None)) == 1


# --- ndf ci queue-setup のルールセットの読み取り（#5099 の決定 4） ----------------------------------------------------------


def test_5099_find_rulesets_splits_repository_and_organization_rulesets() -> None:
    rules = [
        {"type": "merge_queue", "ruleset_id": 7, "ruleset_source_type": "Repository", "ruleset_source": REPO},
        {"type": "pull_request", "ruleset_id": 7, "ruleset_source_type": "Repository", "ruleset_source": REPO},
        {"type": "workflows", "ruleset_id": 70, "ruleset_source_type": "Organization", "ruleset_source": "devbasex"},
        {"type": "workflows", "ruleset_id": 71, "ruleset_source_type": "Organization", "ruleset_source": "elsewhere"},
    ]
    server = RouteServer({("GET", f"/repos/{REPO}/rules/branches/main"): [httpx.Response(200, json=rules)]})
    got = hub(REPO, server)
    assert github_rules.find_rulesets(got, REPO, None, "main") == [{"id": 7, "types": {"merge_queue", "pull_request"}}]
    assert github_rules.find_rulesets(got, REPO, "DevBasex", "main") == [{"id": 70, "types": {"workflows"}}]


def test_5099_ruleset_reach_resolves_the_default_branch_wildcards_and_literal_names() -> None:
    routes = {
        ("GET", f"/repos/{REPO}"): [httpx.Response(200, json={"default_branch": "main"})],
        ("GET", f"/repos/{REPO}/branches"): [httpx.Response(200, json=[{"name": "main"}, {"name": "release/1"}, {"name": "feat"}])],
    }
    server = RouteServer(routes)
    conditions = {"ref_name": {"include": ["~DEFAULT_BRANCH", "refs/heads/release/*"], "exclude": []}}
    got = github_rules.ruleset_reach(hub(REPO, server), Scope(REPO, None, 7), conditions)
    assert got.branches == {REPO: ["main", "release/1"]} and got.complete
    literal = RouteServer({("GET", f"/repos/{REPO}/branches/gone"): [httpx.Response(404, json={})]})
    got = github_rules.ruleset_reach(
        hub(REPO, literal), Scope(REPO, None, 7), {"ref_name": {"include": ["refs/heads/gone"]}}, {"default_branch": "main"}
    )
    assert got.branches == {REPO: []} and got.complete


def test_5099_ruleset_reach_of_an_organization_ruleset_reads_every_matching_repository() -> None:
    routes = {
        ("GET", "/orgs/devbasex/repos"): [httpx.Response(200, json=[{"name": "ai-plugins", "id": 1, "default_branch": "main"}, {"name": "x", "id": 2, "default_branch": "dev"}, {"name": "y", "id": 3, "default_branch": "main"}])],
        ("GET", "/orgs/devbasex/properties/values"): [httpx.Response(200, json=[{"repository_name": "ai-plugins", "properties": [{"property_name": "tier", "value": "prod"}]}, {"repository_name": "x", "properties": [{"property_name": "tier", "value": "prod"}]}])],
        ("GET", "/repos/devbasex/x/branches"): [httpx.Response(500, json={})],
        ("GET", "/orgs/devbasex"): [httpx.Response(200, json={"public_repos": 1, "total_private_repos": 2})],
    }  # fmt: skip
    conditions = {
        "ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []},
        "repository_property": {"include": [{"name": "tier", "property_values": ["prod"]}], "exclude": []},
    }
    got = github_rules.ruleset_reach(hub(REPO, RouteServer(routes)), Scope(REPO, "devbasex", 70), conditions)
    assert got.branches == {"devbasex/ai-plugins": ["main"], "devbasex/x": ["dev"]} and got.complete
    unread = github_rules.ruleset_reach(
        hub(REPO, RouteServer(routes)), Scope(REPO, "devbasex", 70), {**conditions, "ref_name": {"include": ["~ALL"]}}
    )
    assert unread.branches["devbasex/x"] is None and not unread.complete


@pytest.mark.parametrize(
    ("name", "pattern", "hit"),
    [
        ("release/1", "release/*", True),
        ("release/team/v1", "release/*", False),
        ("release/team/v1", "release/**/*", True),
        ("release/v1", "release/**/*", True),
        ("a/b", "a?b", False),
        ("v1", "v[0-9]", True),
        ("v/", "v[!0-9]", False),
    ],
)
def test_5099_patterns_follow_github_and_a_star_does_not_cross_a_slash(name, pattern, hit) -> None:
    assert github_rules.glob_match(name, pattern) is hit


def test_5099_an_excluded_star_pattern_leaves_deeper_branches_in_the_reach() -> None:
    """`release/*` の除外は `release/team/v1` を外さない（GitHub ではそのブランチにもルールが当たる）。"""
    routes = {("GET", f"/repos/{REPO}/branches"): [httpx.Response(200, json=[{"name": "release/1"}, {"name": "release/team/v1"}])]}
    conditions = {"ref_name": {"include": ["refs/heads/release/**/*"], "exclude": ["refs/heads/release/*"]}}
    got = github_rules.ruleset_reach(hub(REPO, RouteServer(routes)), Scope(REPO, None, 7), conditions, {"default_branch": "main"})
    assert got.branches == {REPO: ["release/team/v1"]}


@pytest.mark.parametrize(
    ("org", "listed"),
    [
        ({"public_repos": 1, "total_private_repos": 2}, [{"name": "ai-plugins", "id": 1, "default_branch": "main"}]),
        ({"public_repos": 1}, [{"name": "ai-plugins", "id": 1, "default_branch": "main"}]),
        ({"public_repos": 1, "total_private_repos": 0}, [{"name": "other", "id": 2, "default_branch": "main"}]),
    ],
)
def test_5099_an_org_reach_is_incomplete_when_the_token_cannot_list_every_repository(org, listed) -> None:
    """組織の件数より少ない一覧・件数を読めない・対象のリポジトリが一覧に無いときは、読み切れていないとする。"""
    routes = {
        ("GET", "/orgs/devbasex/repos"): [httpx.Response(200, json=listed)],
        ("GET", "/orgs/devbasex"): [httpx.Response(200, json=org)],
    }
    conditions = {"ref_name": {"include": ["~DEFAULT_BRANCH"]}}
    got = github_rules.ruleset_reach(hub(REPO, RouteServer(routes)), Scope(REPO, "devbasex", 70), conditions)
    assert not got.complete


def test_5099_comments_since_asks_github_to_narrow_by_the_time() -> None:
    """一覧の絞り込みは GitHub に任せる（`since` を付けて読む）。時刻が無ければ付けない。"""
    rows = [{"id": 11, "node_id": "IC_11", "body": "b"}]
    server = RouteServer({("GET", f"/repos/{REPO}/issues/7/comments"): [httpx.Response(200, json=rows)] * 2})
    assert github_rules.comments_since(hub(REPO, server), 7, "2026-12-02T00:00:00Z") == rows
    assert server.sent("GET")[0].url.params["since"] == "2026-12-02T00:00:00Z"
    github_rules.comments_since(hub(REPO, server), 7)
    assert "since" not in server.sent("GET")[1].url.params


def test_5099_comment_edits_of_reads_the_edit_fields_by_node_id_and_drops_comments_without_them() -> None:
    node = {
        "comment_id": 11, "body": "b", "url": "u", "last_edited_at": None, "includes_created_edit": False,
        "created_at": "2026-12-02T00:00:00Z", "author": {"login": "alice", "databaseId": 5},
    }  # fmt: skip
    no_created = {**node, "comment_id": 12, "created_at": None}
    no_edit = {k: v for k, v in node.items() if k != "last_edited_at"} | {"comment_id": 13}
    server = RouteServer({("POST", "/graphql"): [httpx.Response(200, json={"data": {"nodes": [node, no_created, no_edit]}})]})
    got = github_rules.comment_edits_of(hub(REPO, server), [{"node_id": f"IC_{n}"} for n in (11, 12, 13)])
    assert [c["comment_id"] for c in got] == [11, 12]
    assert got[0] == dict(zip(github_rules.EDIT_KEYS, (11, "alice", 5, "b", "u", None, False, "2026-12-02T00:00:00Z")))
    assert got[1]["created_at"] is None
    assert b"IC_11" in server.sent("POST")[0].content and len(server.sent("POST")) == 1
    assert github_rules.comment_edits_of(hub(REPO, server), []) == [] and len(server.sent("POST")) == 1


@pytest.mark.parametrize(
    ("membership", "admin"), [({"role": "admin", "state": "active"}, True), ({"role": "member", "state": "active"}, False), (None, False)]
)
def test_5099_is_admin_of_an_organization_ruleset_needs_an_active_owner(membership, admin) -> None:
    response = httpx.Response(200, json=membership) if membership is not None else httpx.Response(404, json={})
    server = RouteServer({("GET", "/orgs/devbasex/memberships/alice"): [response]})
    assert github_rules.is_admin(hub(REPO, server), Scope(REPO, "devbasex", 70), "alice") is admin


def test_5099_is_admin_does_not_turn_a_token_without_the_members_permission_into_a_non_owner() -> None:
    """照会の権限が無い（403）ときは、オーナーでないとは言えないので偽にせず GitHubError を投げる（呼び手が要る権限を示す）。"""
    server = RouteServer({("GET", "/orgs/devbasex/memberships/alice"): [httpx.Response(403, json={"message": "Forbidden"})]})
    with pytest.raises(github.GitHubError) as caught:
        github_rules.is_admin(hub(REPO, server), Scope(REPO, "devbasex", 70), "alice")
    assert caught.value.status == 403


def test_5099_workflow_reach_reads_the_sharing_only_for_a_private_repository() -> None:
    public = RouteServer({("GET", "/repos/devbasex/ci"): [httpx.Response(200, json={"visibility": "public"})]})
    assert github_rules.workflow_reach(hub(REPO, public), "devbasex/ci") == github_rules.Reach("public", "")
    assert public.sent("GET")[-1].url.path == "/repos/devbasex/ci"
    private = RouteServer({
        ("GET", "/repos/devbasex/ci"): [httpx.Response(200, json={"visibility": "private"})],
        ("GET", "/repos/devbasex/ci/actions/permissions/access"): [httpx.Response(200, json={"access_level": "organization"})],
    })  # fmt: skip
    assert github_rules.workflow_reach(hub(REPO, private), "devbasex/ci") == github_rules.Reach("private", "organization")


def test_5099_with_rules_adds_only_the_added_rules_and_replaces_the_same_type() -> None:
    """足す規則だけを加え、同じ種類の規則は置き換え、ほかの規則と項目（条件・適用・除外）は変えない。外すチェックだけを外す。"""
    queue = {"type": "merge_queue", "parameters": {"grouping_strategy": "HEADGREEN", "merge_method": "MERGE"}}
    checks = {
        "type": "required_status_checks",
        "parameters": {"required_status_checks": [{"context": "a"}, {"context": "b", "integration_id": 1}]},
    }
    ruleset = {
        "id": 7,
        "name": "protect",
        "enforcement": "active",
        "conditions": {"ref_name": {}},
        "rules": [queue, {"type": "deletion"}, checks],
    }
    green = {"type": "merge_queue", "parameters": {"grouping_strategy": "ALLGREEN", "merge_method": "MERGE"}}
    got = github_rules.with_rules(ruleset, [green], [{"context": "b", "integration_id": 1}])
    assert got["rules"] == [
        green,
        {"type": "deletion"},
        {"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "a"}]}},
    ]
    assert {k: got[k] for k in ("name", "enforcement", "conditions")} == {k: ruleset[k] for k in ("name", "enforcement", "conditions")}
    assert ruleset["rules"][0] is queue and queue["parameters"]["grouping_strategy"] == "HEADGREEN"  # 元の JSON は変えない
    workflows = {"type": "workflows", "parameters": {"workflows": []}}
    assert github_rules.with_rules(ruleset, [workflows])["rules"][-1] == workflows


def test_5099_put_ruleset_sends_the_body_to_the_ruleset_path() -> None:
    body = {"name": "org", "enforcement": "active", "conditions": {}, "rules": []}
    server = RouteServer({("PUT", "/orgs/o/rulesets/70"): [httpx.Response(200, json={"id": 70})]})
    checked: list[int] = []
    got = github_rules.put_ruleset(hub(REPO, server), Scope(REPO, "o", 70), body, lambda: checked.append(len(server.seen)))
    assert got == {"id": 70} and checked == [0]  # 送る直前（まだ何も送っていない時点）に突き合わせを呼ぶ
    assert json.loads(server.sent("PUT")[0].content) == body
