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

キューの検査（`queue_check`）は、項目に結び付いた承認を記録で決め、その承認が今も有効で、グループのコミットとマージ先の設定の
バージョンが承認した組み合わせと同じときだけ通す。照らす経路で確かめられないことは失敗にする。
"""

from __future__ import annotations

import argparse
import base64
import functools
import json
import os
import re
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import cli, contracts, identity
from ndf.adapters import git as git_mod
from ndf.adapters import github as github_mod
from ndf.adapters import github_merge, github_queue, http
from ndf.adapters.ci import check_wait_interval, poll
from ndf.adapters.github import Authored, GitHub, GitHubError, MergeOutcome, Pull, Viewer
from ndf.adapters.publish import Publisher
from ndf.contracts import limits, result
from ndf.core import branch_strategy, merge_approval, merge_method, production_merge, release_approval, release_config
from ndf.domains.release import names_decide, route_decide, tagging
from ndf.domains.release import plugins as plugins_mod
from ndf.domains.release import version_store as store_mod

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
_OTHER, _LIMIT, _UNRECORDED = "queue_other", "queue_limit", "queue_unrecorded"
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

    entry_at: Optional[str]
    oid: Optional[str]


def release_hold(hub: GitHub, pull: Pull, mine: int, now: Held, why: str, seen: Optional[Sequence[Authored]] = None) -> str:
    """古いコマンドで止まるときにキューから外す（設計の「古いコマンドで止まるときにキューから外す条件」）。`outputs.dequeue` の値。

    今の項目（追加時刻 `entry_at`）が承認 `mine` と別の今の有効な承認に結び付いていれば外さずに `superseded`。ほかは、確かめた
    項目にだけ外す（`dequeue_recorded`）。コメントの一覧は渡されなければ 1 回読む。"""
    viewer = hub.viewer()
    found = seen if seen is not None else hub.comments(pull.number)
    entry = merge_approval.entry_binding(merge_approval.queue_records_of(found, viewer.account_id), now.entry_at)
    if entry is not None and entry.approval != mine and _valid_now(hub, found, viewer, pull, now.oid, entry):
        return github_merge.SUPERSEDED
    return merge_approval.dequeue_recorded(hub, pull.number, mine, why, now.entry_at).dequeued.result


class _Enqueuer:
    """キューへの追加の要求の直前（`MergeExpect.before_enqueue`）に、追加の記録を書いて追加を 1 回に確定する（「追加の 1 回ごとの確定」）。"""

    def __init__(self, w: Waiting, used: int) -> None:
        self.w, self.used = w, used

    def __call__(self) -> Optional[MergeOutcome]:
        w, head = self.w, self.w.pull.head_sha
        try:
            mine = Publisher(w.hub).comment(w.pull.number, merge_approval.render_enqueue(w.bound.approval, self.used + 1)).comment_id
        except GitHubError as exc:
            return MergeOutcome(False, _UNRECORDED, f"#{w.pull.number} のキューへの追加の記録を書けない（追加しない）: {exc}", head)
        records = merge_approval.queue_records_of(w.hub.comments(w.pull.number), w.viewer.account_id)
        valid = merge_approval.valid_enqueues(records, w.bound.approval)
        allowed = {e.comment_id for e in valid[: 1 + requeue_limit()]}
        if mine in allowed:
            return None
        if mine in {e.comment_id for e in valid}:
            return MergeOutcome(False, _LIMIT, f"#{w.pull.number} は同じ承認でキューへの再投入の上限に当たった（追加しない）", head)
        return MergeOutcome(False, _OTHER, f"#{w.pull.number} は同じ承認の別のコマンドがキューへ追加する", head)


def _bind(w: Waiting, entry_at: Optional[str]) -> None:
    """追加時刻 `entry_at` の項目に、照らし合わせを済ませた承認を結び付ける。書けなくても待ちは続ける（キューの検査が項目を通さない）。"""
    if entry_at is None:
        return
    body = merge_approval.render_entry(w.bound.approval, w.bound.presentation, w.bound.config, entry_at)
    try:
        Publisher(w.hub).comment(w.pull.number, body)
    except GitHubError:  # noqa: S110 ネットワーク: 結び付けを失った項目はキューの検査が通さず、追加は再投入の回数に数える
        pass


def requeue_check(w: Waiting, records: merge_approval.QueueRecords) -> Optional[dict]:
    """同じ承認で追加したことがあるときの再投入の確かめ（回数の上限と GitHub Actions の稼働状況）。通れば None。"""
    used = len(merge_approval.valid_enqueues(records, w.bound.approval))
    if used == 0:
        return None
    if used >= 1 + requeue_limit():
        return _pending(w, f"#{w.pull.number} は同じ承認でキューへの再投入の上限（{requeue_limit()} 回）に当たった。キューへ入れない")

    def read() -> Optional[str]:
        return actions_status(w.hub.api.config.base_url)

    status, done = poll(read, lambda s: s in (None, OPERATIONAL), clock() + w.budget, clock, sleep)
    if not done:
        return _pending(w, f"GitHub Actions の稼働状況が {status} のまま回復しない（{STATUS_URL}）。キューへ入れない")
    return None


def merge_bound(w: Waiting, pair: release_config.ConfigPair) -> dict:
    """提示に結び付いたマージを merge queue で入れ、キューを出るまで待つ。"""
    seen = w.hub.comments(w.pull.number)
    records = merge_approval.queue_records_of(seen, w.viewer.account_id)
    if pair.pull.in_queue:
        entry_at = pair.pull.enqueued_at
        bound = merge_approval.entry_binding(records, entry_at)
        if bound is None or bound.approval != w.bound.approval:
            _bind(w, entry_at)
        return await_queue(w, entry_at, False)
    return _enqueue(w, records, None)


def _enqueue(w: Waiting, records: merge_approval.QueueRecords, deadline: Optional[float]) -> dict:
    """追加の記録を書いて追加の要求を送り、結び付けを書いて待つ。`deadline` があれば通算の期限を数え直さない（入れ直し）。"""
    refused = requeue_check(w, records)
    if refused is not None:
        return refused
    used = len(merge_approval.valid_enqueues(records, w.bound.approval))
    outcome = w.send(_Enqueuer(w, used))
    if outcome.kind == _LIMIT:
        return _pending(w, outcome.detail)
    if outcome.kind == _UNRECORDED:
        return result.stopped(TOOL, "transient", outcome.detail, instance=w.pull.head_sha, items=pr_items(w.pull.number))
    entry_at = outcome.entry_at
    if outcome.kind == _OTHER:
        entry_at = _appeared(w)
        if entry_at is None:
            return _pending(w, f"{outcome.detail}が、待つ間にキューへ現れなかった")
    elif outcome.kind != github_merge.MERGE_QUEUE_PENDING:
        return w.finish(outcome)
    _bind(w, entry_at)
    void = merge_approval.bound_void(w.hub.comments(w.pull.number), w.viewer, w.hub.trusts, w.bound)
    if void is not None:
        got = merge_approval.dequeue_recorded(w.hub, w.pull.number, w.bound.approval, "追加の後に承認が有効でなくなった", entry_at)
        return stale(w, void_detail(w.pull.number, w.bound.approval, void), got.dequeued.result)
    return await_queue(w, entry_at, deadline is not None, deadline)


def _read_pair(w: Waiting) -> release_config.ConfigPair:
    """待っている PR `w.pull` の設定の組を読む。"""
    return release_config.read_pair_of(w.hub, w.pull)


def _appeared(w: Waiting) -> Optional[str]:
    """同じ承認の別のコマンドの追加で、PR がキューに現れるまで待つ。現れたらその項目の追加時刻。"""
    until = clock() + float(limits.value(RETRY, "binding_seconds"))
    pair, done = poll(lambda: _read_pair(w), lambda p: p.pull.in_queue or p.pull.merged, until, clock, sleep)
    return pair.pull.enqueued_at if done and pair.pull.in_queue else None


def await_queue(w: Waiting, entry_at: Optional[str], requeued: bool, deadline: Optional[float] = None) -> dict:
    """PR がキューを出るまで、マージ先の設定の oid と PR の状態を読む（設計の「キューへ追加した後の照らし合わせ」）。"""
    started = epoch_of(entry_at)
    until = deadline if deadline is not None else (started if started is not None else clock()) + w.budget

    def settled(p: release_config.ConfigPair) -> bool:
        return p.pull.merged or not p.pull.in_queue or p.base.oid != w.bound.config or p.pull.enqueued_at != entry_at

    try:
        pair, done = poll(lambda: _read_pair(w), settled, until, clock, sleep)
    except release_config.PairMoved as exc:
        got = release_hold(w.hub, w.pull, w.bound.approval, Held(entry_at, w.bound.config), "PR が動いた")
        return stale(w, f"{exc}（{_REMAKE}）", got)
    if pair.pull.merged:
        detail = f"#{w.pull.number} がマージキューでマージされた"
        return result.result(TOOL, result.OK, detail, items=pr_items(w.pull.number), metrics={"merge": "merged"})
    if pair.base.oid != w.bound.config:
        got = release_hold(w.hub, w.pull, w.bound.approval, Held(pair.pull.enqueued_at, pair.base.oid), "マージ先の設定が変わった")
        detail = f"#{w.pull.number} のマージ先の設定がキューで待つ間に承認したバージョンから {config_version(pair.base.oid)} へ変わった（{_REMAKE}）"
        return stale(w, detail, got)
    if not done:
        return _expired(w, entry_at)
    return _left(w, entry_at, requeued, until)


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
    left = len(merge_approval.valid_enqueues(records, w.bound.approval)) < 1 + requeue_limit()
    again = dequeue in (github_merge.REMOVED, github_merge.NOT_QUEUED) and left
    detail = f"#{w.pull.number} のキューの検査が期限までに終わらなかった（承認は有効。キューの結果: {dequeue or '外していない'}）"
    if dequeue == github_merge.DEQUEUE_FAILED:
        detail += "。PR はキューに残っている。キューの画面で PR を外すかを確かめる"
    elif not left:
        detail += "。再投入の上限に当たった"
    return _pending(w, detail, dequeue, again)


def _left(w: Waiting, entry_at: Optional[str], requeued: bool, until: float) -> dict:
    """PR がマージされずにキューを出た。ほかのコマンドが自分の項目を外した記録があれば 1 回だけ入れ直す。"""
    seen, records = _queue_records(w)
    removed, pending = merge_approval.removed_by_other(records, entry_at, w.bound.approval)
    if not removed and pending:
        sleep(check_wait_interval())
        seen, records = _queue_records(w)
        removed, pending = merge_approval.removed_by_other(records, entry_at, w.bound.approval)
    if removed and not requeued and merge_approval.bound_void(seen, w.viewer, w.hub.trusts, w.bound) is None:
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
    # まとめの PR の版数は、キューへ入れた主体によらず確かめる（`release-steps merge` の `Lander` は承認との結び付けを記録せず、
    # 結び付けの無い項目は下の `_unbound` で照らさずに通るため。PR 5197 の r1-2）
    handles = functools.partial(_handles_bundles, group)
    drift = bundle_refusal(hub, group.pull.head_ref, args.group_head, handles) or grouping_refusal(group)
    if drift is not None:
        return _fail(number, drift)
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


def _server() -> str:
    """GitHub のサーバーの URL（Actions が `GITHUB_SERVER_URL` で渡す。無ければ取得元を決められない）。"""
    server = os.environ.get("GITHUB_SERVER_URL", "").rstrip("/")
    if not server:
        raise GitHubError("GITHUB_SERVER_URL が無く、キューのグループのコミットの取得元を決められない")
    return server


def _group_source(repo: str) -> str:
    """キューのグループのコミットを取得する元（`--repo` のリポジトリ。テストが差し替える）。"""
    return f"{_server()}/{repo}.git"


def _group_auth() -> tuple[Mapping[str, str], tuple[str, ...]]:
    """グループのコミットを取得する git（`fetch` の 1 回だけ）に渡す環境変数と、結果の文から伏せる値（`GH_TOKEN` とその変換値）。

    認証はワークフローがすでに渡している `GH_TOKEN` を、引数でなく環境変数で渡す。Git のトレースが認証のヘッダーを出さないよう、
    呼び手の環境によらず伏せ（`GIT_TRACE_REDACT`）、Trace2 は止める。"""
    raw = github_mod.token()
    credential = base64.b64encode(f"x-access-token:{raw}".encode()).decode()
    header = f"Authorization: basic {credential}"
    env = {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": f"http.{_server()}/.extraheader",
        "GIT_CONFIG_VALUE_0": header,
        "GIT_TRACE_REDACT": "1",
        # Trace2 は環境変数の記録（`GIT_TRACE2_ENV_VARS`・全体の設定の `trace2.envVars`）で認証の値を書き出し、伏せ字は効かない。
        # 出力先は呼び手の外にあり標準エラーの置換も届かないので、全体の設定があっても取得の 1 回では Trace2 を止める（PR 5197 の r6-2）
        "GIT_TRACE2": "0",
        "GIT_TRACE2_EVENT": "0",
        "GIT_TRACE2_PERF": "0",
        "GIT_TRACE2_ENV_VARS": "",
    }
    return env, (header, credential, raw)


def _fetch_group(scratch: Mapping[str, str], cwd: Path, source: str, group_head: str) -> None:
    """一時のリポジトリ（環境変数 `scratch`）へ、グループのコミット `group_head` を深さ 2 で取得する。認証は取得のこの 1 回だけに渡し、
    失敗の文（Git の標準エラーとトレース）から認証の値を伏せてから `GitError` にする。"""
    auth, secrets = _group_auth()
    args = ["fetch", "--quiet", "--depth=2", "--", source, group_head]
    done = git_mod.run_git(args, cwd, env={**scratch, **auth})
    if done.returncode != 0:
        detail = done.stderr.strip()
        for secret in sorted(filter(None, secrets), key=len, reverse=True):
            detail = detail.replace(secret, "***")
        raise git_mod.GitError(git_mod.mask_urls(f"git fetch が失敗（終了コード {done.returncode}）: {detail}"))


def _scratch_env(git_dir: Path) -> dict[str, str]:
    """一時のリポジトリ `git_dir` だけを読み書きする git の環境変数（取得の認証は含めない。`_fetch_group` が取得の 1 回だけに渡す）。

    呼び手の `GIT_DIR`・`GIT_OBJECT_DIRECTORY` などを引き継ぐと、`git init` と浅い取得が利用者のリポジトリの取得の情報と浅い履歴の
    境界を書き換えるので、Git ディレクトリ・オブジェクト・浅い履歴のファイルの保存先をすべてここに固定する（PR 5197 の r1-13）。"""
    return {
        "GIT_DIR": str(git_dir),
        "GIT_COMMON_DIR": str(git_dir),
        "GIT_OBJECT_DIRECTORY": str(git_dir / "objects"),
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": "",
        "GIT_INDEX_FILE": str(git_dir / "index"),
        "GIT_SHALLOW_FILE": str(git_dir / "shallow"),
        "GIT_WORK_TREE": str(git_dir.parent),
        "GIT_NO_REPLACE_OBJECTS": "1",
    }


def bundle_refusal(hub: GitHub, head_ref: str, group_head: str, handles: Callable[[], bool] = lambda: True) -> Optional[str]:
    """まとめの PR（#5119）のグループが、本番ブランチの版数を変えるなら、失敗の理由の文（変えない・まとめの PR でなければ None）。

    グループのコミットは GitHub が本番ブランチへそのまま進めるコミットなので、そのコミットとその第 1 親を、`tagging.bundle_drift` で
    比べる。第 1 親は同じグループの先の項目を含むので、`merge_group.base_sha` とは比べない。今のマージ先のブランチを読み直さないので、
    同じ項目を検査し直しても同じ結果になり、GitHub への照会も増えない（PR 5197 の r1-10・r1-11）。

    まとめの PR かは 2 つの設定で決める。マージ先（`merge_group.base_sha`）と PR の HEAD のどちらの設定もまとめの PR を扱わなければ
    （`handles()` が偽。読めなければ確かめられないとして失敗にする）、まとめの書式の名前のブランチも通常の PR なので、何も取得せずに
    通す（まとめの機能を使わないプロジェクトの通常の PR を、名前だけで拒まない）。どちらかが扱うなら、ブランチ名がまとめの書式の項目は
    必ず確かめる。PR の HEAD は組み立てた時の本番ブランチの先頭を含むので、その設定が組み立ての時の分類を PR と HEAD に結び付ける。
    設定の変更が先に本番へ入って GitHub がグループを作り直し、マージ先の設定がまとめの PR を扱わなくなっても、確かめを省かない
    （PR 5197 の r6-4）。第 1 親の設定がまとめの PR の対象外（`route_decide.is_bundle_pull` が偽）なら、版数の確かめを省いて通さずに
    拒む（同じグループの先の項目が設定を変えた場合。`Lander` もこの設定ではまとめの書式の PR を入れない）。第 1 親の設定は git の
    1 回の起動で読み、`bundle_drift` へ渡して読み直さない。確かめられなければ失敗にする。一時のリポジトリはこの関数が作った場所だけを消す。"""
    if names_decide.bundle_numbers(head_ref) is None:
        return None
    try:
        if not handles():
            return None
        with tempfile.TemporaryDirectory(prefix="ndf-queue-check-") as tmp:
            env = _scratch_env(Path(tmp) / "repo.git")
            repo_git = git_mod.Git(Path(tmp), functools.partial(git_mod.run_git, env=env), env)
            repo_git.run("init", "--quiet")
            _fetch_group(env, Path(tmp), _group_source(hub.repo), group_head)
            base = f"{group_head}^1"
            parent = branch_strategy.load_at_commit(repo_git, base)
            if not route_decide.is_bundle_pull(parent, head_ref):
                why = route_decide.bundle_pull_unsupported(parent)
                return f"まとめの PR の書式の項目が、グループのマージ先の設定ではまとめの PR の対象外（{why}）。組み立て直す"
            drift = tagging.bundle_drift(repo_git, hub.repo, base, group_head, parent)
    except (
        ValueError,
        GitHubError,
        git_mod.GitError,
        branch_strategy.StrategyError,
        store_mod.StoreError,
        plugins_mod.PluginsError,
    ) as exc:
        return f"まとめの PR が版数を変えないことを確かめられない: {exc}"
    if drift:
        return f"まとめの PR のグループのコミットが版数を変えている（{tagging.drift_text(drift)}）。版数の変更はスプリントの PR から外し、組み立て直す"
    return None


def grouping_refusal(group: release_config.QueueGroup) -> Optional[str]:
    """キューのグループの方式が `ALLGREEN` でないのに、この項目か先に並ぶ項目がまとめの PR（#5119）なら、失敗の理由の文。

    `HEADGREEN` は末尾の項目のチェックだけでグループを入れるので、版数の確かめに落ちたまとめの PR も、後ろの項目のチェックが
    通れば一緒に本番へ入る。`Lander` は入れる前に方式を確かめるが、GitHub から人がキューへ入れた項目はそこを通らないので、
    キューの検査で、先に並ぶまとめの PR があれば後ろの項目も通さない（PR 5197 の r3-3・r4-2）。方式と並びと、先に並ぶ項目の
    HEAD の設定は `read_queue_group` の同じ照会で読み、GitHub への要求を増やさない。

    まとめの PR かは、ブランチ名だけでなく設定で決める（`route_decide.is_bundle_pull` と同じ規則）。この項目は、マージ先
    （`merge_group.base_sha`）とこの PR の HEAD の設定のどちらかが扱えば（`_handles_bundles`）まとめの PR とする（PR 5197 の
    r5-2・r6-4）。先に並ぶまとめの書式の項目は、その 2 つの設定に加えて、その項目自身の PR の HEAD の設定でも分類する。マージ先で
    まとめの機能を無効にした後も、先の項目の HEAD の設定が扱うなら、その項目は検査でまとめの PR として扱われ、版数の確かめに
    落ちうるためである。先の項目の設定を読めず分類できなければ、通さない（PR 5197 の r7-2）。マージ先かこの PR の HEAD の
    設定がまとめの PR を扱い、先に並ぶ項目を確定できなければ（`QueueGroup.ahead` が None）、通さない（PR 5197 の r5-1・r7-3）。
    マージ先かこの PR の HEAD の設定を読めなければ、扱うかを決められないので通さない。"""
    if group.grouping == merge_method.ALLGREEN:
        return None
    shown = group.grouping or "読めない"
    try:
        handles = _handles_bundles(group)
    except (ValueError, branch_strategy.StrategyError) as exc:
        return f"merge queue のグループの方式が {merge_method.ALLGREEN} でない（{shown}）のに、マージ先か PR の HEAD の設定を読めず、まとめの PR を扱うか決められない（{exc}）"
    if group.ahead is None:
        if not handles:
            return None
        return (
            f"merge queue のグループの方式が {merge_method.ALLGREEN} でない（{shown}）のに、先に並ぶ項目を確定できない。"
            f"先にまとめの PR があると、末尾の項目のチェックだけで一緒に入るので通さない。{merge_method.ALLGREEN} にする"
        )
    named = [item for item in group.ahead if names_decide.bundle_numbers(item.head_ref) is not None]
    unknown = [] if handles else [item.head_ref for item in named if _ahead_handles(item) is None]
    if unknown:
        return (
            f"merge queue のグループの方式が {merge_method.ALLGREEN} でない（{shown}）のに、先に並ぶまとめの書式の項目（{', '.join(unknown)}）の"
            f" PR の HEAD の設定を読めず、まとめの PR か決められない。{merge_method.ALLGREEN} にする"
        )
    bundles = [item.head_ref for item in named if handles or _ahead_handles(item)]
    if handles and names_decide.bundle_numbers(group.pull.head_ref) is not None:
        bundles.append(group.pull.head_ref)
    if not bundles:
        return None
    return (
        f"merge queue のグループの方式が {merge_method.ALLGREEN} でない（{shown}）のに、まとめの PR（{', '.join(bundles)}）が並んでいる。"
        f"末尾の項目のチェックだけで先のまとめの PR も入るので通さない。{merge_method.ALLGREEN} にする"
    )


def _ahead_handles(item: release_config.QueueAhead) -> Optional[bool]:
    """先に並ぶ項目 `item` の PR の HEAD の設定が、まとめの PR を扱うか（読めない・検査に通らなければ None。PR 5197 の r7-2）。"""
    if not item.known:
        return None
    try:
        return _text_handles_bundles(item.text)
    except (ValueError, branch_strategy.StrategyError):  # noqa: NDF401 利用者の入力: 読めない設定は分類できないとして None を返し、呼び手は後の項目を通さない
        return None


def _handles_bundles(group: release_config.QueueGroup) -> bool:
    """マージ先（`merge_group.base_sha`）か PR の HEAD の設定が、まとめの PR を扱うか（`_text_handles_bundles`。PR 5197 の r6-4）。

    設定の blob があるのに本文を読めなかった応答（`*_oid` があって `*_text` が None）は、ファイルが無いのと分けて `ValueError` に
    する。本文を読めないまま扱わないと決めると、まとめの PR の版数を確かめずに通すためである（PR 5197 の r6-5）。"""
    sides = (("マージ先", group.base_oid, group.base_text), ("PR の HEAD", group.head_oid, group.head_text))
    for side, oid, text in sides:
        if oid is not None and text is None:
            raise ValueError(f"{side}の {production_merge.PROJECT_FILE} の本文を読めない（blob {oid}）")
    return any(_text_handles_bundles(text) for _, _, text in sides)


def _text_handles_bundles(text: Optional[str]) -> bool:
    """`.ndf/project.json` の本文 `text` の設定が、まとめの PR を扱うか（`route_decide.bundle_pull_unsupported`）。

    ファイルか `branch_strategy` のセクションが無ければ扱わない。本文が JSON でなければ `ValueError`、セクションが検査に通らなければ
    `branch_strategy.StrategyError`。"""
    project = json.loads(text) if text is not None else None
    if not isinstance(project, dict) or project.get(identity.BRANCH_STRATEGY_SECTION) is None:
        return False
    return route_decide.bundle_pull_unsupported(branch_strategy.of_project(project)) is None


def _unbound(hub: GitHub, number: int, head: str, seen: Sequence[Authored]) -> dict:
    """結び付けの無い項目: 最新の提示が `ndf ci merge` の主体を固定していれば照らす経路の項目なので失敗、ほかは照らさずに通す。"""
    shown = [p for i, c in enumerate(seen) if not c.edited and hub.trusts(c) and (p := release_approval.request_in(c, i)) is not None]
    latest = release_approval.latest_presentation(shown, head)
    if latest is not None and latest.fixed is not None and latest.fixed.merger == _MERGER:
        return _fail(number, "ndf ci merge が担う提示への項目なのに、承認との結び付けの記録が無い")
    return result.result(TOOL, result.OK, f"#{number} は提示に結び付いたマージの項目でないので照らさない", items=pr_items(number))
