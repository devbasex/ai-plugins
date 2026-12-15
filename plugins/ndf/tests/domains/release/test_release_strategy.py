"""リリースとマージをブランチ戦略の設定で動かす（#3672・#3681・#3720）。

代表の 5 種の設定（`tests/fixtures/branch_strategy/`。10 系のテストも同じファイルを読む）から、版上げの PR の経路と
マージの主体と方式が 10 系（`release_lib/strategy_route.route_of`）と同じ値になることを確かめる。
"""

from __future__ import annotations

import pytest

from ndf.adapters import github_merge
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import route_decide

from ._fakes import KINDS, pull, section, strategy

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


# --- 承認済みのコミットだけを入れる（#3661。テスト設計の 17・19） -----------------------------------------------


def test_a_pull_merged_into_another_branch_is_not_reported_as_merged_onto_the_chosen_base() -> None:
    """マージ先を決めた送り（`merge_onto` の `preflight`）は、別のブランチへマージ済みの PR をマージ済みとしない（r6-2）。"""
    got = github_merge.preflight(pull(number=9, head=H1, base="feature", merged=True), 9, H1, "develop")
    assert got is not None and not got.merged and got.kind == "refused"
