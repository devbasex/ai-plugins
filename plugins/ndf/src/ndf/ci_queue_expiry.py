"""承認か設定が失効した投入済みの PR を、キューから外した結果と止め方（NDF だけで照らす経路。#5099）。`ci_queue` から分けた。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple, Optional

from ndf.adapters import github_merge
from ndf.adapters.github import Authored, GitHub, GitHubError, Pull, Viewer
from ndf.core import merge_approval, release_config

MERGER = "ndf_ci_merge"
# 提示に結び付いたマージが止まったときに添える再開の手順（`ndf ci merge` と同じ文）
REMAKE = "資料と質問を作り直して提示し直す"
# 投入元を確かめられず外さなかった（`origin_unknown`）ときに添える警告と確かめ方（失効の経路と、承認を読めない待ちの期限で同じ文）
ORIGIN_NOTE = (
    "キューの項目に NDF の結び付けの記録が無く、NDF が入れた項目か確かめられないので外していない。PR はキューに残っていて、"
    "このままでは承認の取り直しを待たずにマージされ得る。キューの画面で PR を確かめ、外すなら GitHub で外してから同じコマンドを打ち直す"
)


def _valid_now(
    hub: GitHub, seen: Sequence[Authored], viewer: Viewer, pull: Pull, oid: Optional[str], entry: merge_approval.QueueEntry
) -> bool:
    """項目に結び付いた承認 `entry` が今の有効な承認か（今の HEAD への最新の提示への有効な最新の回答で、4 行が今と同じ）。"""
    now = merge_approval.BoundNow(entry.presentation, entry.approval, pull.head_sha, pull.base_ref, oid, MERGER)
    return merge_approval.bound_void(seen, viewer, hub.trusts, now) is None


class Held(NamedTuple):
    """外すかを決める今の値: キューの項目の追加時刻と、マージ先の設定の blob の oid（判定に使った照会か待ちの読み取りの値）。

    `unbound_ok` は、結び付けの記録が無い項目でも外してよいと呼び手が決めたか。真にするのは次の 2 つだけである。
    コメントを読めない待ちの期限で、監視してきた項目を NDF の投入と確かめ済みのとき。承認に結び付かない旧来の経路
    （`--approval` の無い `ndf ci merge`。結び付けを書かずにキューへ入れる）で、承認の無い PR を本番へマージさせないとき。"""

    entry_at: Optional[str] = None
    oid: Optional[str] = None
    unbound_ok: bool = False


def settled_result(state: release_config.PullState) -> Optional[str]:
    """読み直した PR の状態だけで外す結果が決まるなら、その値（失効の経路が共有する）。マージ済みなら `merged`、キューに無ければ
    `not_queued`。キューにあれば None（項目を確かめて外すかを決める）。マージ済みを先に見る（マージされた PR もキューには無い）。"""
    if state.merged:
        return github_merge.DEQUEUE_MERGED
    if not state.in_queue:
        return github_merge.NOT_QUEUED
    return None


def release_hold(hub: GitHub, pull: Pull, mine: int, now: Held, why: str, seen: Optional[Sequence[Authored]] = None) -> str:
    """古いコマンドで止まるときにキューから外す（設計の「古いコマンドで止まるときにキューから外す条件」）。`outputs.dequeue` の値。

    外すのは、NDF が入れたと確かめられる項目だけである（自動で片付けるのは NDF が作ったものだけ）。結果は次のとおり。
    - 今の項目（追加時刻 `now.entry_at`）が、承認 `mine` と別の今の有効な承認に結び付いている: 外さずに `superseded`
    - 今の項目に結び付けの記録が無い: 投入元を確かめられないので外さずに `origin_unknown`（`now.unbound_ok` なら外す）
    - 今の項目の追加時刻が分からない: 結び付けを突き合わせできないので外さずに `failed`（`now.unbound_ok` なら確かめずに外す）
    - ほか: 確かめた項目にだけ外す（`dequeue_recorded`）。応答の追加時刻が `now.entry_at` と違えば `entry_changed`
    コメントの一覧は渡されなければ 1 回読み、読めなければ外す操作を送らず `failed`（PR はキューに残っている）。"""
    if now.entry_at is None and not now.unbound_ok:
        return github_merge.DEQUEUE_FAILED
    viewer = hub.viewer()
    try:
        found = seen if seen is not None else hub.comments(pull.number)
    except GitHubError:
        return github_merge.DEQUEUE_FAILED
    entry = merge_approval.entry_binding(merge_approval.queue_records_of(found, viewer.account_id), now.entry_at)
    if entry is not None and entry.approval != mine and _valid_now(hub, found, viewer, pull, now.oid, entry):
        return github_merge.SUPERSEDED
    if entry is None and now.entry_at is not None and not now.unbound_ok:
        return github_merge.ORIGIN_UNKNOWN
    return confirmed_removal(merge_approval.dequeue_recorded(hub, pull.number, mine, why, now.entry_at).dequeued, now.entry_at)


def confirmed_removal(got: github_merge.Dequeued, entry_at: Optional[str]) -> str:
    """外した応答 `got` の結果。外せたと返っても、応答の追加時刻が外そうとした項目 `entry_at` と違う（返さない）なら `entry_changed`。"""
    if entry_at is not None and got.result == github_merge.REMOVED and got.entry_at != entry_at:
        return github_merge.ENTRY_CHANGED
    return got.result


class Expiry(NamedTuple):
    """失効した項目を外した結果。`dequeue` は `github_merge` の定数の値、`stale` は承認の取り直し（`approval_stale`）へ進んでよいか。"""

    dequeue: str
    stale: bool

    @property
    def retry(self) -> bool:
        """失効の事実を持つ同じコマンドの打ち直し（外す操作のやり直し）を案内してよいか。外せていない結果だけ。外す前にマージされた結果は、マージ結果の確認が先。"""
        return not self.stale and self.dequeue != github_merge.DEQUEUE_MERGED


# 外せた・キューに無い・今の有効な別の承認の項目（外さない）は、承認の取り直しへ進んでよい。ほかは項目が残るか、状態が分からない
_STALE_RESULTS = (github_merge.REMOVED, github_merge.NOT_QUEUED, github_merge.SUPERSEDED)


def expiry_of(got: str) -> Expiry:
    """外した結果 `got`（`outputs.dequeue` の値）を、止め方を決める値にする。"""
    return Expiry(got, got in _STALE_RESULTS)


def expiry_stop(detail: str, found: Expiry) -> tuple[str, str]:
    """承認か設定が失効した投入済みの PR の止め方（停止の種類と文）。外せたときだけ `approval_stale`。ほかは `transient` で、PR がキューに
    残る・別の項目に入れ替わった・マージされたことを書く（失効の事実は `detail` に含める）。"""
    if found.stale:
        return merge_approval.STALE_KIND, detail
    detail = detail.replace(f"。{REMAKE}", "").replace(f"（{REMAKE}）", "")  # 外せていないので、承認の取り直しは案内しない
    if found.dequeue == github_merge.ENTRY_CHANGED:
        return (
            "transient",
            detail
            + "。キューの項目が監視していたものから別の追加に入れ替わっている（別の項目を外した可能性がある）。キューの画面で PR の状態を確かめ、同じコマンドを打ち直す",
        )
    if found.dequeue == github_merge.ORIGIN_UNKNOWN:
        return (
            "transient",
            detail + "。" + ORIGIN_NOTE,
        )
    if found.dequeue == github_merge.DEQUEUE_MERGED:
        return "transient", detail + "。外す前に PR がマージされた。マージの結果を確かめる"
    again = "。PR はキューに残っている（失効した承認のまま）。同じコマンドを打ち直すと外す操作をやり直す（承認の取り直しは外せてから）"
    return "transient", detail + again
