"""リリースとマージをブランチ戦略の設定で動かす（#3672・#3681・#3720）。

代表の 5 種の設定（`tests/fixtures/branch_strategy/`。10 系のテストも同じファイルを読む）から、版上げの PR の経路と
マージの主体と方式が 10 系（`release_lib/strategy_route.route_of`・`release_lib/land.py`）と同じ値になること、
承認の後に head が動いたら入れないこと（#3661）、証跡の書き手が 1 つで今の head の回答があれば問わないこと（#3671）を確かめる。
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from ndf.adapters import github_merge
from ndf.adapters.github import Authored, GitHubError, MergeOutcome
from ndf.adapters.github_merge import Dequeued
from ndf.adapters.github_rules import RuleFacts
from ndf.core.branch_strategy import Strategy
from ndf.core import release_approval
from ndf.domains.release import approval_decide, land, land_checks, land_outcome, land_version, route_decide, trail

import merge_hub

from ._fakes import KINDS, FakeHub, pull, section, strategy

H1, H2, TIP = "1" * 40, "2" * 40, "c" * 40

# 種類: (スプリントの PR のマージ先, 版上げの PR の起点（None は無し）, マージ先, 同期の PR, 主体, 方式)。10 系の test_branch_strategy.EXPECT と同じ
EXPECT = {
    "web-develop": ("develop", "develop", "main", True, "ndf", "direct"),
    "web-trunk": ("main", None, "main", False, "ndf", "merge-queue"),
    "mobile": ("develop", "main", "main", True, "ndf", "direct"),
    "docs": ("main", None, "main", False, "ndf", "strict"),
    "plugin": ("main", "main", "main", False, "ndf", "merge-queue"),
}


@pytest.mark.parametrize("kind", KINDS)
def test_five_kinds_route_and_landing(kind: str) -> None:
    """受け入れ条件 1（#3681）: 5 種の設定から、リリースの PR とマージの主体と方式を 10 系と同じ値で返す。"""
    s = strategy(kind)
    sprint_to, source, target, sync, actor, method = EXPECT[kind]
    assert s.pr_target("sprint") == sprint_to and s.pr_target("release") == "main"
    r = route_decide.route_of(s)
    assert (r.source if r.release_pr else None) == source and r.target == target and r.sync is sync
    landing = route_decide.landing_of(s)
    assert (landing.actor, landing.method, landing.admin) == (actor, method, False)
    # 人へ問う承認は正式版 1 本につき 1 回（リリース承認ゲートだけ。ruleset の承認を求めない）
    assert s.section["approval"]["via"] == "gate"
    assert trail.trail_writer(s, merged_by_human=False) == trail.WRITER_ANSWER


def test_route_without_version_store_is_the_pr_itself() -> None:
    s = section("web-develop")
    s["release"].update(version_store={"kind": "none"}, tag=None, github_release=False)
    r = route_decide.route_of(Strategy(s))
    assert r.release_pr and not r.bump and (r.source, r.target) == ("develop", "main")


def test_issue_5119_bundle_pull_needs_a_trunk_setting_that_merges_with_merge_commits_and_has_versions() -> None:
    """まとめの PR として扱うのは、ブランチ名がまとめの書式で、設定がまとめたリリースの対象（trunk・`merge.commit` が `merge`・
    バージョン番号あり）のときだけ。ブランチ名だけで決めない。"""
    plugin = Strategy(section("plugin"))
    assert route_decide.bundle_unsupported(plugin) is None
    assert route_decide.is_bundle_pull(plugin, "release/bundle-12-13")
    assert not route_decide.is_bundle_pull(plugin, "release/v1.2.3") and not route_decide.is_bundle_pull(plugin, "feat/12")
    for change, why in (
        ({"merge": {"actor": "ndf", "method": "merge-queue", "commit": "squash", "admin": False}}, "merge.commit"),
        ({"merge": {"actor": "ndf", "method": "merge-queue", "commit": "rebase", "admin": False}}, "merge.commit"),
        ({"release_strategy": "release_branch"}, "trunk"),
        (
            {"release": {**section("plugin")["release"], "version_store": {"kind": "none"}, "tag": None, "github_release": False}},
            "バージョン番号",
        ),
    ):
        got = Strategy({**section("plugin"), **change})
        assert why in (route_decide.bundle_unsupported(got) or ""), change
        assert not route_decide.is_bundle_pull(got, "release/bundle-12-13")
    assert route_decide.bundle_unsupported(Strategy(section("web-develop"))) is not None  # merge_base_branch


def test_pr_5197_bundle_pull_needs_merge_queue() -> None:
    """PR 5197 の r1-4・r1-6・r1-21: 版上げの PR を組む対象（`bundle_unsupported` が None）でも、まとめの PR は `merge-queue` の
    設定だけで扱う。`strict`・`direct` は本番ブランチの先頭と PR の HEAD を入るときに両方固定できない。"""
    for method in ("strict", "direct"):
        got = Strategy({**section("plugin"), "merge": {"actor": "ndf", "method": method, "commit": "merge", "admin": False}})
        assert route_decide.bundle_unsupported(got) is None, method
        assert "merge-queue" in (route_decide.bundle_pull_unsupported(got) or ""), method
        assert not route_decide.is_bundle_pull(got, "release/bundle-12-13"), method
    assert route_decide.bundle_pull_unsupported(Strategy(section("plugin"))) is None


def test_admin_only_with_direct() -> None:
    """I6: 迂回は `method: direct` で `admin: true` のときだけ。"""
    assert route_decide.landing_of(strategy("web-develop", admin=True)).admin
    assert not route_decide.landing_of(strategy("plugin", admin=True)).admin


# --- 本番ブランチの ruleset とセクションの食い違い（I10）と、方式ごとの確かめ（I7） ----------------------------


def facts(**kw: Any) -> RuleFacts:
    base: dict[str, Any] = {"present": True, "approvals": 0, "queue": False, "up_to_date": False, "bypass": None}
    return RuleFacts(**{**base, **kw})


def test_ruleset_mismatch() -> None:
    plugin = strategy("plugin")
    assert land_checks.ruleset_mismatch(plugin, facts(queue=True)) == []
    assert land_checks.ruleset_mismatch(plugin, facts(queue=True, approvals=1))[0]["key"] == "approval.via"
    assert land_checks.ruleset_mismatch(plugin, facts(queue=False))[0]["key"] == "merge.method"
    assert land_checks.ruleset_mismatch(plugin, facts(present=False))[0]["key"] == "merge.method"
    assert land_checks.ruleset_mismatch(plugin, facts(queue=True, queue_merge_method="MERGE")) == []
    assert land_checks.ruleset_mismatch(plugin, facts(queue=True, queue_merge_method="SQUASH"))[0]["key"] == "merge.commit"
    assert land_checks.ruleset_mismatch(strategy("docs"), facts(present=False)) == []
    assert land_checks.ruleset_mismatch(strategy("docs"), facts())[0]["ruleset"] == "最新のマージを求めない"
    admin = strategy("web-develop", admin=True)
    assert land_checks.ruleset_mismatch(admin, facts(approvals=1, bypass="pull_requests_only")) == []
    assert land_checks.ruleset_mismatch(admin, facts(approvals=1, bypass="exempt"))[0]["key"] == "merge.admin"


def test_check_production_pr() -> None:
    plugin, docs, dev = strategy("plugin"), strategy("docs"), strategy("web-develop")
    prod = {"tip": TIP, "version": "1.0.0"}
    assert land_checks.check_production_pr(plugin, {"bump": True, "cut_version": "1.0.0", "number": 1}, prod, []) is None
    assert land_checks.check_production_pr(plugin, {"bump": True, "cut_version": "0.9.0", "number": 1}, prod, [])
    assert land_checks.check_production_pr(plugin, {"bump": True, "cut_version": "1.0.0", "number": 1}, prod, [{"number": 2, "bump": True}])
    assert land_checks.check_production_pr(plugin, {"bump": False}, prod, []) is None
    # 版数を比べられない PR（bump が None）は版上げとして確かめる
    assert land_checks.check_production_pr(plugin, {"bump": None, "cut_version": None, "number": 1}, prod, [])
    # 切った時点か本番の版数を読めなければ、両方 None でも衝突を確かめずに通さない
    unread = land_checks.check_production_pr(plugin, {"bump": None, "cut_version": None, "number": 1}, {"tip": TIP, "version": None}, [])
    assert unread is not None and "版数を読めない" in unread
    # merge-queue は HEAD を含まなくても、版数が衝突しなければ通る（含むことを求めない）
    assert (
        land_checks.check_production_pr(plugin, {"bump": True, "cut_version": "1.0.0", "number": 1, "contains_tip": False}, prod, [])
        is None
    )
    assert land_checks.check_production_pr(docs, {"contains_tip": False}, prod, [])
    assert land_checks.check_production_pr(docs, {"contains_tip": True}, prod, []) is None
    assert land_checks.check_production_pr(dev, {}, prod, []) is None


# --- 承認済みのコミットだけを入れる（#3661。テスト設計の 17・19） -----------------------------------------------


MAT = trail.material_digest("資料")


def _asked(answer: str, sha: str) -> list[Authored]:
    """利用者が提示された資料（`MAT`）へ回答した証跡（提示と回答の 2 件。#4446）。"""
    shown = Authored("octocat", "OWNER", approval_decide.render_request("資料", sha, MAT))
    return [shown, Authored("octocat", "OWNER", approval_decide.render_trail(answer, sha, trail.USER_BY, MAT))]


@dataclass
class StrategyHub(FakeHub):
    """本番ブランチの HEAD・版数・比べ・キューを返す偽物。`versions` は ref → 版数、`behind` は head が HEAD に遅れる数。"""

    versions: dict[str, str] = field(default_factory=dict)
    behind: int = 0
    fork: str = TIP  # head と本番の分岐点（版上げの PR を切った時点）

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        if method == "GET" and path == "/repos/o/r/branches/main":
            return {"commit": {"sha": TIP}}
        if method == "GET" and path.startswith("/repos/o/r/compare/"):
            return {"merge_base_commit": {"sha": self.fork}, "behind_by": self.behind}
        if method == "GET" and "/contents/" in path:
            ref = params["ref"]
            if ref not in self.versions:
                return None
            raw = json.dumps({"version": self.versions[ref]}).encode("utf-8")
            return {"encoding": "base64", "content": base64.b64encode(raw).decode("ascii")}
        return super().rest(method, path, payload, params)


def _queue_hub(head: str, approved: str, **kw: Any) -> StrategyHub:
    """plugin（trunk・merge-queue）の版上げの PR。本番ブランチは merge queue（merge commit）を持つ。"""
    hub = StrategyHub(pulls={7: pull(head=head)}, comments_of={7: _asked("approved", approved)}, **kw)
    hub.versions = {TIP: "1.0.0", head: "1.0.1"}
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = [{"type": "merge_queue", "parameters": {"merge_method": "MERGE"}}]
    hub.graphql_data = {"repository": {"mergeQueue": {"entries": {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}
    return hub


def _lander(hub: FakeHub, s: Strategy) -> land.Lander:
    def wait(reader: Any, budget: float) -> Any:
        from ndf.adapters import ci

        return ci.WatchResult(ci.Reading([], [], [], [], [], [], True), 1, 0.0, 0.0)

    return land.Lander(hub, s, 60.0, wait=wait)


def test_issue_3661_head_moved_after_approval_neither_merges_nor_enqueues() -> None:
    """#3661: 承認の後に head が動いた（承認は H1、今の head は H2）なら、マージも merge queue への追加もせずに承認を取り直すリクエストで止まる。"""
    hub = _queue_hub(head=H2, approved=H1)
    done = _lander(hub, strategy("plugin")).land(7)
    assert not done.merged and done.kind == "refused" and land.REAPPROVE in done.detail
    assert hub.merged == [] and hub.merge_jumps == []


def test_approved_release_pr_goes_to_the_head_of_the_queue() -> None:
    """承認済みのコミットの版上げの PR は、設定の履歴の作り方で、キューの先頭へ入れる（決定 18）。同期の PR は作らない（trunk）。"""
    hub = _queue_hub(head=H1, approved=H1)
    done = _lander(hub, strategy("plugin")).land(7)
    assert done.merged and hub.merged == [7] and hub.merge_jumps == [True] and hub.merge_methods == ["merge"]
    assert not any(path == "/repos/o/r/pulls" and method == "POST" for method, path, _ in hub.requests)


def test_release_pr_stops_when_the_production_version_moved() -> None:
    """merge-queue: 本番ブランチの版数が切った時点と違えば、キューへ入れずに止まる。"""
    hub = _queue_hub(head=H1, approved=H1)
    hub.fork = "f" * 40
    hub.versions.update({hub.fork: "1.0.0", TIP: "1.0.1", H1: "1.0.1"})
    done = _lander(hub, strategy("plugin")).land(7)
    assert not done.merged and done.kind == "refused" and hub.merged == []


def test_bump_of_treats_no_version_anywhere_as_not_a_bump() -> None:
    """任意の保存先（plugin）で切った時点・head・本番のどれにも版数が無い PR は版上げでない。片側だけ読めなければ None。
    明示の保存先（json）で版数がどこにも無いのは設定の誤りで None（衝突を確かめずに通さない）。"""
    assert land_checks.bump_of("1.0.0", "1.0.1", "1.0.0", optional=True) is True
    assert land_checks.bump_of("1.0.0", "1.0.0", "1.0.0", optional=True) is False
    assert land_checks.bump_of(None, None, None, optional=True) is False
    assert land_checks.bump_of(None, None, None, optional=False) is None
    assert land_checks.bump_of(None, "1.0.1", None, optional=True) is None
    assert land_checks.bump_of(None, None, "1.0.0", optional=True) is None


def test_pr_passes_when_no_ref_has_a_version() -> None:
    """plugin（merge-queue）でプラグインの定義に版数が無いリポジトリでも、PR を「版数を読めない」で止めず、版上げとして扱わない。"""
    hub = _queue_hub(head=H1, approved=H1)
    hub.versions = {}
    done = _lander(hub, strategy("plugin")).land(7)
    assert done.merged and hub.merged == [7] and hub.merge_jumps == [False]


def test_pr_stops_when_a_declared_json_store_has_no_version() -> None:
    """明示の保存先（json）の path・pointer を誤り、どの時点にも版数が無い merge-queue の設定は、版数の衝突を確かめずに入れない。"""
    s = section("plugin")
    s["release"]["version_store"] = {"kind": "json", "path": "package.json", "pointer": "/version"}
    hub = _queue_hub(head=H1, approved=H1)
    hub.versions = {}
    done = _lander(hub, Strategy(s)).land(7)
    assert not done.merged and done.kind == "refused" and hub.merged == []


def test_merge_base_branch_without_a_version_store_takes_the_base_pr() -> None:
    """版数を持たない merge_base_branch はベースブランチから本番への PR そのものを入れ、リリースのブランチ名を求めない。"""
    s = section("web-develop")
    s["release"]["version_store"] = {"kind": "none"}
    hub = FakeHub(pulls={7: pull(ref="develop")}, trusted=set())
    done = _lander(hub, Strategy(s)).land(7)
    assert not done.merged and done.kind == "refused" and "token" in done.detail


def test_strict_reads_no_version_files() -> None:
    """strict は HEAD を含むかだけを見て、版数の保存先（マーケットプレイスの登録）も版数のファイルも読まない。"""
    s = section("docs")
    s["release"]["version_store"] = {"kind": "plugin"}
    hub = _ReadingHub(pulls={7: pull(head=H1, ref="sprint/x")}, comments_of={7: _asked("approved", H1)})
    hub.versions = {TIP: "1.0.0", H1: "1.0.0"}
    hub.responses[("GET", f"/repos/o/r/git/commits/{H1}")] = {"tree": {"sha": "t" * 40}}
    hub.responses[("POST", "/repos/o/r/git/commits")] = {"sha": "d" * 40}
    assert _lander(hub, Strategy(s)).land(7).merged
    assert not any("/contents/" in path for path in hub.paths)


@dataclass
class _ReadingHub(StrategyHub):
    """読んだ REST のパスをすべて `paths` に残す偽物（版数のファイルを読まないことを確かめる）。"""

    paths: list[str] = field(default_factory=list)

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        self.paths.append(path)
        return super().rest(method, path, payload, params)


def test_mismatched_or_unreadable_ruleset_stops_without_merging() -> None:
    """I10: 設定が merge-queue なのに本番ブランチにキューが無い・ruleset を読めないときは、比べずに入れない。"""
    hub = _queue_hub(head=H1, approved=H1)
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = []
    done = _lander(hub, strategy("plugin")).land(7)
    assert not done.merged and "merge.method" in done.detail and hub.merged == []
    hub = _queue_hub(head=H1, approved=H1, rules_unreadable=True)
    done = _lander(hub, strategy("plugin")).land(7)
    assert not done.merged and "読めない" in done.detail and hub.merged == []


def _strict_hub(head: str, approved: str, behind: int) -> StrategyHub:
    """docs（trunk・production_pr・strict）のスプリントの PR。本番ブランチに ruleset が無い（private の Free）。"""
    hub = StrategyHub(pulls={7: pull(head=head, ref="sprint/x")}, comments_of={7: _asked("approved", approved)}, behind=behind)
    hub.responses[("GET", f"/repos/o/r/git/commits/{head}")] = {"tree": {"sha": "t" * 40}}
    hub.responses[("POST", "/repos/o/r/git/commits")] = {"sha": "d" * 40}
    return hub


def test_strict_without_ruleset_fast_forwards_only_a_head_that_contains_the_tip() -> None:
    """I7: ruleset の無い strict は、head が本番の HEAD を含まなければ止まり、含めば確かめた HEAD からの早送りで入れる。"""
    hub = _strict_hub(H1, H1, behind=1)
    done = _lander(hub, strategy("docs")).land(7)
    assert not done.merged and done.kind == "refused" and not any(m == "UPDATE_REF" for m, _, _ in hub.requests)
    hub = _strict_hub(H1, H1, behind=0)
    done = _lander(hub, strategy("docs")).land(7)
    assert done.merged and done.production_sha == "d" * 40 and hub.merged == []
    made = next(p for m, path, p in hub.requests if (m, path) == ("POST", "/repos/o/r/git/commits"))
    assert made["parents"] == [TIP, H1] and f"{land_checks.TRAILER_HEAD}: {H1}" in made["message"]
    # 参照は、確かめた本番の HEAD から動いていないときだけ進める（`beforeOid`。#4795）
    ref = next(p for m, branch, p in hub.requests if (m, branch) == ("UPDATE_REF", "main"))
    assert ref == {"before": TIP, "after": "d" * 40}
    # 承認の後に head が動けば早送りもしない（#3661）
    hub = _strict_hub(H2, H1, behind=0)
    assert not _lander(hub, strategy("docs")).land(7).merged and not any(m == "UPDATE_REF" for m, _, _ in hub.requests)
    # 確かめた後に本番の HEAD が動けば、GitHub が参照の更新を拒み、入れない（#4795）
    hub = _strict_hub(H1, H1, behind=0)
    hub.ref_moved = True
    done = _lander(hub, strategy("docs")).land(7)
    assert not done.merged and done.kind == "refused" and "進んだ" in done.detail


def test_a_pull_closed_by_a_squash_fast_forward_resumes_the_sync_to_the_base() -> None:
    """`strict` の squash の早送りは PR をマージ済みにせず閉じる。本番に正規の squash があれば、ベースブランチへ戻す。"""
    squashed, tree = "d" * 40, {"sha": "e" * 40}
    hub = FakeHub(pulls={7: pull(head=H1)._replace(state="closed"), 9: pull(number=9, head=TIP, base="develop", ref="main")})
    message = f"Land #7\n\n{land_checks.trailers(7, H1, TIP)}\n"
    hub.commits_of["main"] = [{"sha": squashed, "commit": {"message": message}}]
    hub.responses[("GET", f"/repos/o/r/git/commits/{squashed}")] = {"message": message, "tree": tree}
    hub.responses[("GET", f"/repos/o/r/git/commits/{H1}")] = {"message": "Release", "tree": tree}
    hub.responses[("GET", f"/repos/o/r/compare/main...{squashed}")] = {"status": "identical"}
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 9}
    done = _lander(hub, strategy("web-develop", method="strict", commit="squash")).land(7)
    assert done.merged and done.production_sha == squashed and done.sync_pr == 9 and hub.merged == [9]


def _review(state: str, sha: str, login: str = "octocat", at: str = "2026-01-01T00:00:00Z") -> dict:
    return {"state": state, "commit_id": sha, "user": {"login": login}, "submitted_at": at}


def _by_review(kind: str) -> Strategy:
    s = section(kind)
    s["approval"]["via"] = "review"
    return Strategy(s)


def test_review_approval_is_required_even_for_fast_forward() -> None:
    """`approval.via: review`: ruleset の無い早送りでも、write 以上の人が今の head を承認したレビューが無ければ入れない。"""
    hub = _strict_hub(H1, H1, behind=0)
    hub.comments_of = {}
    done = _lander(hub, _by_review("docs")).land(7)
    assert not done.merged and done.kind == "refused" and "レビュー" in done.detail
    assert not any(m == "UPDATE_REF" for m, _, _ in hub.requests)
    # write の権限を持たない人の承認・古い head への承認・承認の後の変更要求は数えない
    for reviews in (
        [_review("APPROVED", H1, login="mallory")],
        [_review("APPROVED", H2)],
        [_review("APPROVED", H1), _review("CHANGES_REQUESTED", H1, at="2026-01-02T00:00:00Z")],
    ):
        hub = _strict_hub(H1, H1, behind=0)
        hub.reviews_of = {7: reviews}
        assert not _lander(hub, _by_review("docs")).land(7).merged
    hub = _strict_hub(H1, H1, behind=0)
    hub.comments_of = {}
    hub.reviews_of = {7: [_review("COMMENTED", H2), _review("APPROVED", H1)]}
    assert _lander(hub, _by_review("docs")).land(7).merged


def test_queue_wait_reads_the_review_under_review_approval() -> None:
    """`approval.via: review`: キューの待ちの承認の確かめも GitHub のレビューで読み、NDF の証跡を求めない。"""
    hub = _queue_hub(head=H1, approved=H1)
    hub.comments_of = {}
    hub.reviews_of = {7: [_review("APPROVED", H1)]}
    lander = _lander(hub, _by_review("plugin"))
    assert lander._queued_refusal(hub.pull(7), hub.pull(7)) is None
    hub.reviews_of = {}
    refused = lander._queued_refusal(hub.pull(7), hub.pull(7))
    assert refused is not None and refused.kind == "refused"


def test_approved_release_pr_outside_the_queue_holds_other_prs() -> None:
    """決定 18: キューの外の、今の head が承認された版上げの PR を `approved_release` の行で足し、版上げでない PR を保留する。"""
    hub = _queue_hub(head=H1, approved=H1)
    hub.pulls[9] = pull(number=9, head=H2)
    hub.versions[H2] = "1.0.2"
    hub.open_at = [(7, H1), (8, "8" * 40), (9, H2)]
    lander = _lander(hub, strategy("plugin"))
    rows = lander._queue_rows(8, land_checks.ProductionSnapshot(TIP, "1.0.0", lander._version_rows(TIP)))
    assert rows == [{"number": 7, "bump": True, "approved_release": True}]
    why = land_checks.check_production_pr(strategy("plugin"), {"number": 8, "bump": False}, {"tip": TIP, "version": "1.0.0"}, rows)
    assert why is not None and "#7" in why


def test_manifest_path_follows_the_marketplace_source() -> None:
    """版数の読み先は `plugins.load` と同じくマーケットプレイスの `source` から求める（`./tools/kit` の配置も読む）。
    登録を読めない・名前の行が無ければ `plugins/<名前>` と根の候補へ戻す。"""
    s = section("plugin")
    s["release"]["plugin"] = "kit"
    kit = Strategy(s)
    files = {
        ".claude-plugin/marketplace.json": json.dumps({"plugins": [{"name": "kit", "source": "./tools/kit"}]}),
        "tools/kit/.claude-plugin/plugin.json": json.dumps({"version": "2.3.4"}),
    }
    assert land_version.manifest_paths(kit, files.get) == ["tools/kit/.claude-plugin/plugin.json"]
    assert land_version.read_version(land_version.version_rows(kit, files.get), files.get) == "2.3.4"
    assert land_version.manifest_paths(kit, {}.get) == ["plugins/kit/.claude-plugin/plugin.json", ".claude-plugin/plugin.json"]
    broken = {".claude-plugin/marketplace.json": "{"}
    assert land_version.manifest_paths(kit, broken.get)[0] == "plugins/kit/.claude-plugin/plugin.json"
    # 根に置いたプラグイン（source が `./`）は根の定義を読む（先頭にスラッシュを付けない）
    root = {
        ".claude-plugin/marketplace.json": json.dumps({"plugins": [{"name": "kit", "source": "./"}]}),
        ".claude-plugin/plugin.json": json.dumps({"version": "3.0.0"}),
    }
    assert land_version.manifest_paths(kit, root.get) == [".claude-plugin/plugin.json"]
    assert land_version.read_version(land_version.version_rows(kit, root.get), root.get) == "3.0.0"


def test_human_actor_is_left_to_the_human() -> None:
    """`merge.actor: human` なら NDF はマージしない。"""
    hub = _queue_hub(head=H1, approved=H1)
    done = _lander(hub, strategy("plugin", actor="human")).land(7)
    assert not done.merged and done.kind == land.HUMAN_KIND and hub.merged == []


# --- 証跡の書き手は 1 つ・今の head の回答があれば問わない（#3671。テスト設計の 18） ---------------------------


def test_trail_writer_one_per_case_3671() -> None:
    s = section("plugin")
    assert trail.trail_writer(Strategy(s), False) == trail.WRITER_ANSWER
    assert trail.trail_writer(Strategy(s), True) == trail.WRITER_LAND
    s["merge"]["actor"] = "human"
    assert trail.trail_writer(Strategy(s), False) == trail.WRITER_LAND
    s["approval"]["via"] = "review"
    assert trail.trail_writer(Strategy(s), False) == trail.WRITER_GITHUB


def test_issue_3671_present_does_not_ask_again_when_the_head_has_an_answer() -> None:
    """#3671: 今の head への回答が既にあれば、承認資料を提示せず（質問を送らず）その判定を返す。古い head の回答なら問う。"""
    material = "\n".join(release_approval.material_lines(H1, "main", "c1")) + "\n"
    trunk = strategy("web-trunk")
    hub = merge_hub.ReleaseHub(pulls_of={7: merge_hub.pull(head=H1)})
    asked = trail.present(hub, 7, material, trunk)
    shown = trail.Shown(H1, trail.material_digest(material), asked.presentation, 0)
    trail.answer(hub, 7, "approved", trail.USER_BY, shown, trunk)
    again = trail.present(hub, 7, material, trunk)
    assert not again.asked and again.judgment.approved and len(hub.comments(7)) == 3
    hub = merge_hub.ReleaseHub(pulls_of={7: merge_hub.pull(head=H1)}, comments_of={7: _asked("approved", H2)})
    assert trail.present(hub, 7, material, trunk).asked and approval_decide.REQUEST_MARK in hub.comments(7)[-1].body


@pytest.mark.parametrize(
    ("writer", "changed"), [(trail.WRITER_LAND, {"merge": {"actor": "human"}}), (trail.WRITER_GITHUB, {"approval": {"via": "review"}})]
)
def test_issue_3671_only_the_answer_writer_writes_the_answer(writer: str, changed: dict) -> None:
    """#3671: 書き手が回答の手順でない設定では、回答の証跡を書かない（書き手を 2 つにしない）。"""
    hub = FakeHub(pulls={7: pull(head=H1)})
    got = section("web-develop")
    for key, value in changed.items():
        got[key] = {**got[key], **value}
    with pytest.raises(trail.TrailError, match=writer):
        trail.answer(hub, 7, "approved", trail.USER_BY, presented=trail.Shown(H1), strategy=Strategy(got))
    assert hub.comments(7) == []


def test_human_merge_record_is_written_once_by_the_land_writer() -> None:
    """I12: `merge.actor: human` の設定では、人がマージした HEAD の記録を land が 1 回だけ書く。"""
    hub = FakeHub(pulls={7: pull(head=H1, merged=True)})
    lander = _lander(hub, strategy("plugin", actor="human"))
    assert lander.land(7).merged and lander.land(7).merged
    records = [c.body for c in hub.comments(7) if trail.HUMAN_MARK in c.body]
    assert len(records) == 1 and H1 in records[0]


# --- 現状固定: ruleset_mismatch の全経路（I-005 のリファクタリングの前に今の出力を記録する） -------------------------


def _decl(kind: str, merge: dict[str, Any] | None = None, approval: dict[str, Any] | None = None) -> Strategy:
    sec = section(kind)
    sec["merge"].update(merge or {})
    sec["approval"].update(approval or {})
    return Strategy(sec)


def _row(key: str, declared: Any, ruleset: str) -> dict[str, Any]:
    return {"key": key, "declared": declared, "ruleset": ruleset}


@pytest.mark.parametrize(
    ("kind", "merge", "approval", "kw", "expected"),
    [
        # ruleset が無い: merge-queue の設定だけが食い違い（キューの有無は見ない）
        ("web-develop", {}, {}, {"present": False}, []),
        (
            "plugin",
            {},
            {},
            {"present": False, "queue": True},
            [_row("merge.method", "merge-queue", "ruleset が無い（merge queue が無い）")],
        ),
        ("web-develop", {}, {"via": "review"}, {"present": False}, []),
        # キューの有無と設定の食い違い
        ("web-develop", {}, {}, {"queue": True}, [_row("merge.method", "direct", "merge queue あり")]),
        ("plugin", {}, {}, {"queue": False, "queue_merge_method": "SQUASH"}, [_row("merge.method", "merge-queue", "merge queue なし")]),
        # キューのマージ方式（大文字小文字を問わない）
        ("plugin", {}, {}, {"queue": True, "queue_merge_method": "merge"}, []),
        ("web-trunk", {}, {}, {"queue": True}, []),
        (
            "web-trunk",
            {},
            {},
            {"queue": True, "queue_merge_method": "MERGE"},
            [_row("merge.commit", "squash", "merge queue のマージ方式 merge")],
        ),
        # strict と最新のマージ
        ("docs", {}, {}, {"up_to_date": True}, []),
        (
            "docs",
            {},
            {},
            {"queue": True, "approvals": 1},
            [
                _row("merge.method", "strict", "merge queue あり"),
                _row("merge.method", "strict", "最新のマージを求めない"),
                _row("approval.via", "gate", "承認の数 1"),
            ],
        ),
        # admin は承認の数を比べず、迂回の可否だけを見る
        ("web-develop", {"admin": True}, {}, {"approvals": 3}, [_row("merge.admin", True, "迂回の可否 None")]),
        ("web-develop", {"admin": True}, {}, {"bypass": "never"}, [_row("merge.admin", True, "迂回の可否 never")]),
        ("web-develop", {"admin": True}, {}, {"bypass": "always"}, []),
        ("web-develop", {"admin": True}, {"via": "review"}, {"bypass": "always"}, []),
        (
            "docs",
            {"admin": True},
            {},
            {"bypass": "exempt", "approvals": 2},
            [_row("merge.method", "strict", "最新のマージを求めない"), _row("merge.admin", True, "迂回の可否 exempt")],
        ),
        # 承認の経路
        ("web-develop", {}, {}, {"approvals": 1}, [_row("approval.via", "gate", "承認の数 1")]),
        ("web-develop", {}, {"via": "review"}, {"approvals": 0}, [_row("approval.via", "review", "承認の数 0")]),
        ("web-develop", {}, {"via": "review"}, {"approvals": 1}, []),
        # 複数の食い違いは見つけた順に並ぶ
        (
            "plugin",
            {},
            {},
            {"queue": False, "approvals": 2, "queue_merge_method": "SQUASH"},
            [_row("merge.method", "merge-queue", "merge queue なし"), _row("approval.via", "gate", "承認の数 2")],
        ),
    ],
)
def test_ruleset_mismatch_current_behavior(kind: str, merge: dict, approval: dict, kw: dict, expected: list) -> None:
    """現状固定（I-005）。根拠は仕様ではなく今の出力で、行の中身と並びの両方を固定する。"""
    assert land_checks.ruleset_mismatch(_decl(kind, merge, approval), facts(**kw)) == expected


def _held_hub(open_at: list[tuple[int, str]]) -> StrategyHub:
    """承認済みの版上げの PR #7（キューの外）と、版上げでない PR #8・承認されていない版上げの PR #9 が本番ブランチ宛てに開いている。"""
    other = "8" * 40
    hub = _queue_hub(head=H1, approved=H1)
    # `land` はリリースのブランチの PR だけを受ける（plugin）。#8 は版数が本番と同じで版上げでない
    hub.pulls[8] = pull(number=8, head=other)
    hub.pulls[9] = pull(number=9, head=H2)
    hub.comments_of[8] = _asked("approved", other)
    hub.versions.update({other: "1.0.0", H2: "1.0.2"})
    hub.open_at = open_at
    return hub


def test_land_holds_a_non_bump_pr_while_an_approved_release_pr_is_outside_the_queue() -> None:
    """現状固定（I-013）: 公開の `land` を通して決定 18 を固定する。キューの外に今の head が承認された版上げの PR（#7）が
    あれば、版上げでない PR（#8）は入れずに止まる。承認されていない版上げの PR（#9）だけなら保留しない。"""
    hub = _held_hub([(7, H1), (8, "8" * 40), (9, H2)])
    done = _lander(hub, strategy("plugin")).land(8)
    assert not done.merged and done.kind == "refused" and "#7" in done.detail and "#9" not in done.detail
    assert hub.merged == [] and hub.merge_jumps == []
    hub = _held_hub([(8, "8" * 40), (9, H2)])
    done = _lander(hub, strategy("plugin")).land(8)
    assert done.merged and hub.merged == [8] and hub.merge_jumps == [False]


def test_cd_merge_stops_with_no_checks_when_no_check_is_registered(monkeypatch) -> None:
    """CD が打つマージ（`ndf release-steps merge`）も、チェックが 1 つも登録されない PR を `--budget` の終わりまで待たない（#5230）。"""
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    hub = FakeHub(pulls={7: pull(head=H1)})
    monkeypatch.setattr(land.Lander, "required", lambda self, branch: land_checks.Required(["pytest"], {}))
    monkeypatch.setattr(land.Lander, "_runs", lambda self, sha, apps, bots: [])
    limits = {"main": 30.0, "develop": 90.0}
    lander = land.Lander(hub, strategy("plugin"), 3600.0, clock=lambda: now[0], sleep=sleep, no_checks=limits.__getitem__)
    assert lander._watch(hub.pull(7), 3600.0) == "no_checks"
    assert 30.0 <= now[0] < 90.0
    # 本番の変更をベースブランチへ戻す PR は、その PR のマージ先の上限で待つ
    now[0] = 0.0
    hub.pulls[8] = pull(number=8, head=H2, base="develop", ref="main")
    assert lander._watch(hub.pull(8), 3600.0) == "no_checks"
    assert 90.0 <= now[0] < 3600.0


def test_cd_merge_returns_a_refusal_when_the_pr_moves_while_no_check_is_registered(monkeypatch) -> None:
    """CD の待ちの間に、ベースブランチへ戻す PR の HEAD が動けば、動いた後の PR の衝突やチェックの未登録でなく断りを返す。
    本番へのマージは済んでいるので、承認の取り直しでなく、打ち直して戻す PR で続ける手順を返す。"""
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds
        hub.pulls[7] = pull(head=H2, base="develop")._replace(mergeable=False)

    hub = FakeHub(pulls={7: pull(head=H1, base="develop")})
    monkeypatch.setattr(land.Lander, "required", lambda self, branch: land_checks.Required(["pytest"], {}))
    monkeypatch.setattr(land.Lander, "_runs", lambda self, sha, apps, bots: [])
    lander = land.Lander(hub, strategy("plugin"), 3600.0, clock=lambda: now[0], sleep=sleep, no_checks=lambda base: 30.0)
    done = lander._blocker(pull(head=H1, base="develop"), 3600.0, sync=True)
    assert done is not None and done.kind == "refused" and land.REAPPROVE not in done.detail and "戻す PR で続ける" in done.detail


def test_a_sync_pr_moved_to_another_branch_is_not_merged_again() -> None:
    """戻す PR が設定した戻し先と別のブランチを指すようになったら、HEAD が動いていても戻し先のための方式でマージし直さない。"""
    hub = FakeHub(pulls={9: pull(number=9, head=H2, base="feature", ref="main")})
    lander = land.Lander(hub, strategy("plugin"), 60.0)
    refused = land.Landed(False, "refused", "戻す PR が動いた")
    assert lander._sync_again(pull(number=9, head=H1, base=lander.base, ref="main"), refused, 60.0, "merge", False) is refused
    assert hub.merged == []


def test_a_sync_pr_merged_into_another_branch_is_not_counted_as_synced() -> None:
    """断られた後に読み直した戻す PR が、設定した戻し先でない別のブランチへマージ済みなら、戻した成功と扱わない（r5-2）。"""
    hub = FakeHub(pulls={9: pull(number=9, head=H1, base="feature", ref="main", merged=True)})
    lander = land.Lander(hub, strategy("plugin"), 60.0)
    refused = land.Landed(False, "refused", "戻す PR が断られた")
    got = lander._sync_again(pull(number=9, head=H1, base=lander.base, ref="main"), refused, 60.0, "merge", False)
    assert not got.merged


def test_a_sync_pr_merged_elsewhere_after_the_retry_is_not_counted_as_synced(monkeypatch) -> None:
    """マージし直しが断られた後の読み直しでも、マージ先が設定した戻し先のときだけマージ済みを成功と扱う（r5-2）。"""
    hub = FakeHub(pulls={})
    lander = land.Lander(hub, strategy("plugin"), 60.0)
    hub.pulls[9] = pull(number=9, head=H2, base=lander.base, ref="main")

    def lost(*_: Any, **__: Any) -> land.Landed:
        hub.pulls[9] = pull(number=9, head=H2, base="feature", ref="main", merged=True)
        return land.Landed(False, "refused", "断られた")

    monkeypatch.setattr(land.Lander, "_merge", lost)
    refused = land.Landed(False, "refused", "戻す PR が動いた")
    got = lander._sync_again(pull(number=9, head=H1, base=lander.base, ref="main"), refused, 60.0, "merge", False)
    assert not got.merged


def test_a_pull_merged_into_another_branch_is_not_reported_as_merged_onto_the_chosen_base() -> None:
    """マージ先を決めた送り（`merge_onto` の `preflight`）は、別のブランチへマージ済みの PR をマージ済みとしない（r6-2）。"""
    got = github_merge.preflight(pull(number=9, head=H1, base="feature", merged=True), 9, H1, "develop")
    assert got is not None and not got.merged and got.kind == "refused"


def test_a_sync_pr_whose_base_moved_is_not_sent(monkeypatch) -> None:
    """戻す PR を送る直前に、マージ先が設定した戻し先のままかを照らす（HEAD が同じでも、動いたマージ先へは送らない）。"""
    hub = FakeHub(pulls={9: pull(number=9, head=H2, base="feature", ref="main")})
    monkeypatch.setattr(land.Lander, "required", lambda self, branch: land_checks.Required([], {}))
    monkeypatch.setattr(land.Lander, "_runs", lambda self, sha, apps, bots: [])
    lander = land.Lander(hub, strategy("plugin"), 60.0)
    done = lander._merge(pull(number=9, head=H2, base="feature", ref="main"), 60.0, "merge", land.How(sync=True))
    assert not done.merged and done.kind == "refused" and hub.merged == []


def test_a_queued_pr_whose_base_moved_while_waiting_leaves_the_queue() -> None:
    """キューへ入れた後にマージ先が変わった PR は、キューの待ちが読み直した PR で見つけてキューから外す（要求を足さない）。"""
    hub = FakeHub(pulls={9: pull(number=9, head=H2, base="feature", ref="main")}, queued={9})
    lander = land.Lander(hub, strategy("plugin"), 60.0)
    done = lander._await_queue(pull(number=9, head=H2, base=lander.base, ref="main"), 60.0, _queued(ENTRY))
    assert not done.merged and done.kind == "refused" and hub.dequeued == [9] and "マージキューから外した" in done.detail


ENTRY, OTHER_ENTRY = "2026-12-05T00:00:00Z", "2026-12-05T00:09:00Z"


def _queued(entry_at: str | None, before: bool = False) -> MergeOutcome:
    """キューへの追加の結果（`GitHub.merge_onto` の `ci_pending`）。`before` はこの実行の前からキューにあった項目。"""
    return MergeOutcome(False, github_merge.MERGE_QUEUE_PENDING, "キューへ入れた", H2, entry_at=entry_at, queued_before=before)


def test_a_queued_pr_is_not_dequeued_when_its_entry_is_unknown() -> None:
    """入れた項目の追加時刻が分からなければ、PR の番号だけでキューから外さず、残っている見込みと確かめ方を返す。"""
    hub = FakeHub(pulls={9: pull(number=9, head=H2, base="feature", ref="main")}, queued={9})
    lander = land.Lander(hub, strategy("plugin"), 60.0)
    done = lander._await_queue(pull(number=9, head=H2, base=lander.base, ref="main"), 60.0, _queued(None))
    assert done.kind == "refused" and hub.dequeued == [] and "外していない" in done.detail and "PR の画面" in done.detail


def test_a_failed_dequeue_is_not_reported_as_removed() -> None:
    """キューから外す変更が失敗したら、外したと報告せず、キューに残っている見込みと確かめ方を返す。"""
    failed = Dequeued(github_merge.DEQUEUE_FAILED, cause=github_merge.PERMISSION)
    hub = FakeHub(pulls={9: pull(number=9, head=H2, base="feature", ref="main")}, queued={9}, dequeue_result=failed)
    lander = land.Lander(hub, strategy("plugin"), 60.0)
    done = lander._await_queue(pull(number=9, head=H2, base=lander.base, ref="main"), 60.0, _queued(ENTRY))
    assert done.kind == "refused" and "外せなかった" in done.detail and "マージキューから外した" not in done.detail


def test_a_pr_merged_into_another_branch_is_not_reported_as_landed() -> None:
    """キューの待ちでマージ済みと読んだ PR も、マージ先が決めたマージ先でなければ、マージの完了と報告しない。"""
    hub = FakeHub(pulls={9: pull(number=9, head=H2, base="feature", ref="main")._replace(merged=True)})
    lander = land.Lander(hub, strategy("plugin"), 60.0)
    done = lander._await_queue(pull(number=9, head=H2, base=lander.base, ref="main"), 60.0, _queued(ENTRY))
    assert not done.merged and done.kind == "refused" and "feature" in done.detail


def test_a_pr_merged_at_another_head_is_not_reported_as_landed() -> None:
    """キューの待ちでマージ済みと読んだ PR も、HEAD が承認した HEAD でなければ、承認したマージの完了と記録しない。"""
    hub = FakeHub()
    lander = land.Lander(hub, strategy("plugin"), 60.0)
    hub.pulls[9] = pull(number=9, head=H1, base=lander.base, ref="main")._replace(merged=True)
    done = lander._await_queue(pull(number=9, head=H2, base=lander.base, ref="main"), 60.0, _queued(ENTRY))
    assert not done.merged and done.kind == "refused" and H1[:12] in done.detail


@pytest.mark.parametrize(("before", "holds", "removed"), [(True, True, False), (True, False, True), (False, True, True)])
def test_an_entry_queued_before_this_run_is_kept_while_the_current_approval_holds(monkeypatch, before, holds, removed) -> None:
    """承認の失効で止めても、この実行の前からキューにあった項目は、今の承認が同じ HEAD を承認していれば外さない。
    この実行が入れた項目と、今の承認も失効した項目は外す。"""
    hub = FakeHub(queued={9})
    lander = land.Lander(hub, strategy("plugin"), 60.0)
    hub.pulls[9] = pull(number=9, head=H2, base=lander.base, ref="main")
    monkeypatch.setattr(land.Lander, "_queued_refusal", lambda self, p, now: land.Landed(False, "refused", "承認が失効した"))
    monkeypatch.setattr(land.Lander, "_current_approval_holds", lambda self, p: holds)
    done = lander._await_queue(pull(number=9, head=H2, base=lander.base, ref="main"), 60.0, _queued(ENTRY, before))
    assert done.kind == "refused" and (hub.dequeued == [9]) is removed
    assert (land.KEPT_BY_CURRENT in done.detail) is not removed


@pytest.mark.parametrize(("holds", "removed"), [(True, False), (False, True)])
def test_an_entry_of_unknown_origin_on_a_moved_base_is_kept_while_the_approval_there_holds(monkeypatch, holds, removed) -> None:
    """マージ先が動いて止めても、投入元の分からない項目は、動いた先のマージ先で今の承認が今の HEAD を承認していれば外さない
    （マージ先を変えた後に、別の実行が今の承認で入れた項目でありうる）。"""
    hub = FakeHub(pulls={9: pull(number=9, head=H2, base="main", ref="feature")}, queued={9})
    lander = land.Lander(hub, strategy("plugin"), 60.0)
    asked: list[str] = []
    monkeypatch.setattr(land.Lander, "_moved_approval_holds", lambda self, now: asked.append(now.base_ref) or holds)
    done = lander._await_queue(pull(number=9, head=H2, base="feature", ref="feature"), 60.0, _queued(ENTRY, True))
    assert done.kind == "refused" and asked == ["main"] and (hub.dequeued == [9]) is removed


def test_an_entry_on_a_moved_base_whose_approval_cannot_be_read_is_reported_as_left(monkeypatch) -> None:
    """動いた先のマージ先で今の承認を読めなければ（`GitHubError`）、外さずに止め、キューに残りうることと確かめ方を返す。"""
    hub = FakeHub(pulls={9: pull(number=9, head=H2, base="main", ref="feature")}, queued={9})
    lander = land.Lander(hub, strategy("plugin"), 60.0)

    def unreadable(self, now):
        raise GitHubError("502", status=502)

    monkeypatch.setattr(land.Lander, "_moved_approval_holds", unreadable)
    done = lander._await_queue(pull(number=9, head=H2, base="feature", ref="feature"), 60.0, _queued(ENTRY, True))
    assert done.kind == "refused" and hub.dequeued == [] and land_outcome.CHECK_QUEUE in done.detail


def test_a_dequeue_without_the_removed_entry_time_is_not_reported_as_swapped() -> None:
    """外した応答に追加時刻が無ければ、項目が入れ替わったと断定せず、外れた項目を特定できないと書く。結果の記録を書けなければ、
    記録を残したと書かない。"""
    note = land_outcome.dequeue_note(9, Dequeued(github_merge.REMOVED, None, None), ENTRY, written=False)
    assert "特定できない" in note and "入れ替わり" not in note and "コメントに残した" not in note
    assert "コメントに残した" in land_outcome.dequeue_note(9, Dequeued(github_merge.REMOVED, None, OTHER_ENTRY), ENTRY, written=True)


def test_the_current_approval_read_in_the_same_round_is_not_read_again() -> None:
    """キューの待ちのループの同じ 1 回で読んだ今の承認があれば、外すかの判定は PR・設定・コメントを取り直さない。"""
    hub = FakeHub()
    lander = land.Lander(hub, strategy("plugin"), 60.0, config_oid="c")
    lander._queue_seen["approved"] = True
    assert lander._current_approval_holds(pull(number=9, head=H2, base=lander.production, ref="main"))  # PR が無い偽物でも読まない


def test_a_dequeue_that_removed_another_entry_is_reported() -> None:
    """外す間に項目が入れ替わり、外そうとした項目と違う追加時刻の項目が外れたら、外したと報告せず、外れた項目を書く。"""
    swapped = Dequeued(github_merge.REMOVED, None, OTHER_ENTRY)
    hub = FakeHub(pulls={9: pull(number=9, head=H2, base="feature", ref="main")}, queued={9}, dequeue_result=swapped)
    lander = land.Lander(hub, strategy("plugin"), 60.0)
    done = lander._await_queue(pull(number=9, head=H2, base=lander.base, ref="main"), 60.0, _queued(ENTRY))
    assert done.kind == "refused" and OTHER_ENTRY in done.detail and "マージキューから外した。" not in done.detail


# --- 結果の分からない書き込みを送り直す前の照らし合わせ（PR 5232 の r11-5・r11-6） -------------------------------------


def _gauged(monkeypatch: pytest.MonkeyPatch, now: Strategy, oid: str) -> None:
    """送り直す前の判定が読む、今のマージ先の設定 `now`（blob の oid `oid`）と、今の HEAD を承認した判定。"""
    approved = approval_decide.Judgment(approval_decide.APPROVED, "承認済み")
    pair = SimpleNamespace(base=SimpleNamespace(oid=oid))
    monkeypatch.setattr(
        land, "approval_state", lambda hub, n, approval, human_only: land.Gauged(trail.Read(pull(head=H1), approved), now, pair)
    )


def test_a_resend_is_refused_when_the_approval_route_changed_after_the_first_send(monkeypatch: pytest.MonkeyPatch) -> None:
    # レビューで承認を受ける設定で始めた後に、承認の受け方が変わったら、古いレビューの承認で送り直さない
    review = section("web-develop")
    review["approval"]["via"] = "review"
    lander = land.Lander(FakeHub(pulls={7: pull(head=H1)}), Strategy(review), 60.0)
    _gauged(monkeypatch, Strategy(section("web-develop")), "c1")
    got = lander._resend_refusal(lander.hub, pull(head=H1), False)
    assert got is not None and got.kind == "refused" and "設定" in got.detail


def test_a_resend_check_does_not_post_a_commit_status(monkeypatch: pytest.MonkeyPatch) -> None:
    # CD の判定で送り直す前の照らし合わせは、承認が前と同じなら commit status を付け直さない（書き込みを増やさない）
    s = strategy("web-develop")
    lander = land.Lander(FakeHub(pulls={7: pull(head=H1)}), s, 60.0, config_oid="c1")
    _gauged(monkeypatch, s, "c1")
    monkeypatch.setattr(trail, "post_status", lambda *a, **k: pytest.fail("commit status を付けた"))
    assert lander._resend_refusal(lander.hub, pull(head=H1), False) is None
