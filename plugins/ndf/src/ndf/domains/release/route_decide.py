"""ブランチ戦略の設定から、版上げの PR の起点・マージ先・同期の PR の要否と、マージの主体と方式を決める（純粋な関数。#3672・#3681）。

リリース方式（`release_strategy`）の名前で振る舞いを分ける分岐は、このモジュールの `route_of` の 1 か所に置く。
10 系の `release_lib/strategy_route.py` の `route_of` と同じ表で、5 種の設定から同じ値を返す。

| リリース方式 | 承認の対象 | 版上げの PR | 起点 → マージ先 | 同期の PR |
| --- | --- | --- | --- | --- |
| `merge_base_branch` | `release_pr` | 有り（版数の保存先が `none` なら base → production の PR そのもの。`bump` が偽） | base → production | 有り |
| `release_branch` | `release_pr` | 有り（選んだスプリントを集めたリリースブランチ） | production → production | 有り |
| `trunk` | `release_pr` | 有り（版数と変更点だけ） | production → production | 無し |
| `trunk` | `production_pr` | 無し（スプリントの PR が本番の PR を兼ねる） | — | 無し |

マージする主体（`merger_of`。#4795）は、`release-steps present`・`answer` が使う。表の上の行ほど優先する。

| 条件 | 主体（`Merger`） |
| --- | --- |
| `approval.via` が `review` | `review`（GitHub のレビューと今の経路のマージ） |
| `merge.actor` が `human` | `human` |
| `release.cd` があり、PR を CD の workflow が扱う（`cd_handles`） | `release.cd.merge_on` が `approval_comment` なら `workflow`、ほかは `workflow_dispatch` |
| 上のどれにも当たらない | `ndf_ci_merge`（会話のセッションが打つ `ndf ci merge`） |
"""

from __future__ import annotations

from enum import StrEnum
from typing import NamedTuple, Optional

from ndf.core import branch_strategy
from ndf.core.branch_strategy import Strategy
from ndf.core.merge_method import QUEUE
from ndf.domains.release import names_decide


# 版上げの経路と、設定がまとめたリリースの対象かの理由は `core.branch_strategy` が持つ（`progress` も読む）
Route = branch_strategy.Route
route_of = branch_strategy.route_of
bundle_unsupported = branch_strategy.bundle_unsupported

# まとめの PR（#5119）を merge queue へ入れない理由。先に並ぶ PR と合わせた版数を確かめていたキューの検査（組織のルールセットに
# 置く `ndf ci queue-check`）は、利用者がいないので取り除いた（#5664）。組織のルールセットを持てないリポジトリでは、それまでも常に入れないと判定していた
BUNDLE_QUEUE_REFUSAL = "まとめの PR は merge queue へ入れない（先に並ぶ PR と合わせた版数を確かめるキューの検査が無い。#5664）"


class Landing(NamedTuple):
    """本番の PR のマージの主体（`ndf`・`human`）と方式（`direct`・`strict`・`merge-queue`）と履歴の作り方・管理者の迂回。"""

    actor: str
    method: str
    commit: str
    admin: bool


def landing_of(strategy: Strategy) -> Landing:
    """本番の PR のマージの主体と方式。迂回は `method: direct` で `admin: true` のときだけ（#3672 の I6）。"""
    return Landing(
        strategy.merge_actor,
        strategy.merge_method,
        strategy.merge_commit,
        strategy.merge_admin is True and strategy.merge_method == "direct",
    )


def bundle_pull_unsupported(strategy: Strategy) -> Optional[str]:
    """設定がまとめの PR（上げるユニットが無いまとめ。#5119）を作って入れる対象でなければ理由の文、対象なら None。

    `bundle_unsupported` の対象のうち、`merge.method` が `merge-queue` の設定だけである。まとめの PR が版数を変えないことは、
    本番へそのまま進むコミットとその第 1 親で確かめないと、確かめの後に本番ブランチが進んだときに外れる。`strict`・`direct` の
    マージの API は本番ブランチの先頭を固定できず、早送りは PR の HEAD を固定できない（PR 5197 の r1-4・r1-6・r1-7・r1-21）。
    `merge-queue` でも、入れる前に `BUNDLE_QUEUE_REFUSAL` で止める（`land.Lander._gate`・`assembled_pulls.require_queue_takes_bundle`）。"""
    why = bundle_unsupported(strategy)
    if why is not None:
        return why
    if strategy.merge_method != QUEUE:
        return (
            f"merge.method が {strategy.merge_method} で、{QUEUE} でない（まとめの PR が版数を変えないことを、本番へ入るコミットで"
            "確かめられない）。スプリントの PR を先にマージしてからまとめる"
        )
    return None


def queue_commit_mismatch(strategy: Strategy, queue_method: Optional[str]) -> Optional[str]:
    """`merge-queue` の設定で、キューのマージ方式 `queue_method`（規則の `merge_method`。`MERGE` など）が `merge.commit` と違えば、
    キューの方式（小文字）。同じ・読めない・`merge-queue` でなければ None。

    キューは自分のマージ方式でマージするので、設定の履歴の作り方と違えば投入の前に止める（投入の `land.ruleset_mismatch`。PR 5197 の r6-7）。"""
    if strategy.merge_method != QUEUE or not queue_method:
        return None
    got = queue_method.lower()
    return got if got != strategy.merge_commit else None


def is_bundle_pull(strategy: Strategy, head_ref: str) -> bool:
    """PR をまとめの PR として扱うか。ブランチ名がまとめの書式で、設定がまとめの PR の対象（`bundle_pull_unsupported`）のときだけ真。
    ブランチ名だけでは決めない（対象外の設定でリリース記録を省く例外を効かせない）。"""
    return names_decide.is_bundle_branch(head_ref) and bundle_pull_unsupported(strategy) is None


# `release.cd.merge_on` の値のうち、承認の後に CD の workflow を `dispatch-merge` で起動するもの
MERGE_ON_DISPATCH = "dispatch"


class Merger(StrEnum):
    """マージする主体（モジュールの説明の表の値。`present` の `outputs.merger` と提示のコメントが使う）。"""

    REVIEW = "review"
    HUMAN = "human"
    WORKFLOW = "workflow"
    WORKFLOW_DISPATCH = "workflow_dispatch"
    NDF_CI_MERGE = "ndf_ci_merge"


def unhandled_reason(strategy: Strategy, production: str, base_ref: str, head_ref: str) -> Optional[str]:
    """CD の workflow が PR（マージ先 `base_ref`・head `head_ref`）を扱わない理由（`release-steps approval-check` と同じ規則）。
    扱うなら None。`production` は本番ブランチ（`approval-check` は workflow が渡す値、`cd_handles` は設定の値）。

    `trunk` ではスプリントの PR も本番宛てになる。承認を取るのは版上げの PR（head がリリースブランチの書式）と、まとめの PR
    （`is_bundle_pull`。#5119）だけである（#3672）。まとめの PR も承認の対象なので、`approval-check` と主体の決定（`merger_of`）が
    同じ規則で扱い、承認のコメントで CD が起動する設定ではまとめの PR も CD が入れる。"""
    if base_ref != production:
        return f"本番ブランチ {production} 宛てでない（{base_ref}）"
    formats = names_decide.formats_of(strategy.section["release"])
    if strategy.release_strategy == "trunk" and not formats.is_release_branch(head_ref) and not is_bundle_pull(strategy, head_ref):
        return f"版上げの PR でもまとめの PR でもない（head {head_ref}。リリースブランチの書式 {formats.branch} に合わない）"
    return None


def cd_handles(strategy: Strategy, base_ref: str, head_ref: str) -> bool:
    """PR を CD の workflow が扱うか（`release.cd` があり、`unhandled_reason` が無い）。"""
    if strategy.section["release"].get("cd") is None:
        return False
    return unhandled_reason(strategy, strategy.production, base_ref, head_ref) is None


def merger_of(strategy: Strategy, base_ref: str, head_ref: str) -> Merger:
    """マージする主体（モジュールの説明の表を上から当てる）。"""
    if strategy.approval_via == "review":
        return Merger.REVIEW
    if strategy.merge_actor == "human":
        return Merger.HUMAN
    if cd_handles(strategy, base_ref, head_ref):
        cd = strategy.section["release"]["cd"]
        return Merger.WORKFLOW if cd.get("merge_on") == "approval_comment" else Merger.WORKFLOW_DISPATCH
    return Merger.NDF_CI_MERGE


def dispatch_workflow_of(strategy: Strategy) -> Optional[str]:
    """`release.cd` が `merge_on: dispatch` で `workflow` を文字列で持つときの workflow。ほかは None。"""
    cd = strategy.section["release"].get("cd")
    if isinstance(cd, dict) and cd.get("merge_on") == MERGE_ON_DISPATCH and isinstance(cd.get("workflow"), str):
        return str(cd["workflow"])
    return None
