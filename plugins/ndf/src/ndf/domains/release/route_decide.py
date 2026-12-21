"""ブランチ戦略の設定から、版上げの PR の起点・マージ先・同期の PR の要否を決める（純粋な関数。#3672・#3681）。

リリース方式（`release_strategy`）の名前で振る舞いを分ける分岐は、このモジュールの `route_of` の 1 か所に置き、下の表の値を返す。

| リリース方式 | 承認の対象 | 版上げの PR | 起点 → マージ先 | 同期の PR |
| --- | --- | --- | --- | --- |
| `merge_base_branch` | `release_pr` | 有り（版数の保存先が `none` なら base → production の PR そのもの。`bump` が偽） | base → production | 有り |
| `release_branch` | `release_pr` | 有り（選んだスプリントを集めたリリースブランチ） | production → production | 有り |
| `trunk` | `release_pr` | 有り（版数と変更点だけ） | production → production | 無し |
| `trunk` | `production_pr` | 無し（スプリントの PR が本番の PR を兼ねる） | — | 無し |
"""

from __future__ import annotations

from typing import Optional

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


def is_bundle_pull(strategy: Strategy, head_ref: str) -> bool:
    """PR をまとめの PR として扱うか。ブランチ名がまとめの書式で、設定がまとめの PR の対象（`bundle_pull_unsupported`）のときだけ真。
    ブランチ名だけでは決めない（対象外の設定でリリース記録を省く例外を効かせない）。"""
    return names_decide.is_bundle_branch(head_ref) and bundle_pull_unsupported(strategy) is None


def unhandled_reason(strategy: Strategy, production: str, base_ref: str, head_ref: str) -> Optional[str]:
    """CD の workflow が PR（マージ先 `base_ref`・head `head_ref`）を扱わない理由（`release-steps approval-check` と同じ規則）。
    扱うなら None。`production` は本番ブランチ（workflow が渡す値）。

    `trunk` ではスプリントの PR も本番宛てになる。承認を取るのは版上げの PR（head がリリースブランチの書式）と、まとめの PR
    （`is_bundle_pull`。#5119）だけである（#3672）。まとめの PR も承認の対象で、承認のコメントで CD が起動する設定では
    まとめの PR も CD が入れる。"""
    if base_ref != production:
        return f"本番ブランチ {production} 宛てでない（{base_ref}）"
    formats = names_decide.formats_of(strategy.section["release"])
    if strategy.release_strategy == "trunk" and not formats.is_release_branch(head_ref) and not is_bundle_pull(strategy, head_ref):
        return f"版上げの PR でもまとめの PR でもない（head {head_ref}。リリースブランチの書式 {formats.branch} に合わない）"
    return None
