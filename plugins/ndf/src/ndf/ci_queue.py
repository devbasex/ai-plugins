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

キューの検査（`queue_check`）は、項目に結び付いた承認を記録で決め、その承認が今も有効で、グループのコミットとマージ先の設定の
バージョンが承認した組み合わせと同じときだけ通す。照らす経路で確かめられないことは失敗にする。
"""

from __future__ import annotations

import argparse
import dataclasses
import re
import sys
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple, Optional

from ndf import cli, contracts
from ndf.adapters import github_merge, github_queue, http, merge_queue
from ndf.adapters.ci import check_wait_interval, poll
from ndf.adapters.github import Authored, GitHub, GitHubError, MergeOutcome, Pull, Viewer
from ndf.adapters.publish import Publisher
from ndf.contracts import limits, result
from ndf.core import merge_approval, merge_method, release_approval, release_config
from ndf.core.production_merge import PROJECT_FILE

# GitHub の時刻（ISO 8601）の壁時計の秒（`release-steps dispatch-merge` の判定と同じ読み方）
from ndf.domains.release.dispatch_decide import epoch_of

TOOL = cli.tool_of("ndf.ci_cli")
# GitHub の公開の稼働状況（github.com だけ）と、そのうちの Actions の部品の名前・平常の状態
STATUS_URL = "https://www.githubstatus.com/api/v2/components.json"
ACTIONS_COMPONENT = "Actions"
OPERATIONAL = "operational"
RETRY = "release.dispatch-retry"
# 待ちの時計と眠り（追加時刻は GitHub の壁時計なので壁時計で数える。テストが差し替える）
clock: Callable[[], float] = time.time
sleep: Callable[[float], None] = time.sleep
# `before_enqueue` が追加の要求を送らないと決めたときの種類（呼び手へ返す `MergeOutcome.kind`。結果 JSON には出さない）
_OTHER, _LIMIT, _UNRECORDED, _DEADLINE = "queue_other", "queue_limit", "queue_unrecorded", "queue_deadline"
# 提示に結び付いたマージが止まったときに添える再開の手順（`ndf ci merge` と同じ文）
REMAKE = "資料と質問を作り直して提示し直す"
_REMAKE = REMAKE


def void_detail(number: int, approval: int, why: str) -> str:
    """承認した回答が今の有効な回答でなくなったときの文（`ndf ci merge` とキューの待ちで同じ文）。"""
    return f"#{number} の承認した回答 {approval} が、今の有効な回答ではない（{why}。{_REMAKE}）"


def config_version(oid: Optional[str]) -> str:
    """マージ先の設定のバージョンの表示（先頭 12 文字。無ければ「（無い）」）。"""
    return oid[:12] if oid else "（無い）"


_GROUP = re.compile(r"^(?:refs/heads/)?gh-readonly-queue/(?P<base>.+)/pr-(?P<number>\d+)-(?P<head>[0-9a-f]{40})$")
_MERGER = "ndf_ci_merge"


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


def pr_items(number: int, merge_sha: str = "") -> list[dict]:
    """PR の項目。マージした・マージ済みだった PR は、GitHub が返したマージコミットを持つ（単位を流す処理が、スプリントの作業場所を最後の単位のマージ結果まで進めるのに使う。#4369）。"""
    return [{"kind": "pr", "number": number, **({"merge_sha": merge_sha} if merge_sha else {})}]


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


def _valid_now(
    hub: GitHub, seen: Sequence[Authored], viewer: Viewer, pull: Pull, oid: Optional[str], entry: merge_approval.QueueEntry
) -> bool:
    """項目に結び付いた承認 `entry` が今の有効な承認か（今の HEAD への最新の提示への有効な最新の回答で、4 行が今と同じ）。"""
    now = merge_approval.BoundNow(entry.presentation, entry.approval, pull.head_sha, pull.base_ref, oid, _MERGER)
    return merge_approval.bound_void(seen, viewer, hub.trusts, now) is None


class Held(NamedTuple):
    """外すかを決める今の値: キューの項目の追加時刻と、マージ先の設定の blob の oid（判定に使った照会か待ちの読み取りの値）。"""

    entry_at: Optional[str] = None
    oid: Optional[str] = None


def release_hold(hub: GitHub, pull: Pull, mine: int, now: Held, why: str, seen: Optional[Sequence[Authored]] = None) -> str:
    """古いコマンドで止まるときにキューから外す（設計の「古いコマンドで止まるときにキューから外す条件」）。`outputs.dequeue` の値。

    今の項目（追加時刻 `entry_at`）が承認 `mine` と別の今の有効な承認に結び付いていれば外さずに `superseded`。ほかは、確かめた
    項目にだけ外す（`dequeue_recorded`）。コメントの一覧は渡されなければ 1 回読み、読めなければ外す操作を送らず `failed`（除外未確認。
    PR はキューに残っている）。応答の追加時刻が `now.entry_at` と違えば `entry_changed`（別の項目を外した可能性）。"""
    viewer = hub.viewer()
    try:
        found = seen if seen is not None else hub.comments(pull.number)
    except GitHubError:
        return github_merge.DEQUEUE_FAILED
    entry = merge_approval.entry_binding(merge_approval.queue_records_of(found, viewer.account_id), now.entry_at)
    if entry is not None and entry.approval != mine and _valid_now(hub, found, viewer, pull, now.oid, entry):
        return github_merge.SUPERSEDED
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
    if found.dequeue == github_merge.DEQUEUE_MERGED:
        return "transient", detail + "。外す前に PR がマージされた。マージの結果を確かめる"
    again = "。PR はキューに残っている（失効した承認のまま）。同じコマンドを打ち直すと外す操作をやり直す（承認の取り直しは外せてから）"
    return "transient", detail + again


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


def _bind(w: Waiting, entry_at: Optional[str]) -> bool:
    """追加時刻 `entry_at` の項目に、照らし合わせを済ませた承認を結び付け、書けたかを返す。

    キューの検査の経路は、書けなくても待ちを続ける（キューの検査が項目を通さない）。NDF だけで照らす経路は、呼び手が外して止める。"""
    if entry_at is None:
        return w.route != merge_method.SELF
    body = merge_approval.render_entry(w.bound.approval, w.bound.presentation, w.bound.config, entry_at)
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
    if not _bind(w, entry_at) and w.route == merge_method.SELF:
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
        got = merge_approval.dequeue_recorded(w.hub, w.pull.number, w.bound.approval, "追加の後に承認が有効でなくなった", entry_at)
        return AfterEnqueue(entry_at, _stale_after_release(w, void_detail(w.pull.number, w.bound.approval, void), got.dequeued.result))
    return AfterEnqueue(entry_at, None)


def _stale_after_release(w: Waiting, detail: str, got: str) -> dict:
    """承認の失効・設定の変更を見つけて外した結果の停止（経路によらず `expiry_stop` の止め方）。外せたときだけ `approval_stale`。
    外せていなければ、失効の事実を持つ同じコマンドを `next` に返す（打ち直すと外す操作をやり直す）。"""
    found = expiry_of(got)
    kind, text = expiry_stop(detail, found)
    again = None if found.stale or found.dequeue == github_merge.DEQUEUE_MERGED or not w.argv else result.command(*w.argv)
    return _stopped(w, kind, text, got, again)


def _owned(w: Waiting, entry_at: str, wait: bool) -> bool:
    """同じ承認の別のコマンドが追加した項目（追加時刻 `entry_at`）に、別のコマンドが同じ承認の結び付けを書いたと、待つ間に確かめられるか。

    結び付けが無い・別の承認の項目は、投入した実行を特定できないので、自分の項目とみなさない。`wait` が偽なら（送る前から既にあった項目。
    これから結び付ける実行はいない）読み取りは 1 回で、真なら（同時実行に負けた。勝った実行が結び付ける）結び付けが見えるまで読み直す。"""
    window = float(limits.value(RETRY, "binding_seconds")) if wait else 0.0
    until = _until_deadline(w, clock() + window)
    found, _ = poll(
        lambda: merge_approval.entry_binding(_queue_records(w)[1], entry_at),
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
    got = merge_approval.dequeue_recorded(w.hub, number, w.bound.approval, "結び付けを書けなかった", entry_at).dequeued.result
    if got == github_merge.DEQUEUE_MERGED:
        detail = f"#{number} がマージキューでマージされた（承認との結び付けを書けないまま）"
        return result.result(TOOL, result.OK, detail, items=pr_items(number), metrics={"merge": "merged"}, outputs={"entry_unbound": True})
    kept = got not in (github_merge.REMOVED, github_merge.NOT_QUEUED)
    detail = f"#{number} のキューの項目を承認に結び付けられなかった" + (
        "。PR はキューに残っている。承認に結び付いていない。キューの画面で PR を外すかを確かめる" if kept else "（項目はキューから外した）"
    )
    return _stopped(w, "transient", detail, got)


# --- NDF だけで照らす経路（#5099） -------------------------------------------------------------------------------------------


class Earlier(NamedTuple):
    """自分より前に並ぶ項目の確認。`blocking` は設定を変えうる PR の番号、`incomplete` はキューの一覧が不完全か。"""

    blocking: tuple[int, ...] = ()
    incomplete: bool = False


def earlier_entries(w: Waiting, mine: Optional[int], hint: Optional[int]) -> Earlier:
    """自分より前に並ぶ項目のうち、マージ先の設定を変えうる PR を調べる。

    `mine` が無ければ入れる前で、キューの全項目が前に並ぶ。あれば、その PR 番号の項目より位置が小さい項目だけを調べる。`hint`（前の周期で
    待つ原因になった PR）を先頭に読み、1 件でも変えうる PR が見つかれば残りを読まない。変更ファイルを読み切れない・項目の HEAD と
    読んだ HEAD が違う PR は、変えうるものとして数える。読み取りの失敗は `GitHubError` のまま送出する。"""
    read = github_queue.queue_items(w.hub, w.pull.base_ref, merge_queue.QUEUE_PAGES)
    position = next((i.position for i in read.items if i.number == mine), None) if mine is not None else None
    ahead = [i for i in read.items if i.number != w.pull.number and (position is None or i.position < position)]
    retries = int(limits.value(RETRY, "files_retries"))
    for item in sorted(ahead, key=lambda i: i.number != hint):
        files = github_queue.pull_files(w.hub, item.number, retries)
        if files.head != item.head:
            files = dataclasses.replace(files, complete=False)
        if github_queue.may_change(files, PROJECT_FILE):
            return Earlier((item.number,), not read.complete)
    return Earlier((), not read.complete)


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


def _blocker_text(earlier: Earlier) -> str:
    """停止理由・進行の出力に書く、待つ原因の言い方。"""
    if earlier.blocking:
        return "先行 PR " + "、".join(f"#{n}" for n in earlier.blocking)
    return "キューの一覧（不完全で、変更ファイルを確かめきれない PR がある）"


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
        return result.result(
            TOOL, result.OK, f"#{w.pull.number} がマージされた", items=pr_items(w.pull.number), metrics={"merge": "merged"}
        )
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
    started = epoch_of(pair.pull.enqueued_at) if pair.pull.in_queue else None
    w = w._replace(deadline=w.deadline if w.deadline is not None else (started if started is not None else clock()) + w.budget)
    return _tagged(_self_flow(w, pair))


def _self_flow(w: Waiting, pair: release_config.ConfigPair, requeued: bool = False) -> dict:
    """入れる前の待ち・投入・入れた後の確認・キューを出るまでの待ち。入れた後に先行 PR が現れて自分を外したら、設定の組を読み直して入れる前の待ちへ戻る。"""
    while True:
        found = _self_pass(w, pair, requeued)
        if isinstance(found, dict):
            return found
        try:
            pair = _read_pair(w)
        except release_config.PairMoved as exc:
            return stale(w, f"{exc}（{_REMAKE}）", None)
        except GitHubError as exc:
            detail = f"#{w.pull.number} の入れ直しの前の読み取りに失敗した（自分の項目は外した。入れていない。打ち直せる）: {exc}"
            return result.stopped(TOOL, "transient", detail, instance=w.pull.head_sha, items=pr_items(w.pull.number))


def _self_pass(w: Waiting, pair: release_config.ConfigPair, requeued: bool) -> dict | None:
    """`_self_flow` の 1 周。止まる・終わる結果を返す。入れた後の確認で自分の項目を外して待ちへ戻るときは None。"""
    seen, records = _queue_records(w)
    assert w.deadline is not None  # `merge_self` が最初に決める
    traced = True  # 入れた後の確認で自分の項目を外してよいか（この実行が入れたか、過去の NDF の投入と照合できた項目だけ）
    if pair.pull.in_queue:
        entry_at = pair.pull.enqueued_at
        if entry_at is None:
            return _untraceable(w)
        bound = merge_approval.entry_binding(records, entry_at)
        if bound is not None and bound.approval != w.bound.approval:
            detail = f"#{w.pull.number} のキューの項目は別の承認 {bound.approval} に結び付いている。結び付けも外す操作もせずに止まる"
            return _stopped(w, "refused", detail, github_merge.SUPERSEDED)
        if bound is None:
            # 投入元を確かめられない項目（利用者が GitHub から入れたもの）は結び付けず、外さず、読み取りだけで見守る
            traced = _traced(w, records, entry_at)
            if traced and not _bind(w, entry_at):
                return _unbound_entry(w, entry_at)
    else:
        if (
            merge_approval.enqueue_kind(records, w.bound.approval, None) == merge_approval.KIND_AFTER_EARLIER
            and len(_self_enqueues(records, w.bound.approval)) >= 1 + earlier_removals()
        ):  # 取得済みの記録で上限が分かるなら、待たずに止める（投入の直前の判定は同時実行に備えて残す）
            return _pending(w, _earlier_limit_detail(w))
        stop = _wait_clear(w, (pair, seen))
        if stop is not None:
            return stop
        if clock() >= w.deadline:  # 先行項目が消えた最終読み取りが期限の時刻でも、期限後に新しく入れない
            return _pending_again(
                w,
                f"#{w.pull.number} の通算の期限（ci_budget）に当たったので、キューへ入れなかった。承認は有効のまま。同じコマンドを打ち直す",
            )
        _, records = _queue_records(w)
        got = _enqueue_self(w, records, pair)
        if got.stop is not None:
            return got.stop
        entry_at = got.entry_at
    checked = _after_check(w, entry_at, records) if entry_at is not None and traced else AfterCheck()
    if checked.stop is not None:
        return checked.stop
    return None if checked.again else await_queue(w, entry_at, requeued, w.deadline)


class AfterCheck(NamedTuple):
    """`_after_check` の結果。`stop` は止まる結果、`again` は自分を外して入れる前の待ちへ戻るか。"""

    stop: Optional[dict] = None
    again: bool = False


def _traced(w: Waiting, records: merge_approval.QueueRecords, entry_at: str) -> bool:
    """既にキューにある項目（追加時刻 `entry_at`）が、同じ承認の過去の NDF の投入と照合できるか（追加の記録が、追加時刻の直前の
    結び付けを待つ上限の秒以内にある）。照合できない項目（利用者が GitHub から入れたもの）は自己外しの対象にしない。"""
    at = epoch_of(entry_at)
    if at is None:
        return False
    window = float(limits.value(RETRY, "binding_seconds"))
    taken = [
        t
        for t in (epoch_of(e.entry_at) for e in records.entries if e.approval == w.bound.approval and e.entry_at != entry_at)
        if t is not None
    ]
    for e in merge_approval.valid_enqueues(records, w.bound.approval):
        posted = epoch_of(e.created_at)
        # 追加の記録が、別の項目に使い済み（その記録の直後の窓に別の項目の結び付けがある）なら、この項目の投入元でない
        if posted is not None and at - window <= posted <= at and not any(posted <= t <= posted + window for t in taken):
            return True
    return False


def _removal_written(records: merge_approval.QueueRecords, approval: int, entry_at: str, reason: str) -> bool:
    """同じ承認・追加時刻・理由の外した記録が既にあるか（同じ項目の打ち直しは、その記録を使い、新しく書かない）。"""
    return any(r.approval == approval and r.entry_at == entry_at and r.reason == reason for r in records.removals)


def _self_dequeue(w: Waiting, entry_at: str, reason: str, written: bool = False) -> str:
    """外した記録（`reason` は `earlier-entry`・`read-failed`）を書いてから、結び付けた項目（追加時刻 `entry_at`）だけを外す。

    `github_merge` の定数の値を返す。外す前の照会で読んだ追加時刻か、応答の追加時刻が違えば `entry_changed`（別の項目を外した可能性）。
    記録を書けなければ外さず `failed`（記録なしで外すと、打ち直しが追加の種類を決められず再投入の上限を使う）。`written` が真なら
    同じ項目の記録が既にあるので書かない。"""
    if not written:
        try:
            Publisher(w.hub).comment(w.pull.number, merge_approval.render_removal(w.bound.approval, entry_at, reason))
        except GitHubError:
            return github_merge.DEQUEUE_FAILED
    got = merge_approval.dequeue_recorded(w.hub, w.pull.number, w.bound.approval, reason, entry_at).dequeued
    return confirmed_removal(got, entry_at)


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

    外せて自己外しの通算が `earlier_removals` 回未満なら、入れる前の待ちへ戻る（再投入の上限に数えない）。通算に当たったら、キューの外で
    `ci_pending`（`next` なし。先行 PR がキューを出たら同じコマンドを打ち直す）。読み取りが失敗したら自分を外して `transient`。
    `records` は呼び手が読み済みのコメントの記録。自分が外したと確かめられたとき（`removed`）だけ入れ直しへ進み、既にキューに無かった
    （`not_queued`。利用者が外した）ときは何もせず、`await_queue` → `_left` の外した主体の照合へ渡す。"""
    number = w.pull.number
    try:
        found = earlier_entries(w, number, None)
    except GitHubError as exc:
        written = _removal_written(records, w.bound.approval, entry_at, merge_approval.REMOVED_READ_FAILED)
        got = _self_dequeue(w, entry_at, merge_approval.REMOVED_READ_FAILED, written)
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
    got = _self_dequeue(w, entry_at, merge_approval.REMOVED_EARLIER, written)
    why = f"入れた後に{_blocker_text(found)}が設定を変えうると分かったので、"
    stop = _removal_stop(w, got, why)
    if stop is not None:
        return AfterCheck(stop)
    if got != github_merge.REMOVED:
        return AfterCheck()  # 外す前にキューがマージした・既にキューに無かった。監視が結果を返し、外した主体は `_left` が照合する
    try:
        _, after = _queue_records(w)  # 入れ直しの可否は、書いた後の記録（同時実行の記録を含む）で決める
    except GitHubError as exc:
        return AfterCheck(
            _stopped(
                w, "transient", f"#{number}: {why}自分の項目を外したが、外した記録を読めない（入れ直していない。打ち直せる）: {exc}", got
            )
        )
    total = merge_approval.removal_total(after, w.bound.approval)
    if total < earlier_removals():
        return AfterCheck(again=True)
    detail = (
        f"#{number}: {why}自分の項目を外した（外した通算 {total} 回で、入れ直しの上限 {earlier_removals()} 回に当たった）。"
        "承認は有効のまま。先行 PR がキューを出たら同じ ndf ci merge を打ち直す"
    )
    return AfterCheck(_pending(w, detail, got))


def _read_pair(w: Waiting) -> release_config.ConfigPair:
    """待っている PR `w.pull` の設定の組を読む。"""
    return release_config.read_pair_of(w.hub, w.pull)


def _appeared(w: Waiting) -> Optional[str]:
    """同じ承認の別のコマンドの追加で、PR がキューに現れるまで待つ。現れたらその項目の追加時刻。"""
    until = _until_deadline(w, clock() + float(limits.value(RETRY, "binding_seconds")))
    pair, done = poll(lambda: _read_pair(w), lambda p: p.pull.in_queue or p.pull.merged, until, clock, sleep)
    return pair.pull.enqueued_at if done and pair.pull.in_queue else None


class _Look(NamedTuple):
    """`await_queue` の 1 回の読み取り。`void` は承認が有効でない理由（NDF だけで照らす経路だけが読む）、`unread` は承認を読めなかったか。"""

    pair: Optional[release_config.ConfigPair]
    void: Optional[str] = None
    unread: bool = False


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
            return _Look(pair, _void_of(w))
        except GitHubError:  # 読めない間は待ちを続け、期限までに読めなければ項目を外して止まる
            return _Look(pair, None, True)

    def settled(look: _Look) -> bool:
        p = look.pair
        return p is not None and (
            p.pull.merged or not p.pull.in_queue or p.base.oid != w.bound.config or p.pull.enqueued_at != entry_at or look.void is not None
        )

    try:
        look, done = poll(read, settled, until, clock, sleep)
    except release_config.PairMoved as exc:
        got = w.expire(w.hub, w.pull, w.bound.approval, "PR が動いた", Held(entry_at, w.bound.config)).dequeue
        return _stale_after_release(w, f"{exc}（{_REMAKE}）", got)
    pair = look.pair
    if pair is None:
        return _unread(w, entry_at)
    if pair.pull.merged:
        detail = f"#{w.pull.number} がマージキューでマージされた"
        return result.result(TOOL, result.OK, detail, items=pr_items(w.pull.number), metrics={"merge": "merged"})
    if look.void is not None:
        got = _release_watched(w, pair, entry_at, "承認が有効でなくなった")
        return _stale_after_release(w, void_detail(w.pull.number, w.bound.approval, look.void), got)
    if pair.base.oid != w.bound.config:
        got = _release_watched(w, pair, entry_at, "マージ先の設定が変わった")
        return _stale_after_release(w, _config_changed(w, pair.base.oid), got)
    if not done and look.unread:
        return _unread(w, entry_at)
    if not done:
        return _expired(w, entry_at)
    return _left(w, entry_at, requeued, until)


def _no_expire(w: Waiting) -> dict:
    """失効した項目を外す関数（`Waiting.expire`）が無い。実装の誤りなので、項目に触れずに止まる。"""
    detail = f"#{w.pull.number} の待ちに、失効した項目を外す関数が渡されていない（実装の誤り。キューの項目には触れていない）"
    return result.stopped(TOOL, "precondition", detail, instance=w.pull.head_sha, items=pr_items(w.pull.number))


def _release_watched(w: Waiting, pair: release_config.ConfigPair, entry_at: Optional[str], why: str) -> str:
    """監視を始めた項目（追加時刻 `entry_at`）だけを外す（`w.expire`。両経路で同じ）。同じ読み取りで項目が別の追加に入れ替わっていると分かれば、
    外さずに `entry_changed`。監視の項目を持たない（`entry_at` が無い）ときだけ、読んだ今の項目の追加時刻を使う。"""
    assert w.expire is not None  # `await_queue` が先に確かめる
    if entry_at is None:
        return w.expire(w.hub, w.pull, w.bound.approval, why, Held(pair.pull.enqueued_at, pair.base.oid)).dequeue
    if pair.pull.in_queue and pair.pull.enqueued_at != entry_at:
        return github_merge.ENTRY_CHANGED
    return w.expire(w.hub, w.pull, w.bound.approval, why, Held(entry_at, pair.base.oid)).dequeue


def _unread(w: Waiting, entry_at: Optional[str]) -> dict:
    """期限までに承認のコメントを読めなかった。監視してきた項目（追加時刻 `entry_at`）だけを外し、外せたかで文を分けて `transient` で止まる。

    コメントを読めないので、別の承認の項目かの確認（`superseded`）は行えない。外す要求が項目の追加時刻を突き合わせるので、入れ替わった項目は外さない。"""
    got = release_hold(w.hub, w.pull, w.bound.approval, Held(entry_at, w.bound.config), "承認を確かめられなかった", seen=[])
    detail = f"#{w.pull.number} の承認・設定が今も有効かを期限までに読めなかった"
    detail += (
        "（項目はキューから外した）"
        if got in (github_merge.REMOVED, github_merge.NOT_QUEUED)
        else "。PR はキューに残っている。承認を確認できていない"
    )
    return _stopped(w, "transient", detail, got)


def _queue_records(w: Waiting) -> tuple[Sequence[Authored], merge_approval.QueueRecords]:
    """PR のコメントを読み、自分のキューの記録を取り出す。"""
    seen = w.hub.comments(w.pull.number)
    return seen, merge_approval.queue_records_of(seen, w.viewer.account_id)


def _expired(w: Waiting, entry_at: Optional[str]) -> dict:
    """通算の期限に当たった。自分が結び付けた項目だけを外し、外せて再投入の回数が残れば `--requeue` を返す。"""
    _, records = _queue_records(w)
    entry = merge_approval.entry_binding(records, entry_at)
    dequeue: Optional[str] = None
    if entry is not None and entry.approval != w.bound.approval:
        dequeue = github_merge.SUPERSEDED
    elif entry is not None:
        dequeue = merge_approval.dequeue_recorded(w.hub, w.pull.number, w.bound.approval, "キューの待ちの期限", entry_at).dequeued.result
    left = merge_approval.counted_enqueues(records, w.bound.approval) < 1 + requeue_limit()
    again = dequeue in (github_merge.REMOVED, github_merge.NOT_QUEUED) and left
    detail = f"#{w.pull.number} のキューの検査が期限までに終わらなかった（承認は有効。キューの結果: {dequeue or '外していない'}）"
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
    seen, records = _queue_records(w)
    removed, pending = merge_approval.removed_by_other(records, entry_at, w.bound.approval)
    if not removed and pending:
        sleep(check_wait_interval())
        seen, records = _queue_records(w)
        removed, pending = merge_approval.removed_by_other(records, entry_at, w.bound.approval)
    if removed and not requeued and merge_approval.bound_void(seen, w.viewer, w.hub.trusts, w.bound) is None:
        if w.route == merge_method.SELF:
            return _requeue_self(w, until)
        return _enqueue(w, records, until)
    detail = f"#{w.pull.number} がマージされずにマージキューから外れた（キューの検査で外れたか、ほかの操作が外した）"
    if pending:
        detail += "。ほかのコマンドが外したかを確かめられなかった。この承認のマージのコマンドを打ち直せばキューへ入れ直せる"
    return result.stopped(TOOL, "refused", detail, instance=w.pull.head_sha, items=pr_items(w.pull.number))


# --- キューの検査（`ndf ci queue-check`） -----------------------------------------------------------------------------------


def _fail(number: int, detail: str) -> dict:
    return result.stopped(TOOL, "refused", f"#{number} のキューの検査: {detail}", items=pr_items(number))


def _trusted_writers(seen: Sequence[Authored], mark: str, trusts: Callable[[Authored], bool]) -> set[int]:
    """マーカー `mark` を含むコメントの書き手のうち、write 以上の権限を持つ（`trusts` を通る）アカウントの ID。

    追加時刻は PR の公開情報なので、権限の無い人が同じ時刻の偽の記録を書けば本物より優先されてしまう。書き手をここで絞る。"""
    return {c.author_id for c in seen if mark in c.body and c.author_id > 0 and trusts(c)}


def _entries_by_any(
    seen: Sequence[Authored], entry_at: Optional[str], trusts: Callable[[Authored], bool]
) -> Optional[merge_approval.QueueEntry]:
    """信用する書き手（`trusts`）の結び付けのうち、追加時刻 `entry_at` を持つ最も新しいもの（書き手は呼び手が提示・回答の書き手と照らす）。"""
    writers = _trusted_writers(seen, merge_approval.ENTRY_MARK, trusts)
    found = [e for w in writers if (e := merge_approval.entry_binding(merge_approval.queue_records_of(seen, w), entry_at))]
    return max(found, key=lambda e: e.comment_id) if found else None


def _recent_enqueue(seen: Sequence[Authored], entry_at: Optional[str], trusts: Callable[[Authored], bool]) -> bool:
    """今の項目の追加時刻より前の、結び付けを待つ上限の秒以内に、信用する書き手（`trusts`）が投稿した有効な追加の記録があるか。"""
    at = epoch_of(entry_at)
    if at is None:
        return False
    window = float(limits.value(RETRY, "binding_seconds"))
    writers = _trusted_writers(seen, merge_approval.ENQUEUE_MARK, trusts)
    for writer in writers:
        records = merge_approval.queue_records_of(seen, writer)
        valid = {e.comment_id for a in {e.approval for e in records.enqueues} for e in merge_approval.valid_enqueues(records, a)}
        for e in records.enqueues:
            posted = epoch_of(e.created_at)
            if e.comment_id in valid and posted is not None and at - window <= posted <= at:
                return True
    return False


def _binding(hub: GitHub, number: int, entry_at: Optional[str]) -> tuple[Optional[merge_approval.QueueEntry], Sequence[Authored]]:
    """項目に結び付いた承認と、読んだコメントの一覧。結び付けが無く追加の記録が新しければ、現れるまで読み直して待つ。"""
    seen = hub.comments(number)
    entry = _entries_by_any(seen, entry_at, hub.trusts)
    if entry is not None or not _recent_enqueue(seen, entry_at, hub.trusts):
        return entry, seen
    until = (epoch_of(entry_at) or clock()) + float(limits.value(RETRY, "binding_seconds"))
    seen, _ = poll(
        lambda: hub.comments(number), lambda found: _entries_by_any(found, entry_at, hub.trusts) is not None, until, clock, sleep
    )
    return _entries_by_any(seen, entry_at, hub.trusts), seen


def add_queue_check(sub: Any, hub_of: Callable[[argparse.Namespace], GitHub]) -> None:
    """サブコマンド `queue-check` の引数（`ndf ci` の引数の表に足す）。`hub_of` は引数から GitHub の読み書きを作る。"""
    q = sub.add_parser("queue-check", help="merge queue の項目を、結び付いた承認とマージ先の設定のバージョンで照らす（#4795）")
    q.add_argument("--repo", required=True, help="<所有者>/<リポジトリ>")
    q.add_argument("--group-head", required=True, help="グループのコミット（merge_group.head_sha）")
    q.add_argument("--group-base", required=True, help="グループのマージ先のコミット（merge_group.base_sha）")
    q.add_argument("--head-ref", required=True, help="グループのブランチ名（merge_group.head_ref）")
    q.set_defaults(run=lambda args: queue_check(hub_of(args), args))


def queue_check(hub: GitHub, args: argparse.Namespace) -> dict:
    """キューの項目（グループのブランチ名 `--head-ref`）が、結び付いた承認とその時点の設定で照らせるときだけ通す。"""
    m = _GROUP.match(args.head_ref)
    if m is None:
        return result.stopped(TOOL, "invalid", f"--head-ref {args.head_ref} は merge queue のグループのブランチ名でない")
    base, number, head = m["base"], int(m["number"]), m["head"]
    group = release_config.read_queue_group(hub, number, base, args.group_head, args.group_base, head)
    entry, seen = _binding(hub, number, group.pull.enqueued_at)
    if entry is None:
        return _unbound(hub, number, head, seen)
    writer = Viewer("", entry.author_id)
    now = merge_approval.BoundNow(entry.presentation, entry.approval, head, base, entry.config, _MERGER)
    void = merge_approval.bound_void(seen, writer, hub.trusts, now)
    if void is not None:
        return _fail(number, f"結び付いた承認 {entry.approval} が今の有効な承認でない（{void}）")
    if group.base_oid != entry.config:
        return _fail(number, f"キューのマージ先の設定のバージョン {group.base_oid} が承認した {entry.config} と違う")
    if group.group_oid not in (entry.config, group.head_oid):
        return _fail(number, f"グループのコミットの設定のバージョン {group.group_oid} が承認した組み合わせと違う")
    return result.result(TOOL, result.OK, f"#{number} の承認 {entry.approval} と設定のバージョンを照らした", items=pr_items(number))


def _unbound(hub: GitHub, number: int, head: str, seen: Sequence[Authored]) -> dict:
    """結び付けの無い項目: 最新の提示が `ndf ci merge` の主体を固定していれば照らす経路の項目なので失敗、ほかは照らさずに通す。"""
    shown = [p for i, c in enumerate(seen) if not c.edited and hub.trusts(c) and (p := release_approval.request_in(c, i)) is not None]
    latest = release_approval.latest_presentation(shown, head)
    if latest is not None and latest.fixed is not None and latest.fixed.merger == _MERGER:
        return _fail(number, "ndf ci merge が担う提示への項目なのに、承認との結び付けの記録が無い")
    return result.result(TOOL, result.OK, f"#{number} は提示に結び付いたマージの項目でないので照らさない", items=pr_items(number))
