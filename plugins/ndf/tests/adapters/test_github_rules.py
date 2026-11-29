"""本番ブランチの ruleset と従来のブランチ保護の事実（`ndf.adapters.github_rules` と `GitHub.rule_facts`）。

githubkit へ `httpx.MockTransport` を渡し、ネットワークへ出ない。
"""

from __future__ import annotations

import httpx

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
