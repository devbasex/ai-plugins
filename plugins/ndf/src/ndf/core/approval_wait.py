"""承認の待ちの判定: 段階（`phase`）とブランチ戦略の値から、PR がマージの前に待つものを決める（#7649）。

止める側と案内する側は `ndf.core.approval_route` から、hook はここから直に呼ぶ。hook も読むので、標準ライブラリだけを使う。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Optional

from ndf.core.strategy_section import PRODUCTION_PR, SECTION, Strategy

# 待つもの: NDF の承認ゲート・GitHub の PR の承認・人のマージ（承認を兼ねる）。待たなければ None
GATE, REVIEW, MERGE = "gate", "review", "merge"
# 承認の明示の設定が無ければ人の承認を置かないフェーズ（初期開発）
INITIAL = "initial"
# 段階の、設定のファイル（`project.json`）の中のキー
PHASE = "phase"
# 設定を替えるときに使う Skill: 使い始め・承認の受け方・マージする主体・リリースの形
SETUP_SKILL, APPROVAL_SKILL, MERGE_SKILL, RELEASE_SKILL = "ndf-setup", "approval-settings", "merge-settings", "release-settings"


def guarded(phase: Optional[str]) -> bool:
    """フェーズ `phase` が初期開発でなければ真。無い（None）リポジトリは、運用中の書き忘れを初期開発と取り違えないよう、運用中と同じに扱う（#6012）。"""
    return phase != INITIAL


def must_approve(phase: Optional[str], strategy: Optional[Strategy]) -> bool:
    """本番ブランチへのマージの前に人の承認が必要か。明示の設定を先に見て、無いときだけフェーズで決める（#6065）。"""
    explicit = None if strategy is None else strategy.production_approval()
    return guarded(phase) if explicit is None else explicit


def human_merges(strategy: Optional[Strategy], into: Optional[str] = None) -> bool:
    """PR を人がマージする設定か。設定が無ければ偽。`into` は検証ブランチへの PR のマージ先で、その検証ブランチの `merge_actor` を先に見る（#7046）。"""
    if strategy is None:
        return False
    return (strategy.merge_actor if into is None else strategy.merge_actor_into(into)) == "human"


def approves_at_bump(strategy: Optional[Strategy]) -> bool:
    """本番へ入れる承認を版上げの PR で取る設定（`approval.target` が `release_pr`）か。設定が無ければ偽（Issue の PR で取る）。"""
    return strategy is not None and strategy.approval_target != PRODUCTION_PR


def received_at(strategy: Optional[Strategy]) -> str:
    """承認を受ける所（`approval.via`）。設定が無ければ NDF の承認ゲート。"""
    return GATE if strategy is None else strategy.approval_via


def base_wait(strategy: Optional[Strategy], needed: bool, base: Optional[str] = None) -> Optional[str]:
    """宛て先 `base`（省けば設定のベースブランチ）への Issue の PR が、マージの前に待つもの。`needed` は本番へのマージに承認が必要か。"""
    if human_merges(strategy):
        return MERGE
    into_production = strategy is None or (base or strategy.base) == strategy.production
    if not needed or not into_production or approves_at_bump(strategy):
        return None
    return received_at(strategy)


def bump_wait(strategy: Strategy, needed: Callable[[], bool]) -> Optional[str]:
    """版上げの PR が、マージの前に待つもの。`needed` は承認が必要か（人がマージする設定では、マージが承認を兼ねるので読まない）。"""
    if human_merges(strategy):
        return MERGE
    return received_at(strategy) if needed() else None


def skill_for(waits_for: Optional[str]) -> str:
    """待ち `waits_for` を設定で変えるときに使う Skill。人のマージだけは、マージする主体の設定を見直す。"""
    return MERGE_SKILL if waits_for == MERGE else APPROVAL_SKILL


def wait_of(project: Mapping[str, Any]) -> Optional[str]:
    """`.ndf/project.json` の中身 `project` で、Issue の PR か版上げの PR が待つもの。どちらも待たなければ None。

    スキーマの検査を通さないので、形の壊れた設定では値を引けずに `LookupError` か `TypeError` を投げる。"""
    strategy = Strategy(project[SECTION]) if SECTION in project else None
    needed = must_approve(project.get("phase"), strategy)
    if strategy is None:
        return base_wait(None, needed)
    return base_wait(strategy, needed) or bump_wait(strategy, lambda: needed)
