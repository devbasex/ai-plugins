"""本番ブランチの ruleset と従来のブランチ保護の事実（`ndf.adapters.github_rules` と `GitHub.rule_facts`）。

githubkit へ `httpx.MockTransport` を渡し、ネットワークへ出ない。
"""

from __future__ import annotations


import httpx
import pytest

from ndf.adapters import github_rules
from ndf.adapters.github_rules import NO_RULES, RuleFacts, merge_facts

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


# --- ルールセットのパターンとコメントの編集の情報（#5099） ----------------------------------------------------------------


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
