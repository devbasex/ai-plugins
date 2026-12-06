"""`release-steps merge` の承認の判定（何も書かない）: PR のマージ先の設定を読み（`config_of`）、その設定の承認の受け方で
今の承認を判定する（`gauge`・`approval_state`）。`approval.via: review` では証跡でなく GitHub のレビューの承認を読む。

`land` が 1000 行の上限を超えないよう分けた。`land` はここの名前を同じ名前で出し直す。判定は呼び手が読んだ PR を使い、
PR を読み直さない（設定の照会が、読んだ PR のマージ先と HEAD のままかを照らす。`release_config.PairMoved`）。
"""

from __future__ import annotations

import json
from typing import NamedTuple, Optional

from ndf.adapters.github import GitHub, Pull
from ndf.core import branch_strategy, release_config
from ndf.core.branch_strategy import Strategy
from ndf.core.production_merge import PROJECT_FILE
from ndf.domains.release import approval_decide, route_decide, trail


def admin_bypasses(landing: route_decide.Landing, approvals: int) -> bool:
    """管理者の迂回で入れるか（迂回の設定で、本番ブランチが承認を求める）。迂回なら利用者の証跡だけを数える（#3506 の I9）。"""
    return landing.admin and approvals >= 1


class Gauged(NamedTuple):
    """CD の判定の結果（`read`）と、判定に使ったマージ先の設定（`strategy`）と設定の照会の応答（`pair`）。"""

    read: trail.Read
    strategy: Strategy
    pair: release_config.ConfigPair


def config_of(hub: GitHub, pull: Pull) -> tuple[release_config.ConfigPair, Strategy]:
    """PR のマージ先の設定（照会 1 回）と、その本文の `branch_strategy`（手元の設定を読まない）。読めなければ `StrategyError`。"""
    pair, project = read_release_settings(hub, pull)
    return pair, branch_strategy.of_project(project)


def read_release_settings(hub: GitHub, pull: Pull) -> tuple[release_config.ConfigPair, dict]:
    """PR のマージ先の設定（照会 1 回）と、その本文を 1 回だけ解析した JSON（`config_of` と、ほかのキーも読む呼び手が共有する）。"""
    pair = release_config.read_pair_of(hub, pull)
    try:
        project = json.loads(pair.base.text) if pair.base.text is not None else None
    except ValueError as exc:
        raise branch_strategy.StrategyError(f"マージ先 {pull.base_ref} の設定を JSON として読めない: {exc}") from None
    if not isinstance(project, dict):
        raise branch_strategy.StrategyError(f"マージ先 {pull.base_ref} に設定（{PROJECT_FILE}）が無い")
    return pair, project


def gauge(
    hub: GitHub,
    pull: Pull,
    config: tuple[release_config.ConfigPair, Strategy],
    approval: Optional[int] = None,
    human_only: Optional[bool] = None,
    notes_checked: bool = True,
) -> Gauged:
    """読んだ設定 `config` で CD の判定をする（何も書かない）。`human_only` を省けば、迂回の設定だけ ruleset を読んで決める
    （読めなければ利用者の証跡だけを数える厳しい側）。`approval` を受けたら、数えた SSOT がその ID のときだけ承認とする。
    `notes_checked` が偽なら本文の変更点のブロックの不一致を見ない（`approval_state`）。"""
    pair, strategy = config
    if strategy.approval_via == "review":
        return Gauged(_review_state(hub, pull, notes_checked), strategy, pair)
    if human_only is None:
        landing = route_decide.landing_of(strategy)
        rules = hub.rule_facts(strategy.production) if landing.admin else None
        human_only = landing.admin and (rules is None or admin_bypasses(landing, rules.approvals))
    got = trail.cd_judged(hub, pull, trail.now_of(hub, pull, pair, strategy), human_only, notes_checked=notes_checked)
    return Gauged(got._replace(judgment=approval_decide.pin_approval(got.judgment, approval)), strategy, pair)


def approval_state(
    hub: GitHub, number: int, approval: Optional[int] = None, human_only: Optional[bool] = None, notes_checked: bool = True
) -> Gauged:
    """`merge` と同じ承認の条件で、マージ先の設定を読んで判定する（何も書かない。承認を得たリリースの再開の判断にも使う）。
    `approval.via: review` では証跡でなく GitHub のレビューの承認（`trail.review_commit`）を読む。
    `notes_checked` が偽なら本文の変更点のブロックの不一致を見ず、承認が今の HEAD を指すかだけを返す（組み直しの知らせの要否。
    マージの判断には使わない）。"""
    pull = hub.pull(number)
    return gauge(hub, pull, config_of(hub, pull), approval, human_only, notes_checked)


def _review_state(hub: GitHub, pull: Pull, notes_checked: bool = True) -> trail.Read:
    """`approval.via: review` の判定。承認のレビューのコミットが、読んだ PR `pull`（設定を読んだのと同じ PR）の HEAD と同じなら
    承認。PR を読み直さない（設定を読んだ PR と、承認を判定する PR を同じにする）。"""
    gap = trail.notes_gap(hub, pull) if notes_checked else []
    if gap:
        return trail.Read(pull, approval_decide.notes_stale(gap, pull.head_sha))
    commit, head = trail.review_commit(hub, pull.number), pull.head_sha
    if commit == head.lower():
        judgment = approval_decide.Judgment(approval_decide.APPROVED, f"GitHub のレビューが {head[:12]} を承認した")
    elif commit is not None:
        judgment = approval_decide.Judgment(approval_decide.STALE, f"承認のレビューは {commit[:12]} へのもので、今の HEAD は {head[:12]}")
    else:
        judgment = approval_decide.Judgment(approval_decide.MISSING, f"{head[:12]} を承認した GitHub のレビューが無い")
    return trail.Read(pull, judgment)
