"""承認か設定が失効した投入済みの PR を、キューから外した結果と止め方（NDF だけで照らす経路。#5099）。`ci_queue` から分けた。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import NamedTuple, Optional

from ndf.adapters import github_merge
from ndf.adapters.github import Authored, GitHub, GitHubError, Pull, Viewer
from ndf.core import merge_approval, release_config

MERGER = "ndf_ci_merge"
# 提示に結び付いたマージが止まったときに添える再開の手順（共有する規則は `merge_approval` が持つ）
REMAKE = merge_approval.REMAKE
# 投入元を確かめられず外さなかった（`origin_unknown`）ときに添える警告と確かめ方（失効の経路と、承認を読めない待ちの期限で同じ文）
ORIGIN_NOTE = (
    "キューの項目に NDF の結び付けの記録が無く、NDF が入れた項目か確かめられないので外していない。PR はキューに残っていて、"
    "このままでは承認の取り直しを待たずにマージされ得る。キューの画面で PR を確かめ、外すなら GitHub で外してから同じコマンドを打ち直す"
)


def valid_now(
    hub: GitHub, seen: Sequence[Authored], viewer: Viewer, pull: Pull, oid: Optional[str], entry: merge_approval.QueueEntry
) -> bool:
    """項目に結び付いた承認 `entry` が今の有効な承認か（今の HEAD への最新の提示への有効な最新の回答で、4 行が今と同じ）。"""
    now = merge_approval.BoundNow(entry.presentation, entry.approval, pull.head_sha, pull.base_ref, oid, MERGER)
    return merge_approval.bound_void(seen, viewer, hub.trusts, now) is None


def _entry_by_any(
    seen: Sequence[Authored], entry_at: Optional[str], trusts: Callable[[Authored], bool]
) -> Optional[merge_approval.QueueEntry]:
    """信用する書き手（`trusts`。write 以上の権限）の結び付けのうち、追加時刻 `entry_at` を持つ最も新しいもの。

    追加時刻は PR の公開情報なので、権限の無い人が同じ時刻の偽の記録を書けば本物より優先されてしまう。書き手をここで絞る。"""
    writers = {c.author_id for c in seen if merge_approval.ENTRY_MARK in c.body and c.author_id > 0 and trusts(c)}
    found = [e for w in writers if (e := merge_approval.entry_binding(merge_approval.queue_records_of(seen, w), entry_at))]
    return max(found, key=lambda e: e.comment_id) if found else None


def entry_approved(hub: GitHub, seen: Sequence[Authored], pull: Pull, oid: Optional[str], entry_at: Optional[str]) -> bool:
    """追加時刻 `entry_at` のキューの項目に結び付いた承認が、今の HEAD・マージ先・設定のバージョン `oid` で有効か（#5133）。

    結び付けを書いた信用するアカウント（`_entry_by_any`）を特定し、そのアカウントの提示と回答で照らす（`ndf ci merge` を打ち直した
    アカウントの証跡だけには絞らない）。結び付けが記録した設定のバージョンも `oid` と比べる。結び付けが無ければ偽。"""
    entry = _entry_by_any(seen, entry_at, hub.trusts)
    return entry is not None and entry.config == oid and valid_now(hub, seen, Viewer("", entry.author_id), pull, oid, entry)


class Held(NamedTuple):
    """外すかを決める今の値: キューの項目の追加時刻と、マージ先の設定の blob の oid（判定に使った照会か待ちの読み取りの値）。

    `unbound_ok` は、結び付けの記録が無い項目でも外してよいと呼び手が決めたか。真にするのは次の 2 つだけである。
    コメントを読めない待ちの期限で、監視してきた項目をこの実行の投入の応答か自分の承認の結び付けで確かめ済みのとき。承認に結び付かない
    旧来の経路（`--approval` の無い `ndf ci merge`。結び付けを書かずにキューへ入れる）で、承認の無い PR を本番へマージさせないとき。
    どちらも追加時刻 `entry_at` が無ければ外さない（項目を特定せずに外す要求を送らない）。"""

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
    - 今の項目の追加時刻が分からない: 項目を特定できないので外さずに `failed`（旧来の経路も同じ。`dequeue_matched`）
    - 今の項目（追加時刻 `now.entry_at`）が、承認 `mine` と別の今の有効な承認に結び付いている: 外さずに `superseded`
    - 今の項目に結び付けの記録が無い: 入れた承認を特定できないので外さずに `origin_unknown`（`now.unbound_ok` なら外す）
    - ほか: 確かめた項目にだけ外す（`dequeue_matched`）。応答の追加時刻が `now.entry_at` と違えば `entry_changed`
    コメントの一覧は渡されなければ 1 回読み、読めなければ外す操作を送らず `failed`（PR はキューに残っている）。"""
    if now.entry_at is None:
        return github_merge.DEQUEUE_FAILED
    viewer = hub.viewer()
    try:
        found = seen if seen is not None else hub.comments(pull.number)
    except GitHubError:
        return github_merge.DEQUEUE_FAILED
    entry = merge_approval.entry_binding(merge_approval.queue_records_of(found, viewer.account_id), now.entry_at)
    if entry is not None and entry.approval != mine and valid_now(hub, found, viewer, pull, now.oid, entry):
        return github_merge.SUPERSEDED
    if entry is None and not now.unbound_ok:
        return github_merge.ORIGIN_UNKNOWN
    return dequeue_matched(hub, pull.number, mine, why, now.entry_at)


def dequeue_matched(hub: GitHub, number: int, basis: int, why: str, entry_at: Optional[str]) -> str:
    """NDF がキューの項目を外す要求を送る唯一の関数（失効の後始末・自己外し・待ちの期限・結び付けの失敗が通る）。`outputs.dequeue` の値。

    外す要求は、今の項目の追加時刻 `entry_at` が分かるときだけ送る（外す照会がその時刻と今の項目を突き合わせる）。分からなければ送らずに
    `failed`（PR はキューに残り得る。外す項目を特定できないので、呼び手は打ち直しでなくキューの画面での確かめを案内する。`Expiry.retry`）。項目を入れた承認との突き合わせは、呼び手が送る前に済ませる
    （結び付けの記録か、この実行の投入の応答）。応答の追加時刻が `entry_at` と違えば `entry_changed`。"""
    if entry_at is None:
        return github_merge.DEQUEUE_FAILED
    return confirmed_removal(merge_approval.dequeue_recorded(hub, number, basis, why, entry_at).dequeued, entry_at)


def confirmed_removal(got: github_merge.Dequeued, entry_at: Optional[str]) -> str:
    """外した応答 `got` の結果。外せたと返っても、応答の追加時刻が外そうとした項目 `entry_at` と違う（返さない）なら `entry_changed`。"""
    if entry_at is not None and got.result == github_merge.REMOVED and got.entry_at != entry_at:
        return github_merge.ENTRY_CHANGED
    return got.result


class Expiry(NamedTuple):
    """失効した項目を外した結果。`dequeue` は `github_merge` の定数の値、`stale` は承認の取り直し（`approval_stale`）へ進んでよいか、
    `entry_at` は外そうとした項目の追加時刻（打ち直しの `--queued-at` に引き継ぐ。分からなければ None）。"""

    dequeue: str
    stale: bool
    entry_at: Optional[str] = None
    # 読み直した状態でマージ済みと分かったときの、マージの時刻とマージのコミット（マージ後の突き合わせが読み直さずに使う。#5099）
    merged_at: Optional[str] = None
    merge_sha: str = ""

    @property
    def retry(self) -> bool:
        """失効の事実を持つ同じコマンドの打ち直し（外す操作のやり直し）を案内してよいか。外せていない結果だけ。外す前にマージされた結果は、
        マージ結果の確認が先。項目が入れ替わった結果は、打ち直しても入れ替わった項目を外さないので案内しない。外そうとした項目の追加時刻が
        分からない結果も案内しない（`--queued-at` の無い同じコマンドは、項目がキューを出て設定が承認時の値に戻っていれば新しく投入する。#5099）。"""
        return self.unsettled and self.entry_at is not None

    @property
    def unsettled(self) -> bool:
        """外せていない結果か（PR がキューに残り得る。マージ済み・入れ替わりを除く）。"""
        return not self.stale and self.dequeue not in (github_merge.DEQUEUE_MERGED, github_merge.ENTRY_CHANGED)


# 外せた・キューに無い・今の有効な別の承認の項目（外さない）は、承認の取り直しへ進んでよい。ほかは項目が残るか、状態が分からない
_STALE_RESULTS = (github_merge.REMOVED, github_merge.NOT_QUEUED, github_merge.SUPERSEDED)


def expiry_of(got: str, entry_at: Optional[str] = None) -> Expiry:
    """外した結果 `got`（`outputs.dequeue` の値）を、止め方を決める値にする。`entry_at` は外そうとした項目の追加時刻。"""
    return Expiry(got, got in _STALE_RESULTS, entry_at)


# 外せなかった失効の打ち直しが、外そうとした項目の追加時刻を引き継ぐ `ndf ci merge` の引数
QUEUED_AT = "--queued-at"


def retry_argv(argv: Sequence[str], entry_at: Optional[str]) -> list[str]:
    """外せなかった失効の打ち直しの引数: 同じコマンドの `--queued-at` を、外そうとした項目の追加時刻 `entry_at` に置き換える
    （分からなければ付けない）。打ち直しは、今の項目がその時刻と違えば外さずに状態だけを返す（別の項目を外さない）。"""
    out: list[str] = []
    skip = False
    for arg in argv:
        if skip:
            skip = False
        elif arg == QUEUED_AT:
            skip = True
        elif not arg.startswith(f"{QUEUED_AT}="):
            out.append(arg)
    return out + ([QUEUED_AT, entry_at] if entry_at is not None else [])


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
            + "。キューの項目が外そうとしたものから別の追加に入れ替わっている（別の項目を外した可能性がある）。入れ替わった項目は外さない。キューの画面で PR の状態を確かめる",
        )
    if found.dequeue == github_merge.ORIGIN_UNKNOWN:
        return (
            "transient",
            detail + "。" + ORIGIN_NOTE,
        )
    if found.dequeue == github_merge.DEQUEUE_MERGED:
        return "transient", detail + "。外す前に PR がマージされた。マージの結果を確かめる"
    if found.entry_at is None:  # 外す項目を特定できない。打ち直しは新しく投入し得るので案内しない（`Expiry.retry`）
        return "transient", detail + UNIDENTIFIED
    return (
        "transient",
        detail
        + "。PR はキューに残っている（失効した承認のまま）。同じコマンドを打ち直すと外す操作をやり直す（承認の取り直しは外せてから）",
    )


UNIDENTIFIED = (
    "。キューの項目の追加時刻を読めず、外す項目を特定できなかった。PR がキューに残っていれば、失効した承認のままマージされ得る。"
    "キューの画面で PR を確かめ、外すなら GitHub で外す（同じコマンドの打ち直しはキューへ入れ直し得る）"
)
