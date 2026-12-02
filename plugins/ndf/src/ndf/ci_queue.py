"""提示に結び付いたマージ（`ndf ci merge --approval`）の merge queue への追加・待ち・再投入と、キューの検査（`ndf ci queue-check`）（#4795）。

`ndf ci merge` は、`merge.method` が `merge-queue` の本番宛ての PR を、キューへ追加した後も終わらずに、PR がキューを出るまで
待って照らし続ける。待つ間にマージ先の設定のバージョンが承認したものと変われば、PR をキューから外して `approval_stale` で止まる。

| 場面 | 振る舞い |
| --- | --- |
| 追加の前 | 追加の記録（`ndf:merge-queue-enqueue`。承認と順番）を書き、読み直して自分の記録が有効なときだけ追加の要求を送る |
| 追加の後 | 受理された追加の追加時刻で結び付け（`ndf:merge-queue-entry`）を書き、コメントを読み直して却下を見つけたら外す |
| 待ち | 設定の oid と PR の状態を間隔を伸ばしながら読む。期限は追加時刻から数える通算の秒（打ち直しで延びない） |
| 期限 | 自分が結び付けた項目だけを外し、外せて再投入の回数が残れば `--requeue` を `next` に返す |
| キューを出た | ほかのコマンドが自分の項目を外した記録があれば 1 回だけ入れ直し、無ければマージの失敗として止まる |
| 打ち直し | 同じ承認で追加したことがあれば、再投入の回数の上限と、GitHub Actions の稼働状況の回復を確かめてから追加し直す |

検査の構成が欠けた merge queue（`merge_method.SELF`）では、キューの検査が承認と設定を照らせないので、NDF が入れる前に
先行 PR が設定を変えうるかを確かめて待ち（`merge_self`）、入れた後も承認を読み直す（`await_queue`。#5099）。

キューの検査（`ndf ci queue-check`）は `ci_queue_check` が担う。
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters import github_merge, github_queue, http
from ndf.adapters.ci import check_wait_interval, poll
from ndf.adapters.github import Authored, GitHub, GitHubError, MergeOutcome, Pull, Viewer
from ndf.adapters.publish import Publisher
from ndf.contracts import limits, result
from ndf.core import merge_approval, merge_method, release_config
from ndf.ci_queue_merged import (
    TOOL as TOOL,
    Known,
    config_drift as config_drift,
    merged_now as _merged_now,
    merged_result as merged_result,
    pr_items as pr_items,
    recorded_method as recorded_method,
    revoked_before as revoked_before,
)
from ndf.ci_queue_earlier import RETRY, Earlier, blocker_text as _blocker_text, earlier_entries
from ndf.ci_queue_expiry import (
    KEPT_AGAIN,
    MERGER as MERGER,
    QUEUED_AT as QUEUED_AT,
    REMAKE as REMAKE,
    Expiry as Expiry,
    Held as Held,
    dequeue_matched,
    expiry_of,
    settled_result as settled_result,
    expiry_stop,
    release_hold as release_hold,
    retry_argv as retry_argv,
)

# GitHub の時刻（ISO 8601）の壁時計の秒（`release-steps dispatch-merge` の判定と同じ読み方）
from ndf.domains.release.dispatch_decide import epoch_of

# GitHub の公開の稼働状況（github.com だけ）と、そのうちの Actions の部品の名前・平常の状態
STATUS_URL = "https://www.githubstatus.com/api/v2/components.json"
ACTIONS_COMPONENT = "Actions"
OPERATIONAL = "operational"
# 待ちの時計と眠り（追加時刻は GitHub の壁時計なので壁時計で数える。テストが差し替える）
clock: Callable[[], float] = time.time
sleep: Callable[[float], None] = time.sleep
# `before_enqueue` が追加の要求を送らないと決めたときの種類（呼び手へ返す `MergeOutcome.kind`。結果 JSON には出さない）
_OTHER, _LIMIT, _UNRECORDED, _DEADLINE = "queue_other", "queue_limit", "queue_unrecorded", "queue_deadline"
_REMAKE = REMAKE


def void_detail(number: int, approval: int, why: str) -> str:
    """承認した回答が今の有効な回答でなくなったときの文（`ndf ci merge` とキューの待ちで同じ文）。"""
    return f"#{number} の承認した回答 {approval} が、今の有効な回答ではない（{why}。{_REMAKE}）"


def config_version(oid: Optional[str]) -> str:
    """マージ先の設定のバージョンの表示（先頭 12 文字。無ければ「（無い）」）。"""
    return oid[:12] if oid else "（無い）"


# キューの待ちの既定の秒（工程の `ci_budget` の既定）を持つ表
CI_BUDGET_PARAMS = "templates/params.json"


def default_budget() -> str:
    """工程の `ci_budget` の既定の秒（`--budget` に渡す形）。"""
    return str(contracts.load_json(CI_BUDGET_PARAMS)["params"]["ci_budget"]["default"])


def wait_seconds(args: argparse.Namespace) -> float:
    """キューの待ちの通算の秒（`--budget`。無ければ工程の `ci_budget` の既定）。"""
    if args.budget is not None:
        return float(args.budget)
    return float(default_budget())


def actions_status(base_url: Any) -> Optional[str]:
    """GitHub の公開の稼働状況の `Actions` の `status`。API が github.com でない・読めないときは None（障害の情報が無いとみなす）。

    稼働状況は GitHub の API でないので、GitHub の token を送らない HTTP の 1 回の往復で読む。"""
    if not github_queue.on_github_com(base_url):
        return None
    status, body = http.request_json("GET", STATUS_URL, {"Accept": "application/json"}, limits.seconds("github.actions-status"))
    components = body.get("components") if status == 200 and isinstance(body, dict) else None
    if not isinstance(components, list):
        return None
    found = next((c for c in components if isinstance(c, dict) and c.get("name") == ACTIONS_COMPONENT), None)
    got = found.get("status") if isinstance(found, dict) else None
    return got if isinstance(got, str) else None


def requeue_limit() -> int:
    return int(limits.value(RETRY, "requeue"))


def earlier_removals() -> int:
    """同じ承認で、先行 PR を避けて自分の項目を外せる通算の回数。"""
    return int(limits.value(RETRY, "earlier_removals"))


class Waiting(NamedTuple):
    """キューの待ちに要る値。`send` は `before_enqueue` を渡してキューへの追加だけを送る `GitHub.merge`、`finish` は待ちでない
    `MergeOutcome` を結果 JSON にする `ndf ci merge` の関数、`argv` は `--requeue` を足して返す同じ `ndf ci merge` の引数。"""

    hub: GitHub
    pull: Pull
    bound: merge_approval.BoundNow
    viewer: Viewer
    budget: float
    send: Callable[[Callable[[], Optional[MergeOutcome]]], MergeOutcome]
    finish: Callable[[MergeOutcome], dict]
    argv: Sequence[str] = ()
    # 承認と設定を照らす経路（`merge_method.CHECKED`・`SELF`）と、`merge_self` が最初に決める通算の期限（時計の秒）。既定はこれまでの振る舞い
    route: str = merge_method.CHECKED
    deadline: Optional[float] = None
    # 失効した項目を外す関数（`ci_plan.expire_entry`。`ci_queue` は `ci_plan` を読まないので呼び手が渡す。引数は PR・承認・理由・今の項目
    # `Held`）。無ければ実装の誤りとして `await_queue` が止まる
    expire: Optional[Callable[..., "Expiry"]] = None
    # 監視する項目が NDF の投入と確かめた項目か（この実行の投入の応答か、自分の承認の結び付けで確かめた）。利用者が GitHub から入れた項目を
    # 見守るだけの待ちは偽で、失効・期限・承認のコメントを読めない期限でもその項目を外さず、キューを出ても入れ直さない（読み取りだけで状態を返す）
    traced: bool = True


def _stopped(w: Waiting, kind: str, detail: str, dequeue: Optional[str], next_command: Optional[dict[str, Any]] = None) -> dict:
    """待ちの PR で止まる結果。`dequeue` があれば `outputs.dequeue` に、`next_command` があれば `next` に載せる。"""
    extra: dict[str, Any] = {"outputs": {"dequeue": dequeue}} if dequeue is not None else {}
    if next_command is not None:
        extra["next"] = next_command
    return result.stopped(TOOL, kind, detail, instance=w.pull.head_sha, items=pr_items(w.pull.number), **extra)


def _pending(w: Waiting, detail: str, dequeue: Optional[str] = None, again: bool = False) -> dict:
    """キューの待ちで止まる結果（`ci_pending`）。`again` なら `--requeue` を足した同じコマンドを `next` に返す。"""
    following = result.command(*w.argv, *(() if "--requeue" in w.argv else ("--requeue",))) if again and w.argv else None
    return _stopped(w, github_merge.MERGE_QUEUE_PENDING, detail, dequeue, following)


def _pending_again(w: Waiting, detail: str, dequeue: Optional[str] = None) -> dict:
    """キューの待ちで止まる結果（`ci_pending`）。`--requeue` を付けない同じ `ndf ci merge` を `next` に返す（まだ入れていない・入れ直しを数えない待ち用）。"""
    following = result.command(*(a for a in w.argv if a != "--requeue")) if w.argv else None
    return _stopped(w, github_merge.MERGE_QUEUE_PENDING, detail, dequeue, following)


def stale(w: Waiting, detail: str, dequeue: Optional[str]) -> dict:
    return _stopped(w, merge_approval.STALE_KIND, detail, dequeue)


class _Enqueuer:
    """キューへの追加の要求の直前（`MergeExpect.before_enqueue`）に、追加の記録を書いて追加を 1 回に確定する（「追加の 1 回ごとの確定」）。

    `turn` は同じ承認の全追加の記録の数で、次の順番（`turn + 1`）を決める。上限（`1 + requeue_limit()`）に数えるのは
    `after-earlier-entry` 以外の追加だけで、自己外しの後の入れ直しは数えず順番だけが進む。`kind`・`method` は追加の記録の
    「種類:」「マージの方式:」で、経路（`SELF`）は `w.route` から書く（#5099）。"""

    def __init__(self, w: Waiting, turn: int, kind: str = "", method: str = "") -> None:
        self.w, self.turn, self.kind, self.method = w, turn, kind, method
        # 追加の要求を送ると決めて None を返したか。偽のままなら、この実行は投入を送っておらず、返った追加時刻は既にキューにあった項目のもの
        self.sent = False

    def __call__(self) -> Optional[MergeOutcome]:
        w, head = self.w, self.w.pull.head_sha
        if w.deadline is not None and clock() >= w.deadline:  # 追加の要求の直前に、通算の期限を照らす（期限後に新しく入れない）
            return MergeOutcome(False, _DEADLINE, f"#{w.pull.number} の通算の期限（ci_budget）に当たったので、キューへ入れなかった", head)
        route = w.route if w.route == merge_method.SELF else ""
        body = merge_approval.render_enqueue(w.bound.approval, self.turn + 1, self.kind, route, self.method)
        try:
            mine = Publisher(w.hub).comment(w.pull.number, body).comment_id
        except GitHubError as exc:
            return MergeOutcome(False, _UNRECORDED, f"#{w.pull.number} のキューへの追加の記録を書けない（追加しない）: {exc}", head)
        records = merge_approval.queue_records_of(w.hub.comments(w.pull.number), w.viewer.account_id)
        valid = merge_approval.valid_enqueues(records, w.bound.approval)
        if mine not in {e.comment_id for e in valid}:
            return MergeOutcome(False, _OTHER, f"#{w.pull.number} は同じ承認の別のコマンドがキューへ追加する", head)
        counted = [e.comment_id for e in merge_approval.counted_enqueue_records(records, w.bound.approval)][: 1 + requeue_limit()]
        if (
            self.kind == merge_approval.KIND_AFTER_EARLIER
            and mine not in _self_enqueues(records, w.bound.approval)[: 1 + earlier_removals()]
        ):
            _discard(w, mine)  # 自己外しの後の入れ直しも、1 つの承認で最初の 1 回と入れ直し `earlier_removals` 回までしか送らない
            return MergeOutcome(False, _LIMIT, _earlier_limit_detail(w), head)
        if self.kind == merge_approval.KIND_AFTER_EARLIER or mine in counted:
            # 記録の書き込みと読み取りの間に期限を過ぎたら、送らない。送らない記録が再投入の上限に数えられないよう、書いた記録を消す
            if w.deadline is not None and clock() >= w.deadline:
                _discard(w, mine)
                return MergeOutcome(
                    False, _DEADLINE, f"#{w.pull.number} の通算の期限（ci_budget）に当たったので、キューへ入れなかった", head
                )
            self.sent = True
            return None
        return MergeOutcome(False, _LIMIT, f"#{w.pull.number} は同じ承認でキューへの再投入の上限に当たった（追加しない）", head)


def _earlier_limit_detail(w: Waiting) -> str:
    return f"#{w.pull.number} は同じ承認で先行 PR を避けた入れ直しの上限（{earlier_removals()} 回）に当たった（追加しない）"


def _self_enqueues(records: merge_approval.QueueRecords, approval: int) -> list[int]:
    """承認 `approval` の、キューへ送った追加の記録（`first` と `after-earlier-entry`）のコメントの ID（古い順）。"""
    kinds = (merge_approval.KIND_FIRST, merge_approval.KIND_AFTER_EARLIER)
    return sorted(e.comment_id for e in merge_approval.valid_enqueues(records, approval) if e.kind in kinds)


def _discard(w: Waiting, comment_id: int) -> None:
    """送らないと決めた追加の記録を消す（送らない記録が上限に数えられないように）。"""
    try:
        w.hub.delete_comment(comment_id)
    except GitHubError:  # noqa: S110 ネットワーク: 消せなければ記録は残り、打ち直しの上限に 1 回数えられる（誤って多く入れるより安全側）
        pass


def _bind(w: Waiting, entry_at: Optional[str], turn: Optional[int] = None) -> bool:
    """追加時刻 `entry_at` の項目に、照らし合わせを済ませた承認を結び付け、書けたかを返す。`turn` はこの実行が投入を送った追加の記録の
    「順番:」（送っていなければ None）で、マージ後の突き合わせが結び付けと追加の記録をコメントの順でなくこの値で対応させる。

    キューの検査の経路は、書けなくても待ちを続ける（キューの検査が項目を通さない）。NDF だけで照らす経路は、呼び手が外して止める。"""
    if entry_at is None:
        return w.route != merge_method.SELF
    body = merge_approval.render_entry(w.bound.approval, w.bound.presentation, w.bound.config, entry_at, turn)
    try:
        Publisher(w.hub).comment(w.pull.number, body)
    except GitHubError:  # noqa: NDF401 ネットワーク: 結び付けを失った項目はキューの検査が通さず、追加は再投入の回数に数える
        return False
    return True


def _until_deadline(w: Waiting, until: float) -> float:
    """待ちの終わりの時刻 `until` を、通算の期限（`w.deadline`。NDF だけで照らす経路）より後にしない。"""
    return until if w.deadline is None else min(until, w.deadline)


def requeue_check(w: Waiting, records: merge_approval.QueueRecords, kind: str = "") -> Optional[dict]:
    """同じ承認で追加したことがあるときの再投入の確かめ（回数の上限と GitHub Actions の稼働状況）。通れば None。

    上限に数えるのは `after-earlier-entry` 以外の追加だけで、`kind` がその入れ直しなら、再投入の回数が尽きていても数えずに通る。"""
    used = merge_approval.counted_enqueues(records, w.bound.approval)
    if used == 0:
        return None
    if used >= 1 + requeue_limit() and kind != merge_approval.KIND_AFTER_EARLIER:
        return _pending(w, f"#{w.pull.number} は同じ承認でキューへの再投入の上限（{requeue_limit()} 回）に当たった。キューへ入れない")

    def read() -> Optional[str]:
        return actions_status(w.hub.api.config.base_url)

    status, done = poll(read, lambda s: s in (None, OPERATIONAL), _until_deadline(w, clock() + w.budget), clock, sleep)
    if not done:
        return _pending(w, f"GitHub Actions の稼働状況が {status} のまま回復しない（{STATUS_URL}）。キューへ入れない")
    return None


def merge_bound(w: Waiting, pair: release_config.ConfigPair) -> dict:
    """提示に結び付いたマージを merge queue で入れ、キューを出るまで待つ。経路が `SELF` なら `merge_self`（#5099）。"""
    if w.expire is None:
        return _no_expire(w)
    if w.route == merge_method.SELF:
        return merge_self(w, pair)
    seen = w.hub.comments(w.pull.number)
    records = merge_approval.queue_records_of(seen, w.viewer.account_id)
    if pair.pull.in_queue:
        entry_at = pair.pull.enqueued_at
        bound = merge_approval.entry_binding(records, entry_at)
        if bound is None or bound.approval != w.bound.approval:
            _bind(w, entry_at)
        return await_queue(w, entry_at, False)
    return _enqueue(w, records, None)


class AfterEnqueue(NamedTuple):
    """`_put_in_queue` の結果。入れて結び付けた項目の追加時刻 `entry_at`、または止まる結果 `stop`。"""

    entry_at: Optional[str]
    stop: Optional[dict]


def _put_in_queue(w: Waiting, records: merge_approval.QueueRecords, kind: str = "", method: str = "") -> AfterEnqueue:
    """追加の記録を書いて追加の要求を送り、結び付けを書く（入れた後の確認の前まで）。`kind`・`method` は追加の記録に書く値。"""
    refused = requeue_check(w, records, kind)
    if refused is not None:
        return AfterEnqueue(None, refused)
    turn = len(merge_approval.valid_enqueues(records, w.bound.approval))
    enqueuer = _Enqueuer(w, turn, kind, method)
    outcome = w.send(enqueuer)
    unsent = _unsent(w, outcome)
    if unsent is not None:
        return AfterEnqueue(None, unsent)
    entry_at = outcome.entry_at
    if outcome.kind == _OTHER:
        entry_at = _appeared(w)
        if entry_at is None:
            return AfterEnqueue(None, _pending(w, f"{outcome.detail}が、待つ間にキューへ現れなかった"))
    elif outcome.kind != github_merge.MERGE_QUEUE_PENDING:
        return AfterEnqueue(None, w.finish(outcome))
    if w.route == merge_method.SELF:
        # 投入結果と項目の対応を確かめられない項目は、結び付けも除外もしない（別の実行や利用者の項目を自分の承認にしない）
        # この実行が投入を送っていない（別のコマンドの追加、または送る前から既にあった項目）なら、同じ承認の結び付けを確かめてから監視する
        if entry_at is None or (not enqueuer.sent and not _owned(w, entry_at, outcome.kind == _OTHER)):
            return AfterEnqueue(None, _untraceable(w))
        if not enqueuer.sent:
            return _after_binding(w, entry_at)
    if not _bind(w, entry_at, enqueuer.turn + 1 if enqueuer.sent else None) and w.route == merge_method.SELF:
        return AfterEnqueue(entry_at, _unbound_entry(w, entry_at))
    return _after_binding(w, entry_at)


def _unsent(w: Waiting, outcome: MergeOutcome) -> Optional[dict]:
    """追加の要求を送らなかった結果（回数の上限・通算の期限・記録を書けない）の停止。送ったときは None。"""
    if outcome.kind == _LIMIT:
        return _pending(w, outcome.detail)
    if outcome.kind == _DEADLINE:
        return _pending_again(w, f"{outcome.detail}。承認は有効のまま。同じコマンドを打ち直す")
    if outcome.kind == _UNRECORDED:
        return result.stopped(TOOL, "transient", outcome.detail, instance=w.pull.head_sha, items=pr_items(w.pull.number))
    return None


def _after_binding(w: Waiting, entry_at: Optional[str]) -> AfterEnqueue:
    """結び付けの後の確認: 承認が今も有効かを読み、失効していれば項目を外して止める。"""
    try:
        void = merge_approval.bound_void(w.hub.comments(w.pull.number), w.viewer, w.hub.trusts, w.bound)
    except GitHubError:
        if w.route != merge_method.SELF:
            raise
        return AfterEnqueue(entry_at, None)  # 読めない間は、監視（`await_queue`）が期限まで読み直し、読めなければ項目を外して止める
    if void is not None:
        got = dequeue_matched(w.hub, w.pull.number, w.bound.approval, "追加の後に承認が有効でなくなった", entry_at)
        return AfterEnqueue(entry_at, _stale_after_release(w, void_detail(w.pull.number, w.bound.approval, void), expiry_of(got, entry_at)))
    return AfterEnqueue(entry_at, None)


def released_stop(w: Waiting, detail: str, found: Expiry) -> dict:
    """失効を見つけて外した結果 `found` の停止（`_stale_after_release`。送る直前の確かめで止まった `ndf ci merge` も使う。#5099）。"""
    return _stale_after_release(w, detail, found)


def _stale_after_release(w: Waiting, detail: str, found: Expiry) -> dict:
    """承認の失効・設定の変更を見つけて外した結果 `found` の停止（経路によらず `expiry_stop` の止め方）。外せたときだけ `approval_stale`。
    外せていなければ、失効の事実を持つ同じコマンドに外そうとした項目の追加時刻（`--queued-at`）を付けて `next` に返す（打ち直すと
    その項目だけを外し直し、差し替わっていれば外さない）。"""
    if w.route == merge_method.SELF and found.dequeue == github_merge.DEQUEUE_MERGED:
        why = detail.replace(f"（{REMAKE}）", "").replace(f"。{REMAKE}", "")
        return _merged_now(w, f"{why}。外す前に PR がマージされた。マージ時の設定と承認を突き合わせた", found=found)
    kind, text = expiry_stop(detail, found)
    if w.route == merge_method.SELF and found.retry and found.entry_at is None:
        # 外す項目の追加時刻が分からない。`--queued-at` の無い同じコマンドは、項目がキューを出て設定が承認時の値に戻っていれば
        # 新しく投入するので、打ち直しを `next` に載せず、キューの画面での確かめを案内する
        return _stopped(w, kind, _unidentified(text), found.dequeue)
    again = result.command(*retry_argv(w.argv, found.entry_at)) if found.retry and w.argv else None
    return _stopped(w, kind, text, found.dequeue, again)


def _unidentified(text: str) -> str:
    """外す項目の追加時刻が分からず外せなかった停止の文。打ち直しの案内を、キューの画面で確かめて外す案内に替える。"""
    kept = text.replace(KEPT_AGAIN, "")
    return (
        kept
        + "。キューの項目の追加時刻を読めず、外す項目を特定できなかった。PR がキューに残っていれば、失効した承認のままマージされ得る。キューの画面で PR を確かめ、外すなら GitHub で外す（同じコマンドの打ち直しはキューへ入れ直し得る）"
    )


def _owned(w: Waiting, entry_at: str, wait: bool) -> bool:
    """同じ承認の別のコマンドが追加した項目（追加時刻 `entry_at`）に、別のコマンドが同じ承認の結び付けを書いたと、待つ間に確かめられるか。

    結び付けが無い・別の承認の項目は、投入した実行を特定できないので、自分の項目とみなさない。`wait` が偽なら（送る前から既にあった項目。
    これから結び付ける実行はいない）読み取りは 1 回で、真なら（同時実行に負けた。勝った実行が結び付ける）結び付けが見えるまで読み直す。"""
    window = float(limits.value(RETRY, "binding_seconds")) if wait else 0.0
    until = _until_deadline(w, clock() + window)
    found, _ = poll(
        lambda: merge_approval.entry_binding(queue_records(w)[1], entry_at),
        lambda e: e is not None,
        until,
        clock,
        sleep,
    )
    return found is not None and found.approval == w.bound.approval


def _untraceable(w: Waiting) -> dict:
    """追加時刻から項目を特定できないので、結び付けも外す操作もせずに止まる結果（追加時刻の指定のない外す操作は、別の項目を外しうる）。"""
    detail = f"#{w.pull.number} をキューへ入れたが、項目の追加時刻を特定できず承認に結び付けられない（項目は外していない）。キューの画面で PR の状態を確かめる"
    return result.stopped(TOOL, "transient", detail, instance=w.pull.head_sha, items=pr_items(w.pull.number))


def _enqueue(w: Waiting, records: merge_approval.QueueRecords, deadline: Optional[float]) -> dict:
    """追加の記録を書いて追加の要求を送り、結び付けを書いて待つ。`deadline` があれば通算の期限を数え直さない（入れ直し）。"""
    got = _put_in_queue(w, records)
    if got.stop is not None:
        return got.stop
    return await_queue(w, got.entry_at, deadline is not None, deadline)


def _unbound_entry(w: Waiting, entry_at: Optional[str]) -> dict:
    """承認に結び付けられなかった項目を外して止まる結果。外す要求が成功するまでの間にマージされた場合は、その事実を載せた成功を返す。"""
    number = w.pull.number
    got = dequeue_matched(w.hub, number, w.bound.approval, "結び付けを書けなかった", entry_at)
    if got == github_merge.DEQUEUE_MERGED:
        detail = f"#{number} がマージキューでマージされた（承認との結び付けを書けないまま）"
        return _merged_now(w, detail, unbound=True)
    kept = got not in (github_merge.REMOVED, github_merge.NOT_QUEUED)
    detail = f"#{number} のキューの項目を承認に結び付けられなかった" + (
        "。PR はキューに残っている。承認に結び付いていない。キューの画面で PR を外すかを確かめる" if kept else "（項目はキューから外した）"
    )
    return _stopped(w, "transient", detail, got)


# --- NDF だけで照らす経路（#5099） -------------------------------------------------------------------------------------------


class _Clear(NamedTuple):
    pair: release_config.ConfigPair
    void: Optional[str]
    earlier: Earlier


def _void_of(w: Waiting) -> Optional[str]:
    """承認した回答が今の有効な回答でなければ、その理由（有効なら None）。"""
    return merge_approval.bound_void(w.hub.comments(w.pull.number), w.viewer, w.hub.trusts, w.bound)


def _jst(at: float) -> str:
    return datetime.fromtimestamp(at, timezone(timedelta(hours=9))).strftime("%H:%M:%S JST")


def _config_changed(w: Waiting, oid: Optional[str]) -> str:
    return f"#{w.pull.number} のマージ先の設定がキューで待つ間に承認したバージョンから {config_version(oid)} へ変わった（{_REMAKE}）"


def _wait_clear(w: Waiting, first: Optional[tuple[release_config.ConfigPair, Sequence[Authored]]] = None) -> Optional[dict]:
    """設定を変えうる先行 PR がキューからいなくなるまで、`w.deadline`（通算の期限）まで周期で待つ。入れてよいときは None、止まるときは結果。

    待つ間も設定のバージョンと承認を読み、変われば `approval_stale` で止まる。期限に当たれば `ci_pending`（再投入の指定なしの同じ
    コマンドが `next`）。読み取りの失敗は入れずに `transient`。`first` は呼び手が読み済みの設定の組とコメントの一覧で、最初の読み取りに使い、
    読み直さない。"""
    assert w.deadline is not None  # `merge_self` が最初に決める
    until = w.deadline
    hint: list[int] = []
    told: list[bool] = []
    shared = [first] if first is not None else []

    def read() -> _Clear:
        if shared:
            pair, seen = shared.pop()
            void = merge_approval.bound_void(seen, w.viewer, w.hub.trusts, w.bound)
        else:
            pair = _read_pair(w)
            void = _void_of(w)
        if void is not None or pair.base.oid != w.bound.config or pair.pull.merged:
            return _Clear(pair, void, Earlier())
        earlier = earlier_entries(w, None, hint[0] if hint else None)
        hint[:] = earlier.blocking[:1]
        if (earlier.blocking or earlier.incomplete) and not told:
            told.append(True)
            sys.stderr.write(f"#{w.pull.number}: {_blocker_text(earlier)}が設定を変えうるので、{_jst(until)} まで入れずに待つ\n")
        return _Clear(pair, void, earlier)

    def settled(c: _Clear) -> bool:
        gone = c.pair.base.oid != w.bound.config or c.pair.pull.merged
        return c.void is not None or gone or not (c.earlier.blocking or c.earlier.incomplete)

    try:
        got, done = poll(read, settled, until, clock, sleep)
    except release_config.PairMoved as exc:
        return stale(w, f"{exc}（{_REMAKE}）", None)
    except GitHubError as exc:
        detail = f"#{w.pull.number} の先行 PR を確かめられない（キューへ入れない。打ち直せる）: {exc}"
        return result.stopped(TOOL, "transient", detail, instance=w.pull.head_sha, items=pr_items(w.pull.number))
    if got.void is not None:
        return stale(w, void_detail(w.pull.number, w.bound.approval, got.void), None)
    if got.pair.pull.merged:
        return merged_result(w, got.pair.pull.merged_at, f"#{w.pull.number} がマージされた", known=Known(got.pair.pull.merge_sha))
    if got.pair.base.oid != w.bound.config:
        return stale(w, _config_changed(w, got.pair.base.oid), None)
    if done:
        return None
    detail = f"#{w.pull.number}: {_blocker_text(got.earlier)}が設定を変えうるので、待つ上限（ci_budget）までキューへ入れなかった。承認は有効のまま。先行 PR がキューを出たら同じコマンドを打ち直す"
    return _pending_again(w, detail)


def _queue_method(w: Waiting, pair: release_config.ConfigPair) -> str:
    """マージ先のキューのマージの方式（`merge`・`squash`・`rebase`。読めなければ空）。追加の記録に書き、マージ済みの PR の設定の差を確かめるのに使う。"""
    try:
        facts = w.hub.method_rules(w.pull.base_ref, pair.strict_protected, pair.protected)
    except GitHubError:  # noqa: NDF401 ネットワーク: 方式を読めなければ記録に書かない
        return ""
    return facts.queue_method.lower() if facts is not None and facts.queue_method else ""


def _enqueue_self(w: Waiting, records: merge_approval.QueueRecords, pair: release_config.ConfigPair) -> AfterEnqueue:
    """追加の記録に種類・経路・方式を付けて入れ、結び付けを書く。結び付けを書けなければ項目を外して止める。"""
    kind = merge_approval.enqueue_kind(records, w.bound.approval, pair.pull.enqueued_at if pair.pull.in_queue else None)
    return _put_in_queue(w, records, kind, _queue_method(w, pair))


def _tagged(found: dict) -> dict:
    """結果の `outputs.queue_check` に、NDF だけで照らす経路（`self`）を載せる。"""
    outputs = dict(found["outputs"]) if "outputs" in found else {}
    return {**found, "outputs": {**outputs, "queue_check": merge_method.SELF}}


def merge_self(w: Waiting, pair: release_config.ConfigPair) -> dict:
    """NDF だけで照らす経路のマージ: 入れる前に先行 PR が設定を変えうるかを確かめて待ち、入れて結び付け、キューを出るまで待つ。

    通算の期限（`w.deadline`）は最初に決める。既にキューにある項目で再開するときは追加時刻から数える（消費済みの時間を差し引く）。"""
    if w.expire is None:
        return _no_expire(w)
    if pair.pull.merged:  # 読んでから打つまでの間にマージされていた。入れずに、マージ後の突き合わせだけを行う
        return merged_result(
            w,
            pair.pull.merged_at,
            f"#{w.pull.number} は読んだ後にマージされていた。マージ時の設定と承認を突き合わせた",
            "already",
            Known(pair.pull.merge_sha),
        )
    started = epoch_of(pair.pull.enqueued_at) if pair.pull.in_queue else None
    w = w._replace(deadline=w.deadline if w.deadline is not None else (started if started is not None else clock()) + w.budget)
    return _tagged(_self_flow(w, pair))


def _self_flow(w: Waiting, pair: release_config.ConfigPair, requeued: bool = False) -> dict:
    """入れる前の待ち・投入・入れた後の確認・キューを出るまでの待ち。入れた後に先行 PR が現れて自分を外したら、設定の組を読み直して入れる前の待ちへ戻る。"""
    removed: Optional[Removed] = None
    while True:
        found = _self_pass(w, pair, requeued, removed)
        if isinstance(found, dict):
            return found
        removed = found._replace(earlier=(*removed.earlier, removed.entry_at) if removed is not None else ())
        try:
            pair = _read_pair(w)
        except release_config.PairMoved as exc:
            return stale(w, f"{exc}（{_REMAKE}）", None)
        except GitHubError as exc:
            detail = f"#{w.pull.number} の入れ直しの前の読み取りに失敗した（自分の項目は外した。入れていない。打ち直せる）: {exc}"
            return result.stopped(TOOL, "transient", detail, instance=w.pull.head_sha, items=pr_items(w.pull.number))


class Removed(NamedTuple):
    """入れた後の確認で自分の項目を外せた記録。`why` は理由の文、`got` は外した結果（`github_merge` の定数の値）。"""

    why: str
    got: str
    entry_at: str
    earlier: tuple[
        str, ...
    ] = ()  # 同じ実行の先のループの 1 回で外せたと確かめた項目の追加時刻（結果の記録を書けなかった項目も上限に数える）


_UNREAD = "unread"  # 読めなかった読み取りの値（続けて同じ値なら `poll` が間隔を伸ばす）


def _records_retrying(w: Waiting, retry: bool) -> tuple[Sequence[Authored], merge_approval.QueueRecords]:
    """PR のコメントと自分のキューの記録を読む。`retry` なら、打ち直せば通りうる失敗（不達・5xx・上限）の間は、間隔を伸ばして通算の期限まで
    読み直す（読み直し始めを標準エラーへ知らせる）。恒久的な失敗（403 など）と期限までに読めなかった失敗は送出する。"""
    if not retry or w.deadline is None:
        return queue_records(w)
    failed: list[GitHubError] = []

    def read() -> Any:
        try:
            return queue_records(w)
        except GitHubError as exc:
            if not exc.passing:
                raise
            if exc.retry_after is not None and clock() + exc.retry_after > (w.deadline or clock()):
                raise  # 示された待ちが通算の期限に収まらない: 読み直さず、待ち時間を呼び手へ返す
            if not failed:
                until = w.deadline or clock()
                sys.stderr.write(
                    f"#{w.pull.number}: 自分の項目を外した後のコメントを読めない（{exc}）ので、{_jst(until)} まで読み直して待つ\n"
                )
            failed.append(exc)
            if exc.retry_after is not None:
                sleep(exc.retry_after)  # GitHub が示した待ちまで再照会しない
            return _UNREAD

    got, _ = poll(read, lambda found: found != _UNREAD, w.deadline, clock, sleep)
    if got == _UNREAD:
        raise failed[-1]
    return got


def _removal_limit(w: Waiting, records: merge_approval.QueueRecords, removed: Removed) -> Optional[dict]:
    """自己外しの通算が上限に当たっていれば、キューの外で `ci_pending`（`next` なし）。続けてよければ None。同時実行の記録を含む今の記録で決める。"""
    total = merge_approval.removal_total(records, w.bound.approval, (*removed.earlier, removed.entry_at))
    if total < earlier_removals():
        return None
    detail = (
        f"#{w.pull.number}: {removed.why}自分の項目を外した（外した通算 {total} 回で、入れ直しの上限 {earlier_removals()} 回に当たった）。"
        "承認は有効のまま。先行 PR がキューを出たら同じ ndf ci merge を打ち直す"
    )
    return _pending(w, detail, removed.got)


def _unread_records(w: Waiting, exc: GitHubError, removed: Optional[Removed]) -> dict:
    """コメントを読めずに止まる結果。自分の外した後（`removed`）か、最初の読み取りか（項目には触れていない）を書き分ける。
    打ち直せない失敗（権限が無い 403 など）は `next` を返さず、権限を直す必要を伝える。"""
    number = w.pull.number
    again = result.command(*w.argv) if w.argv and exc.passing else None
    fix = "" if exc.passing else "。コメントを読む権限を直してから打ち直す（このまま打ち直しても同じ失敗になる）"
    if removed is None:
        detail = f"#{number}: コメントを読めない（キューの項目には触れていない。{'打ち直せる' if exc.passing else '打ち直しても読めない'}）: {exc}{fix}"
    else:
        detail = f"#{number}: 自分の項目を外したが、外した記録を読めない（入れ直していない。{'打ち直せる' if exc.passing else '打ち直しても読めない'}）: {exc}{fix}"
    extra: dict[str, Any] = {"outputs": {"dequeue": removed.got}} if removed is not None else {}
    if again is not None:
        extra["next"] = again
    return result.stopped(TOOL, "transient", detail, instance=w.pull.head_sha, items=pr_items(number), retry_after=exc.retry_after, **extra)


def _stale_now(w: Waiting, pair: release_config.ConfigPair, seen: Sequence[Authored]) -> Optional[dict]:
    """読んだコメントで承認が有効でなくなった・読んだ設定が承認時と違うなら、承認の取り直しで止まる結果。有効なら None。
    その PR が今キューにあれば（自己外しの直後に別の実行が入れ直した項目）、`expire_entry` で追加時刻を確かめて外し、外した結果で止め方を決める。"""
    assert w.expire is not None  # `merge_self` が先に確かめる
    void = merge_approval.bound_void(seen, w.viewer, w.hub.trusts, w.bound)
    if void is not None:
        detail, why = void_detail(w.pull.number, w.bound.approval, void), "承認が有効でなくなった"
    elif pair.base.oid != w.bound.config:
        detail, why = _config_changed(w, pair.base.oid), "マージ先の設定が変わった"
    else:
        return None
    if not pair.pull.in_queue:
        return stale(w, detail, None)
    found = w.expire(w.hub, w.pull, w.bound.approval, why, Held(pair.pull.enqueued_at, pair.base.oid), seen)
    return _stale_after_release(w, detail, found)


def _resume_entry(w: Waiting, records: merge_approval.QueueRecords, entry_at: Optional[str]) -> tuple[bool, Optional[dict]]:
    """既にキューにある項目で再開する。入れた後の確認で自分の項目を外してよいか（`traced`）と、止まる結果。"""
    if entry_at is None:
        return False, _untraceable(w)
    bound = merge_approval.entry_binding(records, entry_at)
    if bound is not None and bound.approval != w.bound.approval:
        detail = f"#{w.pull.number} のキューの項目は別の承認 {bound.approval} に結び付いている。結び付けも外す操作もせずに止まる"
        return False, _stopped(w, "refused", detail, github_merge.SUPERSEDED)
    # 自分の承認の結び付けが無い項目は、投入の応答と対応付けられない（利用者が GitHub から入れたか、投入の後に結び付けを書く前に
    # 止まった）。追加の記録の時刻だけでは NDF の投入とみなさず、結び付けず、外さず、読み取りだけで見守る
    return bound is not None, None


def _enter_queue(
    w: Waiting, pair: release_config.ConfigPair, records: merge_approval.QueueRecords, seen: Sequence[Authored]
) -> AfterEnqueue:
    """キューの外から入れる: 取得済みの記録で上限が分かれば待たずに止め、先行 PR を待ち、期限を確かめて入れる。"""
    assert w.deadline is not None  # `merge_self` が最初に決める
    if (
        merge_approval.enqueue_kind(records, w.bound.approval, None) == merge_approval.KIND_AFTER_EARLIER
        and len(_self_enqueues(records, w.bound.approval)) >= 1 + earlier_removals()
    ):  # 投入の直前の判定は同時実行に備えて残す
        return AfterEnqueue(None, _pending(w, _earlier_limit_detail(w)))
    stop = _wait_clear(w, (pair, seen))
    if stop is not None:
        return AfterEnqueue(None, stop)
    if clock() >= w.deadline:  # 先行項目が消えた最終読み取りが期限の時刻でも、期限後に新しく入れない
        detail = f"#{w.pull.number} の通算の期限（ci_budget）に当たったので、キューへ入れなかった。承認は有効のまま。同じコマンドを打ち直す"
        return AfterEnqueue(None, _pending_again(w, detail))
    _, records = queue_records(w)
    return _enqueue_self(w, records, pair)


def _self_pass(w: Waiting, pair: release_config.ConfigPair, requeued: bool, removed: Optional[Removed] = None) -> dict | Removed:
    """`_self_flow` の 1 周。止まる・終わる結果を返す。入れた後の確認で自分の項目を外して待ちへ戻るときは `Removed`。

    `removed` は前のループの 1 回で自分の項目を外した記録。このループの 1 回の冒頭で読む記録で自己外しの通算の上限を決める（読み取りを前のループの 1 回と共有する）。"""
    try:
        seen, records = _records_retrying(w, removed is not None)
    except GitHubError as exc:
        return _unread_records(w, exc, removed)
    if removed is not None:
        limit = _removal_limit(w, records, removed)
        if limit is not None:
            try:
                pair = _read_pair(w)  # コメントの読み直しを待った間に設定が変わったかを、上限の停止の前に読み直す
            except release_config.PairMoved as exc:
                return stale(w, f"{exc}（{_REMAKE}）", None)
            except GitHubError:  # noqa: S110 ネットワーク: 読み直せなければ前の組で決める
                pass
            return _stale_now(w, pair, seen) or limit  # 失効していれば、上限より先に承認の取り直しを案内する
    traced = True  # 入れた後の確認で自分の項目を外してよいか（この実行の投入の応答か、自分の承認の結び付けで確かめた項目だけ）
    if pair.pull.in_queue:
        entry_at = pair.pull.enqueued_at
        traced, stop = _resume_entry(w, records, entry_at)
    else:
        got = _enter_queue(w, pair, records, seen)
        entry_at, stop = got.entry_at, got.stop
    if stop is not None:
        return stop
    checked = _after_check(w, entry_at, records) if entry_at is not None and traced else AfterCheck()
    if checked.stop is not None:
        return checked.stop
    return checked.removed if checked.removed is not None else await_queue(w._replace(traced=traced), entry_at, requeued, w.deadline)


class AfterCheck(NamedTuple):
    """`_after_check` の結果。`stop` は止まる結果、`removed` があれば自分を外して入れる前の待ちへ戻る。"""

    stop: Optional[dict] = None
    removed: Optional[Removed] = None


def _removal_written(records: merge_approval.QueueRecords, approval: int, entry_at: str, reason: str) -> bool:
    """同じ承認・追加時刻・理由の外した記録が既にあるか（同じ項目の打ち直しは、その記録を使い、新しく書かない）。"""
    return any(r.approval == approval and r.entry_at == entry_at and r.reason == reason for r in records.removals)


def _self_dequeue(w: Waiting, entry_at: str, reason: str, written: bool = False) -> tuple[str, bool]:
    """外した記録（`reason` は `earlier-entry`・`read-failed`）を書いてから、結び付けた項目（追加時刻 `entry_at`）だけを外す。

    外した結果（`github_merge` の定数の値）と、外した記録があるかを返す。外す前の照会で読んだ追加時刻か、応答の追加時刻が違えば
    `entry_changed`（別の項目を外した可能性）。記録を書けなくても、追加時刻を突き合わせた自分の項目は外す（設定を変えうる先行 PR の後ろに残さない。
    I2）。記録が無いと打ち直しが追加の種類を決められないので、呼び手は自動で入れ直さずに止まる。`written` が真なら同じ項目の記録が既にあるので書かない。"""
    recorded = written
    if not written:
        try:
            Publisher(w.hub).comment(w.pull.number, merge_approval.render_removal(w.bound.approval, entry_at, reason))
            recorded = True
        except GitHubError:  # 記録を書けなくても外す。入れ直さないことを呼び手へ返す
            recorded = False
    return dequeue_matched(w.hub, w.pull.number, w.bound.approval, reason, entry_at), recorded


def _removal_stop(w: Waiting, got: str, why: str) -> Optional[dict]:
    """自分を外した結果 `got` が、入れ直しへ進めない結果（外せなかった・別の項目・外せたが読み取りの失敗）なら、止まる結果。進めるなら None。"""
    number = w.pull.number
    if got == github_merge.ENTRY_CHANGED:
        detail = f"#{number}: {why}自分の項目を外そうとしたが、キューの項目が結び付けた項目と違った。別の項目を外した可能性がある。キューの画面で PR の状態を確かめる。同じコマンドを打ち直す"
        return _stopped(w, "transient", detail, got)
    if got == github_merge.DEQUEUE_FAILED:
        detail = f"#{number}: {why}自分の項目を外せなかった。PR はキューに残っている。同じコマンドを打ち直すと入れた後の確認から外し直す"
        return _stopped(w, "transient", detail, got)
    return None


def _after_check(w: Waiting, entry_at: str, records: merge_approval.QueueRecords) -> AfterCheck:
    """入れた後に前の項目をもう一度読み、設定を変えうる項目があれば自分を外す（入れる前に確かめた後で、先行 PR が入ることがある）。

    外せたら、入れる前の待ちへ戻る（再投入の上限に数えない。通算の上限は次のループの 1 回が決める）。読み取りが失敗したら自分を外して `transient`。
    `records` は呼び手が読み済みのコメントの記録。自分が外したと確かめられたとき（`removed`）だけ入れ直しへ進み、既にキューに無かった
    （`not_queued`。利用者が外した）ときは何もせず、`await_queue` → `_left` の外した主体の突き合わせへ渡す。"""
    number = w.pull.number
    try:
        found = earlier_entries(w, number, None)
    except GitHubError as exc:
        written = _removal_written(records, w.bound.approval, entry_at, merge_approval.REMOVED_READ_FAILED)
        got, _ = _self_dequeue(w, entry_at, merge_approval.REMOVED_READ_FAILED, written)
        why = f"入れた後の先行 PR の確認を読めず（{exc}）、"
        stop = _removal_stop(w, got, why)
        if stop is not None:
            return AfterCheck(stop)
        if got == github_merge.DEQUEUE_MERGED:
            return AfterCheck()
        detail = f"#{number}: {why}自分の項目をキューから外した（入れ直していない。打ち直せる）"
        return AfterCheck(_stopped(w, "transient", detail, got))
    if not (found.blocking or found.incomplete):
        return AfterCheck()
    written = _removal_written(records, w.bound.approval, entry_at, merge_approval.REMOVED_EARLIER)
    got, recorded = _self_dequeue(w, entry_at, merge_approval.REMOVED_EARLIER, written)
    why = f"入れた後に{_blocker_text(found)}が設定を変えうると分かったので、"
    stop = _removal_stop(w, got, why)
    if stop is not None:
        return AfterCheck(stop)
    if got != github_merge.REMOVED:
        return AfterCheck()  # 外す前にキューがマージした・既にキューに無かった。監視が結果を返し、外した主体は `_left` が突き合わせする
    if not recorded:  # 外した記録が無いと、入れ直しを自己外しの後の追加と数えられない。自動では入れ直さない
        detail = f"#{number}: {why}自分の項目をキューから外したが、外した記録を書けなかったので入れ直していない。承認は有効のまま。同じコマンドを打ち直す"
        return AfterCheck(_stopped(w, "transient", detail, got, result.command(*w.argv) if w.argv else None))
    return AfterCheck(removed=Removed(why, got, entry_at))  # 通算の上限は、次のループの 1 回の冒頭で読む記録で決める


def _read_pair(w: Waiting) -> release_config.ConfigPair:
    """待っている PR `w.pull` の設定の組を読む。"""
    return release_config.read_pair_of(w.hub, w.pull)


def _appeared(w: Waiting) -> Optional[str]:
    """同じ承認の別のコマンドの追加で、PR がキューに現れるまで待つ。現れたらその項目の追加時刻。"""
    until = _until_deadline(w, clock() + float(limits.value(RETRY, "binding_seconds")))
    pair, done = poll(lambda: _read_pair(w), lambda p: p.pull.in_queue or p.pull.merged, until, clock, sleep)
    return pair.pull.enqueued_at if done and pair.pull.in_queue else None


@dataclass(frozen=True)
class _Look:
    """`await_queue` の 1 回の読み取り。`void` は承認が有効でない理由（NDF だけで照らす経路だけが読む）、`unread` は承認を読めなかったか、
    `seen` は承認を照らしたコメントの一覧（失効した項目を外すときに読み直さずに使う）。

    `poll` は続けて読んだ値が同じ間だけ間隔を伸ばすので、`seen` は比較に入れない（承認と関係の無いコメントの追加・編集で間隔を縮めない）。"""

    pair: Optional[release_config.ConfigPair]
    void: Optional[str] = None
    unread: bool = False
    seen: Optional[Sequence[Authored]] = field(default=None, compare=False)


def await_queue(w: Waiting, entry_at: Optional[str], requeued: bool, deadline: Optional[float] = None) -> dict:
    """PR がキューを出るまで、マージ先の設定の oid と PR の状態を読む（設計の「キューへ追加した後の照らし合わせ」）。

    NDF だけで照らす経路（`w.route` が `SELF`）は、キューの検査が照らさないので、読み直しのたびに承認が今も有効かも読む（#5099）。"""
    if w.expire is None:
        return _no_expire(w)
    started = epoch_of(entry_at)
    until = deadline if deadline is not None else (started if started is not None else clock()) + w.budget
    reads_approval = w.route == merge_method.SELF

    def read() -> _Look:
        try:
            pair = _read_pair(w)
        except release_config.PairMoved:
            raise
        except GitHubError:
            if not reads_approval:
                raise
            return _Look(None, None, True)  # 読めない間は待ちを続け、期限までに読めなければ項目を外して止まる
        if not reads_approval:
            return _Look(pair)
        try:
            seen = w.hub.comments(w.pull.number)
        except GitHubError:  # 読めない間は待ちを続け、期限までに読めなければ項目を外して止まる
            return _Look(pair, None, True)
        return _Look(pair, merge_approval.bound_void(seen, w.viewer, w.hub.trusts, w.bound), seen=seen)

    def settled(look: _Look) -> bool:
        p = look.pair
        return p is not None and (
            p.pull.merged or not p.pull.in_queue or p.base.oid != w.bound.config or p.pull.enqueued_at != entry_at or look.void is not None
        )

    try:
        look, done = poll(read, settled, until, clock, sleep)
    except release_config.PairMoved as exc:
        found = (
            w.expire(w.hub, w.pull, w.bound.approval, "PR が動いた", Held(entry_at, w.bound.config)) if w.traced else _untraced(entry_at)
        )
        return _stale_after_release(w, f"{exc}（{_REMAKE}）", found)
    pair = look.pair
    if pair is None:
        return _unread(w, entry_at, state_read=False)
    if pair.pull.merged:
        known = Known(pair.pull.merge_sha, look.seen, entry_at=entry_at)  # 監視した項目の結び付けで照らす（別の項目の結び付けを採らない）
        return merged_result(w, pair.pull.merged_at, f"#{w.pull.number} がマージキューでマージされた", known=known)
    if look.void is not None:
        found = _release_watched(w, pair, entry_at, "承認が有効でなくなった", look.seen)
        return _stale_after_release(w, void_detail(w.pull.number, w.bound.approval, look.void), found)
    if pair.base.oid != w.bound.config:
        found = _release_watched(w, pair, entry_at, "マージ先の設定が変わった", look.seen)
        return _stale_after_release(w, _config_changed(w, pair.base.oid), found)
    if not done and look.unread:
        return _unread(w, entry_at, state_read=True)
    if not done:
        return _expired(w, entry_at)
    return _left(w, entry_at, requeued, until)


def _no_expire(w: Waiting) -> dict:
    """失効した項目を外す関数（`Waiting.expire`）が無い。実装の誤りなので、項目に触れずに止まる。"""
    detail = f"#{w.pull.number} の待ちに、失効した項目を外す関数が渡されていない（実装の誤り。キューの項目には触れていない）"
    return result.stopped(TOOL, "precondition", detail, instance=w.pull.head_sha, items=pr_items(w.pull.number))


def _untraced(entry_at: Optional[str]) -> Expiry:
    """投入元を確かめられない項目を見守るだけの待ち（`w.traced` が偽）の、外さずに返す結果（`origin_unknown`）。"""
    return expiry_of(github_merge.ORIGIN_UNKNOWN, entry_at)


def _traced_now(w: Waiting, entry_at: Optional[str], seen: Optional[Sequence[Authored]]) -> bool:
    """項目（追加時刻 `entry_at`）を NDF の投入と確かめられるか。再開の時点で確かめられなくても（`w.traced` が偽）、監視で読んだ
    一覧 `seen` に今の項目と同じ承認の結び付けが現れていれば確かめられたとする（#5099 r11-1）。"""
    if w.traced:
        return True
    if seen is None or entry_at is None:
        return False
    bound = merge_approval.entry_binding(merge_approval.queue_records_of(seen, w.viewer.account_id), entry_at)
    return bound is not None and bound.approval == w.bound.approval


def _release_watched(
    w: Waiting, pair: release_config.ConfigPair, entry_at: Optional[str], why: str, seen: Optional[Sequence[Authored]] = None
) -> Expiry:
    """監視を始めた項目（追加時刻 `entry_at`）だけを外す（`w.expire`。両経路で同じ）。同じ読み取りで項目が別の追加に入れ替わっていると分かれば、
    外さずに `entry_changed`。監視の項目を持たない（`entry_at` が無い）ときだけ、読んだ今の項目の追加時刻を使う。`seen` は監視で読んだ
    コメントの一覧で、項目の結び付けをそこから確かめる（追加の読み取りが失敗しても、失効を確かめた項目を外せる）。投入元を確かめられない
    項目（`w.traced` が偽）は、`seen` に今の項目と同じ承認の結び付けが現れていなければ外さずに `origin_unknown`。"""
    assert w.expire is not None  # `await_queue` が先に確かめる
    settled = settled_result(pair.pull)  # 同じ読み取りでキューを出た・マージされたと分かれば、項目を確かめずにその状態で返す
    if settled is not None:
        return expiry_of(settled, entry_at)
    if not _traced_now(w, entry_at if entry_at is not None else pair.pull.enqueued_at, seen):
        return _untraced(entry_at)
    if entry_at is None:
        return w.expire(w.hub, w.pull, w.bound.approval, why, Held(pair.pull.enqueued_at, pair.base.oid), seen)
    if pair.pull.in_queue and pair.pull.enqueued_at != entry_at:
        return expiry_of(github_merge.ENTRY_CHANGED, entry_at)
    return w.expire(w.hub, w.pull, w.bound.approval, why, Held(entry_at, pair.base.oid), seen)


def _unread(w: Waiting, entry_at: Optional[str], state_read: bool) -> dict:
    """期限までに承認のコメント（`state_read` が偽なら PR の状態も）を読めなかった。監視してきた項目（追加時刻 `entry_at`）だけを外し、
    外せたかと、読めなかったものを書き分けて `transient` で止まる。

    コメントを読めないので、別の承認の項目かの確認（`superseded`）は行えない。外す要求が項目の追加時刻を突き合わせるので、入れ替わった項目は外さない。
    利用者が GitHub から入れた項目を見守るだけの待ち（`w.traced` が偽）は、外さずに `origin_unknown` で止まる。"""
    held = Held(entry_at, w.bound.config, unbound_ok=w.traced)  # 読めないので、監視してきた項目が NDF の投入かは呼び手の確かめで決める
    got = release_hold(w.hub, w.pull, w.bound.approval, held, "承認を確かめられなかった", seen=[])
    unread = "承認・設定が今も有効か" if state_read else "PR の状態と、承認・設定が今も有効か"
    detail = f"#{w.pull.number} の{unread}を期限までに読めなかった"
    return _stopped(w, "transient", detail + _unread_outcome(got, state_read), got)


def _unread_outcome(got: str, state_read: bool) -> str:
    """承認を読めない待ちの期限で外した結果 `got` の文。分からないことは断定せず、キューに残っていればマージされ得ると知らせる。"""
    if got in (github_merge.REMOVED, github_merge.NOT_QUEUED):
        return "（項目はキューから外した）"
    if got == github_merge.DEQUEUE_MERGED:
        return "。外す前に PR がマージされた。マージの結果を確かめる"
    where = "PR はキューに残っていて" if state_read else "PR がキューに残っているかも確かめられていない。キューに残っていれば"
    why = (
        "コメントを読めないので、キューの項目を NDF が入れたかを確かめられず、外していない"
        if got == github_merge.ORIGIN_UNKNOWN
        else "項目を外せていない"
    )
    return f"。{why}。{where}、承認を確認しないままマージされ得る。キューの画面で PR を確かめ、外すなら GitHub で外してから同じコマンドを打ち直す"


def queue_records(w: Waiting) -> tuple[Sequence[Authored], merge_approval.QueueRecords]:
    """PR のコメントを読み、自分のキューの記録を取り出す。"""
    seen = w.hub.comments(w.pull.number)
    return seen, merge_approval.queue_records_of(seen, w.viewer.account_id)


def _expired(w: Waiting, entry_at: Optional[str]) -> dict:
    """通算の期限に当たった。自分が結び付けた項目だけを外し、外せて再投入の回数が残れば `--requeue` を返す。"""
    _, records = queue_records(w)
    entry = merge_approval.entry_binding(records, entry_at)
    dequeue: Optional[str] = None
    if entry is not None and entry.approval != w.bound.approval:
        dequeue = github_merge.SUPERSEDED
    elif entry is not None:  # 自分の承認の結び付けがある項目（再開の後の監視の間に結び付けが現れた項目も含む。r11-1）
        dequeue = dequeue_matched(w.hub, w.pull.number, w.bound.approval, "キューの待ちの期限", entry_at)
    detail = f"#{w.pull.number} のキューの検査が期限までに終わらなかった（承認は有効。キューの結果: {dequeue or '外していない'}）"
    if dequeue == github_merge.ENTRY_CHANGED:  # 外した応答の項目が監視してきた項目と違う（決定 6）。入れ直さずに知らせる
        detail += "。外す要求の応答の項目が、監視してきた項目と違った。別の項目を外した可能性がある。キューの画面で PR の状態を確かめてから、同じコマンドを打ち直す"
        return _stopped(w, "transient", detail, dequeue)
    left = merge_approval.counted_enqueues(records, w.bound.approval) < 1 + requeue_limit()
    again = dequeue in (github_merge.REMOVED, github_merge.NOT_QUEUED) and left
    if dequeue == github_merge.DEQUEUE_FAILED:
        detail += "。PR はキューに残っている。キューの画面で PR を外すかを確かめる"
    elif not left:
        detail += "。再投入の上限に当たった"
    return _pending(w, detail, dequeue, again)


def _requeue_self(w: Waiting, until: float) -> dict:
    """別のコマンドが外した後の入れ直し（NDF だけで照らす経路）: 通算の期限を引き継ぎ、入れる前の確認（先行 PR の待ち・追加の種類・方式の記録）へ戻す。"""
    try:
        pair = _read_pair(w)
    except release_config.PairMoved as exc:
        return stale(w, f"{exc}（{_REMAKE}）", None)
    except GitHubError as exc:
        detail = f"#{w.pull.number} の入れ直しの前の読み取りに失敗した（入れていない。打ち直せる）: {exc}"
        return result.stopped(TOOL, "transient", detail, instance=w.pull.head_sha, items=pr_items(w.pull.number))
    try:
        return _self_flow(w._replace(deadline=until), pair, True)
    except GitHubError as exc:  # 入れ直した後の失敗かもしれないので、「入れていない」とは言わない
        detail = f"#{w.pull.number} の入れ直しの途中で読み取りに失敗した（PR はキューに入っている可能性がある）。同じコマンドを打ち直すと、入っている項目の監視と外す操作を続ける: {exc}"
        return result.stopped(TOOL, "transient", detail, instance=w.pull.head_sha, items=pr_items(w.pull.number))


def _left(w: Waiting, entry_at: Optional[str], requeued: bool, until: float) -> dict:
    """PR がマージされずにキューを出た。ほかのコマンドが自分の項目を外した記録があれば 1 回だけ入れ直す。"""
    seen, records = queue_records(w)
    removed, pending = merge_approval.removed_by_other(records, entry_at, w.bound.approval)
    if not removed and pending:
        sleep(check_wait_interval())
        seen, records = queue_records(w)
        removed, pending = merge_approval.removed_by_other(records, entry_at, w.bound.approval)
    # 投入元を確かめられない項目を見守るだけの待ち（`w.traced` が偽）は、入れ直さない（NDF が入れた項目でないものを入れない）
    if removed and not requeued and w.traced and merge_approval.bound_void(seen, w.viewer, w.hub.trusts, w.bound) is None:
        if w.route == merge_method.SELF:
            return _requeue_self(w, until)
        return _enqueue(w, records, until)
    detail = f"#{w.pull.number} がマージされずにマージキューから外れた（キューの検査で外れたか、ほかの操作が外した）"
    if pending:
        detail += "。ほかのコマンドが外したかを確かめられなかった。この承認のマージのコマンドを打ち直せばキューへ入れ直せる"
    return result.stopped(TOOL, "refused", detail, instance=w.pull.head_sha, items=pr_items(w.pull.number))
