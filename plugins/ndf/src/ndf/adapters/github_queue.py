"""マージキューと参照の書き込み、キューの検査の構成を確かめる読み取り（`ndf.adapters.github.GitHub` から分けた。#4795）。

- `dequeue`: 外す前の照会で、マージ済み・キューに無い・項目が入れ替わったを見分け、外した結果（`github_merge.Dequeued`）を返す。
  外す変更が失敗したら照会を 1 回だけ打ち直し、その間にキューがマージを終えていれば `merged` を返す
- `enqueue_only`: REST のマージを送らずにキューへの追加だけを送る（提示に結び付いたマージ。キューの無いマージ先は `refused`）
- `enqueue`・`put_in_queue`: キューへの追加と、その送信
- `send_guarded`・`send_guard`: マージ先を決めた書き込み（`merge_onto` の REST のマージとキューへの追加）の送信。書き込みの
  順番を取った後・送る直前に PR を照らし、結果の分からない失敗は今の状態（`merged_onto`・`queued_onto`）を確かめてから送り直す
- `actions_app_id`・`rule_workflow_text`: キューの検査を照らせる構成か（`merge_method.queue_checkable`）を決める読み取り
- `contents_text`: ある時点のファイルの本文を内容の API で読む（版数の確かめと Latest の書式の解決が共有する）
- `entries_selection`・`read_page`: merge queue の項目を 1 ページ読む選択と、読み切れたかの解釈（版上げの衝突の確かめとキューの検査が共有する）
- `merged_basis`・`pre_merge_commit`・`config_oid_at`: マージ済みの PR を適用する前のマージ先のコミット（PR のマージ先・マージの時刻と
  同じ照会で読む。#4990）と、そのコミットの設定のバージョンの読み取り（マージ後の突き合わせ。#5099）

`GitHub` の口（`dequeue`・`in_merge_queue`・`update_ref`）はここを呼ぶ。`github` を最上位で読まない
（`github` がこのモジュールを読むので、輪を作らない）。
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, NamedTuple, Optional, Protocol, TypeVar
from urllib.parse import quote, urlsplit

from ndf.adapters import github_merge, github_pulls
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.github_merge import Dequeued, MergeExpect, MergeOutcome
from ndf.adapters.github_pulls import (
    PER_PAGE,
    Pull,
    filled_text,
    merged_at_of,
    pin_pull_of,
    previous_name,
    repository_of,
    target_of,
    text_of,
)


class GitHub(Protocol):
    """ここが使う `ndf.adapters.github.GitHub` の口（`github` を読まずに型を書く）。"""

    api: Any
    repo: str

    def repository(self, query: str, variables: Optional[dict[str, Any]] = None) -> dict[str, Any]: ...
    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]: ...
    def pull(self, number: int, timeout: Optional[float] = None) -> Pull: ...
    def rest(self, method: str, path: str, payload: Any = None, params: Optional[dict] = None) -> Any: ...
    def branch_file_with(self, base: str, path: str, selections: dict[str, str]) -> tuple[Any, dict[str, Any], list[Any]]: ...
    def sending_once(self, before_send: Callable[[], None]) -> Any: ...
    def _queue_state(self, pull: Pull, expect: Optional[MergeExpect]) -> tuple[dict[str, Any], int]: ...
    def _verify_before_send(self, number: int, repo: dict[str, Any], versions: int, expect: MergeExpect) -> Optional[MergeOutcome]: ...
    def _enqueue(
        self,
        pull: Pull,
        method: Optional[str],
        jump: bool = False,
        expect: Optional[MergeExpect] = None,
        onto: Optional[Destination] = None,
    ) -> Optional[MergeOutcome]: ...


# merge queue の entries の 1 ページの件数（GitHub の上限）。版上げの衝突の確かめ（`merge_queue.heads`）とキューの検査
# （`release_config.read_queue_group`）が同じ規則で読む（PR 5197 の r5-9）
QUEUE_ENTRIES_PER_PAGE = 100


def entries_selection(nodes: str, after: str = "$after") -> str:
    """`mergeQueue` の中で `entries` を 1 ページ読む選択（`nodes` は項目ごとに読むフィールド。`read_page` が解釈する `pageInfo` を含む）。"""
    return f"entries(first: {QUEUE_ENTRIES_PER_PAGE}, after: {after}) {{ pageInfo {{ hasNextPage endCursor }} nodes {{ {nodes} }} }}"


def read_page(entries: Any) -> tuple[list[dict], Optional[str]]:
    """`entries_selection` の応答の 1 ページの項目と、次のページの位置（最後のページなら None）。形が違えば `GitHubError`。"""
    if not isinstance(entries, dict):
        raise GitHubError("merge queue の項目の応答の形が違う")
    nodes, page = entries.get("nodes"), entries.get("pageInfo")
    if not isinstance(nodes, list) or not isinstance(page, dict) or not all(isinstance(n, dict) for n in nodes):
        raise GitHubError("merge queue の項目の応答の形が違う")
    if not page.get("hasNextPage"):
        return nodes, None
    after = page.get("endCursor")
    if not isinstance(after, str):
        raise GitHubError("merge queue の次のページの位置を読めない")
    return nodes, after


# github.com の API のホスト名と、そこでの GitHub Actions のアプリの ID（GitHub Enterprise Server では `GET /apps/github-actions` で読む）
GITHUB_COM_API = "api.github.com"
GITHUB_COM_ACTIONS_APP = 15368


# 権限の不足を表す GraphQL の誤りの種類と、一時的な失敗を表す GraphQL の誤りの文（小文字で比べる）
PERMISSION_TYPES = ("FORBIDDEN", "INSUFFICIENT_SCOPES")
TRANSIENT_PHRASES = ("something went wrong while executing your query",)


def failure_kind(exc: GitHubError) -> str:
    """GitHub の失敗の種類（`github_merge.TRANSIENT` など）。打ち直せば通りうる失敗（上限の 403 も）を先に見分ける。"""
    if exc.recoverable:
        return github_merge.TRANSIENT
    if exc.status in (401, 403) or any(t in PERMISSION_TYPES for t in exc.types):
        return github_merge.PERMISSION
    text = str(exc).lower()
    return github_merge.TRANSIENT if any(p in text for p in TRANSIENT_PHRASES) else github_merge.OTHER_CAUSE


def _failed(exc: GitHubError) -> Dequeued:
    return Dequeued(github_merge.DEQUEUE_FAILED, cause=failure_kind(exc), retry_after=exc.retry_after)


def _queue_node(hub: GitHub, number: int) -> Any:
    return hub.repository(github_merge.IN_MERGE_QUEUE_QUERY, {"number": int(number)}).get("pullRequest")


def leave(hub: GitHub, node_id: Any) -> Optional[str]:
    """ノード ID `node_id` の PR をキューから外す変更を打ち、実際に外れた項目の追加時刻（応答に無ければ None）を返す。"""
    data = hub.graphql(github_merge.DEQUEUE_MUTATION, {"id": node_id})
    return github_merge.entry_of(data.get("dequeuePullRequest"))


def verified_or_leave(
    hub: GitHub, exc: GitHubError, count: int, release: Optional[Callable[[Optional[str]], Any]] = None
) -> dict[str, Any]:
    """確かめの照会の誤り `exc` のうち、並べた `count` 件のバージョンの本文だけが読めなかった応答（`github_merge.partial_repo`）。
    使えなければ、PR がキューにあると分かれば外してから（`leave_unverified`）`exc` を送出する（呼び手の `except` の中で呼ぶ）。
    `release`（`MergeExpect.release`）は `leave_unverified` へ渡す。"""
    repo = github_merge.partial_repo(exc, [github_merge.version_alias(i) for i in range(count)], ("pullRequest",))
    if repo is None:
        leave_unverified(hub, exc, release)
        raise exc
    return repo


def leave_unverified(hub: GitHub, exc: GitHubError, release: Optional[Callable[[Optional[str]], Any]] = None) -> None:
    """確かめの照会が失敗して送らないとき、同じ部分応答で PR がキューにあると分かれば外し、外した結果を `exc` の文面に足す（#5133）。

    今の設定を読めず承認の要否を確かめられないので、キューの項目も残さない（止めた PR をキューがマージしない）。
    `release`（NDF だけで照らす経路）があれば、PR の ID で外さずに、部分応答で読めた項目の追加時刻を渡してそれを呼ぶ
    （別の実行が別の有効な承認で入れた項目を外さない。承認と追加時刻は呼び手が確かめ、外した結果も呼び手が利用者へ伝える。
    `release_stopped` と同じ。#5099）。"""
    repo = github_pulls.partial_repository(exc)
    node = repo.get("pullRequest") if repo is not None else None
    if not github_merge.queued_node(node):
        return
    if release is not None:
        # 外せたか・外せなかったかは `release` の結果で呼び手が伝える（追加時刻を読めなければ外す操作を試さない）
        release(github_merge.entry_of(node))
        exc.args = (f"{exc}（送信の直前の確かめを読めなかったので送らない）", *exc.args[1:])
        return
    try:
        leave(hub, node["id"])
        note = "キューにあった PR を外した"
    except GitHubError as failed:  # 外せなかったことを元の失敗の文面に添えて報告する
        note = f"キューにあった PR を外せなかった（{failed}）"
    exc.args = (f"{exc}（送信の直前の確かめを読めなかったので送らない。{note}）", *exc.args[1:])


def release_stopped(
    hub: GitHub, number: int, node: dict[str, Any], stop: MergeOutcome, release: Optional[Callable[[Optional[str]], Any]] = None
) -> None:
    """止めた送信の、キューにある項目の扱い（#5133）。`release`（`MergeExpect.release`。NDF だけで照らす経路）があれば、PR の ID で
    外さずに、確かめの照会で読んだ項目の追加時刻を渡してそれを呼ぶ（別の承認で入った項目を外さない。承認と追加時刻は呼び手が確かめる。#5099）。

    無く `stop.keep_queue` も無ければ、読み直しの要求を足さずにノード ID で外す。`stop.keep_queue` があれば、項目の追加時刻を渡して
    承認を確かめ、残してよければ外さない。外すときは、承認を読む間に入れ直された項目を外さないよう、追加時刻を照らして外す（`dequeue` の `entry_at`）。"""
    if release is not None:
        release(github_merge.entry_of(node))
        return
    if stop.keep_queue is None:
        leave(hub, node["id"])
        return
    entry_at = github_merge.entry_of(node)
    if not stop.keep_queue(entry_at):
        dequeue(hub, number, entry_at)


def in_queue(hub: GitHub, number: int) -> bool:
    """PR `number` が今キューに入っているか（キューが外したら偽）。"""
    return github_merge.dequeue_decision(_queue_node(hub, number), None) is None


def queued_pull(hub: GitHub, number: int) -> Optional[tuple[Pull, bool]]:
    """PR `number`（HEAD を読む項目だけ）と、キューに入っているかを、GraphQL の 1 回の照会の同じ応答から読む。PR が無ければ None。
    キューに入っているかを読めなければ `GitHubError`。"""
    node = hub.repository(github_merge.QUEUED_PULL_QUERY, {"number": int(number)}).get("pullRequest")
    if node is None:
        return None
    queued = github_merge.queued_of(node)
    if queued is None:
        raise GitHubError(f"PR #{number} がマージキューにあるかを読めない（応答に項目が無い）")
    return pin_pull_of(node), queued


def dequeue(hub: GitHub, number: int, entry_at: Optional[str] = None, keep: Optional[Callable[[str, str], bool]] = None) -> Dequeued:
    """PR `number` をキューから外す。`entry_at` を渡したら、照会で読んだ今の項目の追加時刻が同じときだけ外す（`entry_changed`）。
    `keep` を渡したら、同じ照会で読んだ今のマージ先と HEAD を渡し、真なら外さない（`superseded`）。

    照会と外す変更の間にほかの要求を挟まない。照会の失敗・値の欠けは `failed`（キューに無いと扱わない）。"""
    try:
        node = _queue_node(hub, number)
    except GitHubError as exc:  # 照会できなければキューに残りうるので失敗として返す
        return _failed(exc)
    early = github_merge.dequeue_decision(node, entry_at)
    if early is not None:
        return early
    if keep is not None and keep(*target_of(node)):
        return Dequeued(github_merge.SUPERSEDED)
    try:
        return Dequeued(github_merge.REMOVED, None, leave(hub, node["id"]))
    except GitHubError as exc:  # 外す変更の失敗は、照会を 1 回だけ打ち直して見分ける
        return _after_failed_leave(hub, number, _failed(exc))


def _after_failed_leave(hub: GitHub, number: int, failed: Dequeued) -> Dequeued:
    """外す変更が失敗した後の照会の打ち直し。その間にキューがマージを終えていれば `merged`、ほかは `failed`（外す変更の
    失敗の結果）。"""
    try:
        again = _queue_node(hub, number)
    except GitHubError:  # 打ち直しも読めなければキューに残りうるので失敗として返す
        return failed
    merged = github_merge.dequeue_decision(again, None)
    return merged if merged is not None and merged.result == github_merge.DEQUEUE_MERGED else failed


def enqueue_only(
    hub: GitHub, pull: Pull, method: Optional[str], jump: bool, expect: Optional[MergeExpect], onto: Optional[Destination] = None
) -> MergeOutcome:
    """REST のマージを送らずにキューへの追加だけを送る（`enqueue`）。マージ先にキューが無ければ `refused`。"""
    queued = hub._enqueue(pull, method, jump, expect, onto)
    if queued is not None:
        return queued
    return MergeOutcome(False, "refused", f"#{pull.number} のマージ先 {pull.base_ref} に merge queue が無い", pull.head_sha)


class Destination(NamedTuple):
    """決めた書き込みの送り先。`base` はマージ先、`recheck` は書き込みを送り直す前に今の設定と承認を照らす
    （`send_guarded`）。`check` があれば、試行ごとに `send_guard` の代わりに `check(送り直さない接続)` を、順番を取った後・
    送る直前に呼ぶ（承認に結び付いた通常のマージの保護の確かめ。#4990）。"""

    base: str
    recheck: Optional[Recheck] = None
    check: Optional[Callable[[Any], Callable[[], None]]] = None


def enqueue(
    hub: GitHub, pull: Pull, method: Optional[str], jump: bool, expect: Optional[MergeExpect], onto: Optional[Destination]
) -> Optional[MergeOutcome]:
    """基底がマージキューを持てば PR を HEAD のままキューへ入れ、待ち（`ci_pending`）を返す。持たなければ None（`GitHub._enqueue`）。

    既にキューにあれば入れ直さず、その項目の追加時刻を `queued_before` を立てて返す（この要求が入れた項目と分ける）。
    `method`（方式を必須とする呼び手だけが渡す）を指定したときは、キューのマージの方式が同じでなければ（読めないときも）入れずに断る。
    `jump` は先頭へ入れる（版上げの PR。#3672 の決定 18）。`expect` があれば、キューの状態の問い合わせで照らしてから入れる。
    `onto`（`merge_onto` の決めた送り先）があれば、問い合わせで読んだマージ先と照らし、入れるときは書き込みの順番を取った後・
    送る直前にも照らし、結果の分からない追加を送り直す前に今の設定と承認を照らす（`put_in_queue`）。結果の分からない追加の後の
    照会で見つけた項目は、投入元が分からないので `queued_before` を立てて返す。"""
    expect_base = onto.base if onto is not None else None
    repo, versions = hub._queue_state(pull, expect)
    node = repo["pullRequest"]
    if not isinstance(node, dict) or not node["isMergeQueueEnabled"]:
        return None
    stop = hub._verify_before_send(pull.number, repo, versions, expect) if expect is not None else None
    now_base = target_of(node)[0]
    if stop is None and expect_base is not None and now_base != expect_base:
        detail = f"#{pull.number} のマージ先がキューへ入れる前に {expect_base} から {now_base} へ変わった。入れずに止める"
        stop = MergeOutcome(False, "refused", detail, pull.head_sha)
    if stop is None and method is not None:
        stop = github_merge.queue_method_refusal(pull, method, github_merge.queue_merge_method(repo.get("mergeQueue")))
    before = github_merge.queued_in(node)
    entry_at = github_merge.entry_of(node)
    if stop is None and not before:
        stop = expect.before_enqueue() if expect is not None and expect.before_enqueue is not None else None
        if stop is None:
            stop, entry_at, before = put_in_queue(hub, pull, node["id"], jump, expect, onto)
    if stop is not None:
        return stop
    detail = f"#{pull.number} をマージキューへ入れた（マージキューの待ち）"
    return MergeOutcome(False, github_merge.MERGE_QUEUE_PENDING, detail, pull.head_sha, entry_at=entry_at, queued_before=before)


# 結果の分からない書き込み（5xx・届かない）か、送る直前の照らし合わせの読み取りの不達・5xx の後に送り直す回数の上限と、
# n 回目の送り直しの前に待つ秒（n の 2 乗）。共通の再試行（githubkit の 5xx の再試行。3 回まで）と同じ。上限は送り直さない
SEND_TRIES = 4


def pause(seconds: float) -> None:
    """送り直しの前に待つ（テストが差し替える）。"""
    time.sleep(seconds)


class GuardUnread(Exception):
    """送る直前の照らし合わせ（`send_guard`）で PR を読めなかった。`error` はその失敗。書き込みの順番の中で送り直さずに投げ、
    順番を放してから `send_guarded` が取り直す（照らし合わせの再試行の間、ほかの書き込みを止めない）。"""

    def __init__(self, error: GitHubError) -> None:
        super().__init__(str(error))
        self.error = error


def send_guard(reader: GitHub, number: int, base: str, expect_head: str) -> Callable[[], None]:
    """書き込みの順番を取った後・送る直前に PR を読み直し、送らずに返す結果（マージ済み・HEAD かマージ先 `base` の食い違い。
    `github_merge.preflight`）があれば `github_merge.NotSent` を投げる（`sending_once` の `before_send`）。`reader` は送り直さない
    接続で、PR を読めなければ `GuardUnread` を投げる（順番を放してから取り直す）。順番の中で読むのは PR の 1 回だけである（同じ
    マシンのほかの書き込みを、照らし合わせの読み取りの間だけ待たせる）。"""

    def check() -> None:
        try:
            now = reader.pull(number)
        except GitHubError as exc:
            raise GuardUnread(exc) from None
        early = github_merge.preflight(now, number, expect_head, base)
        if early is not None:
            raise github_merge.NotSent(early)

    return check


def _recheck_before_turn(reader: GitHub, recheck: Recheck) -> None:
    """送り直す前に、送り直さない接続 `reader` で今の設定と承認を照らす（書き込みの順番を取る前。照らす読み取りの間、ほかの
    書き込みを待たせない）。止める結果があれば `github_merge.NotSent`、読めなければ `GuardUnread`（`send_guarded` が取り直す）。
    照らした後のマージ先と HEAD の変化は、続けて順番を取った後の `send_guard` が PR を読み直して照らす。"""
    try:
        early = recheck(reader)
    except GitHubError as exc:
        raise GuardUnread(exc) from None
    if early is not None:
        raise github_merge.NotSent(early)


def unsure_failure(exc: GitHubError) -> bool:
    """結果の分からない失敗（5xx・届かない）で、送り直してよいか。上限（一次・二次）は GitHub が要求を処理しておらず、回復の時刻まで通らないので
    送り直さずに呼び手へ返す（回復までの秒は `retry_after`）。"""
    return exc.quota is None and exc.retry_after is None and (exc.unreached or exc.status >= 500)


T = TypeVar("T")
# 結果の分からない書き込みを送り直す前に、渡した送り直さない接続で今の設定と承認を照らす（送らずに返す結果があれば、それを返す。
# `release-steps merge`）
Recheck = Callable[["GitHub"], Optional[MergeOutcome]]


def send_guarded(
    hub: GitHub, number: int, dest: Destination, expect_head: str, send: Callable[[GitHub], T], settled: Callable[[], Optional[T]]
) -> T:
    """マージ先を `dest.base`・HEAD を `expect_head` に決めた書き込みを `send`（渡した GitHub で要求を 1 回だけ打つ）で送る。

    送る直前の照らし合わせ（`send_guard`）は、書き込みの順番を取った後に送り直さない接続で PR を 1 回だけ読む。読めない不達・5xx は、
    順番を放してから取り直す。送った要求の結果が分からない失敗（`unsure_failure`）は、順番の外で `settled` で今の状態を読み、受理されて
    いればその値を返す。受理されていなければ（None）、照らし合わせから送り直す。送り直すのは `SEND_TRIES` 回まで。上限とほかの
    失敗は送り直さずに投げる（上限は回復までの秒を持つ）。`dest.recheck` があれば、2 回目からの試行（最初の照らし合わせが読めなかった
    後も、結果の分からない送信の後も。待つ間に承認が撤回されうる）は、順番を取る前に今の設定と承認を照らす（`_recheck_before_turn`）。その後の
    マージ先と HEAD の変化は、順番を取った後の `send_guard` の読み直しが照らす。"""
    reader = hub.sending_once(lambda: None)
    failure: Optional[GitHubError] = None
    for attempt in range(SEND_TRIES):
        if attempt:
            pause(float(attempt**2))
        try:
            if attempt and dest.recheck is not None:
                _recheck_before_turn(reader, dest.recheck)
            check = dest.check(reader) if dest.check is not None else send_guard(reader, number, dest.base, expect_head)
            return send(hub.sending_once(check))
        except GuardUnread as unread:
            if not unsure_failure(unread.error):
                raise unread.error from None
            failure = unread.error
        except GitHubError as exc:
            if not unsure_failure(exc):
                raise
            failure = exc
            got = settled()
            if got is not None:
                return got
    assert failure is not None
    raise failure


def merged_onto(hub: GitHub, number: int, base: str, expect_head: str) -> Callable[[], Optional[str]]:
    """結果の分からない REST のマージの後に PR を読み直す（`send_guarded` の `settled`）。マージされていなければ None。マージ済みなら、
    マージ先と HEAD が決めたものと同じときだけマージのコミットを返し、違えば `github_merge.NotSent` で断る（`preflight`）。"""

    def settled() -> Optional[str]:
        after = hub.pull(number)
        if not after.merged:
            return None
        early = github_merge.preflight(after, number, expect_head, base)
        if early is not None and not early.merged:
            raise github_merge.NotSent(early)
        return after.merge_sha

    return settled


class Added(NamedTuple):
    """キューへの追加が受理された。`entry_at` は受理された項目の追加時刻（分からなければ None）。`unsure` は、追加の応答を失った後の
    照会で見つけた項目で、この要求が入れたか、別の実行が同じ HEAD を先に入れたかが分からないこと。"""

    entry_at: Optional[str]
    unsure: bool = False


def queued_onto(hub: GitHub, number: int, base: str, expect_head: str) -> Callable[[], Optional[Added]]:
    """結果の分からないキューへの追加の後に、キューの状態を 1 回読む（`send_guarded` の `settled`。追加を送り直す前に、受理されて
    いたかを確かめる）。決めたマージ先と HEAD の項目がキューにあれば、その追加時刻を、投入元が分からないこと（`Added.unsure`）を
    付けて返す。キューがもうマージしていれば追加時刻なしで返す（マージの結果は呼び手のキューの待ちが照らす）。同じ HEAD が別の
    マージ先のキューにあれば、送り直さず、キューに残っていることを `github_merge.NotSent`（`TARGET_MOVED`）で返す（投入元が
    分からないので外さない）。どれでもなければ None（送り直す）。"""

    def settled() -> Optional[Added]:
        node = _queue_node(hub, number)
        if not isinstance(node, dict):
            return None
        if node.get("merged") is True:
            return Added(None, True)
        now_base, now_head = target_of(node)
        if not github_merge.queued_in(node) or now_head.lower() != expect_head.lower():
            return None
        entry_at = github_merge.entry_of(node)
        if now_base == base:
            return Added(entry_at, True)
        detail = (
            f"#{number} のキューへの追加の結果が分からないまま、マージ先が {base} から {now_base} へ変わり、{now_base} のマージキューに"
            f"入っている（追加時刻 {entry_at}。この実行が入れたかが分からないので外していない）。GitHub の PR の画面でキューの状態と"
            "マージ先を確かめ、残っていれば同じ画面でキューから外す"
        )
        raise github_merge.NotSent(MergeOutcome(False, github_merge.TARGET_MOVED, detail, now_head, entry_at=entry_at))

    return settled


def put_in_queue(
    hub: GitHub, pull: Pull, node_id: Any, jump: bool, expect: Optional[MergeExpect], onto: Optional[Destination] = None
) -> tuple[Optional[MergeOutcome], Optional[str], bool]:
    """PR を HEAD のままキューへ入れ、受理された追加の追加時刻と、投入元が分からないか（`Added.unsure`）を添える。`expect` が
    あれば入れた後に読み直し、マージ先が変わっていれば外して `github_merge.TARGET_MOVED` で断る。

    `onto`（`merge_onto`）があれば、書き込みの順番を取った後・送る直前にマージ先と HEAD を照らし、結果の分からない失敗は
    キューの状態を読んでから送り直す。送り直す前は `onto.recheck` で今の設定と承認を照らす（`send_guarded`。追加の要求は HEAD
    だけを固定し、マージ先を固定しないので、順番を取った後の照らし合わせでマージ先を読み直す）。"""
    variables = {"id": node_id, "head": pull.head_sha, "jump": bool(jump)}

    def send(sender: GitHub) -> Added:
        return Added(github_merge.entry_of(sender.graphql(github_merge.ENQUEUE_MUTATION, variables).get("enqueuePullRequest")))

    if onto is None:
        added = send(hub)
    else:
        settled = queued_onto(hub, pull.number, onto.base, pull.head_sha)
        added = send_guarded(hub, pull.number, onto, pull.head_sha, send, settled)
    if expect is None:
        return None, added.entry_at, added.unsure
    after = hub.pull(pull.number)
    if after.base_ref == expect.base:
        return None, added.entry_at, added.unsure
    leave(hub, node_id)
    detail = f"#{pull.number} のマージ先がキューへ入れた後に {expect.base} から {after.base_ref} へ変わった。キューから外した"
    return MergeOutcome(False, github_merge.TARGET_MOVED, detail, after.head_sha), None, False


def update_ref(hub: GitHub, branch: str, before: str, after: str) -> Optional[str]:
    """ブランチ `branch` を `before` から `after` へ進める（`updateRefs` の `beforeOid`）。進めたら None、GitHub が拒んだら
    その理由の文（参照が `before` から動いた・早送りでない）。届かない・上限・権限の失敗（401・403）は送出する。"""
    repo_id = text_of(hub.repository(github_merge.REPOSITORY_ID_QUERY)["id"])
    variables = {"repo": repo_id, "name": f"refs/heads/{branch}", "after": after, "before": before}
    try:
        hub.graphql(github_merge.UPDATE_REFS_MUTATION, variables)
    except GitHubError as exc:
        if exc.recoverable or exc.status in (401, 403):
            raise
        return str(exc)
    return None


def on_github_com(base_url: Any) -> bool:
    """API の URL が github.com か。"""
    return urlsplit(str(base_url)).hostname == GITHUB_COM_API


def actions_app_id(hub: GitHub) -> Optional[int]:
    """GitHub Actions のアプリの ID（github.com は定数、Enterprise Server は `GET /apps/github-actions`）。読めなければ None。"""
    if on_github_com(hub.api.config.base_url):
        return GITHUB_COM_ACTIONS_APP
    try:
        got = hub.rest("GET", "/apps/github-actions")
    except GitHubError:  # noqa: NDF401 ネットワーク: 読めなければ照らせない構成として呼び手が止める
        return None
    found = got.get("id") if isinstance(got, dict) else None
    return found if isinstance(found, int) else None


def contents_text(hub: GitHub, repo: str, path: str, ref: str) -> Optional[str]:
    """リポジトリ `repo` の `ref`（ブランチ・タグ・SHA）の時点の `path` のファイルの本文（GitHub の内容の API）。

    無い（404）・base64 でなければ None。ほかの失敗は `GitHubError`。マージの前の版数の確かめ（`land`）と、Latest のタグの書式の
    解決（`tagging`）が共有する（PR 5197 の r5-6）。"""
    try:
        got = hub.rest("GET", f"/repos/{repo}/contents/{quote(path)}", params={"ref": ref})
    except GitHubError as exc:
        if exc.status != HTTPStatus.NOT_FOUND:
            raise
        return None
    if not isinstance(got, dict) or got.get("encoding") != "base64":
        return None
    return base64.b64decode(text_of(got.get("content"))).decode("utf-8", errors="replace")


# 注釈付きのタグをたどる回数の上限（タグを指すタグの連なり。git は連なりを許すが、リリースタグはタグのオブジェクト 1 つで足りる）
_TAG_DEPTH = 4


def rule_workflow_text(hub: GitHub, repository_id: int, path: str, sha: str) -> Optional[str]:
    """規則の `workflows` の 1 件が指すリポジトリ（ID）の、SHA `sha` の `path` のファイルの本文。読めなければ None。"""
    try:
        repo = hub.rest("GET", f"/repositories/{int(repository_id)}")
    except GitHubError:  # noqa: NDF401 ネットワーク: 読めなければ照らせない構成として呼び手が止める
        return None
    name = text_of(repo.get("full_name")) if isinstance(repo, dict) else ""
    return repo_file_text(hub, name, path, sha) if name else None


def tag_commit(hub: GitHub, repo: str, tag: str) -> Optional[str]:
    """リポジトリ `repo` のタグ `tag` が指すコミットの SHA。注釈付きのタグはタグのオブジェクトをたどる。解決できなければ None。

    呼び手は、タグの名前でなくこの SHA でソースを読む。名前で読み直すと、確かめた後にタグが付け替えられたとき別のコミットを読む。"""
    try:
        got = hub.rest("GET", f"/repos/{repo}/git/ref/tags/{quote(tag)}")
        for _ in range(_TAG_DEPTH):
            target = got.get("object") if isinstance(got, dict) else None
            kind, sha = (text_of(target.get("type")), text_of(target.get("sha"))) if isinstance(target, dict) else ("", "")
            if kind == "commit" and sha:
                return sha
            if kind != "tag" or not sha:
                return None
            got = hub.rest("GET", f"/repos/{repo}/git/tags/{sha}")
    except GitHubError:  # noqa: NDF401 ネットワーク: 解決できないタグは確かめられないとして呼び手が止める
        return None
    return None


def repo_file_text(hub: GitHub, repo: str, path: str, ref: Optional[str] = None) -> Optional[str]:
    """リポジトリ `repo` の `path` のファイルの本文（`ref` があればその ref のもの、無ければ既定ブランチのもの）。無い・読めなければ None。"""
    try:
        got = hub.rest("GET", f"/repos/{repo}/contents/{quote(path)}", params={"ref": ref} if ref is not None else None)
    except GitHubError:  # noqa: NDF401 ネットワーク: 読めなければ無いものとして呼び手が止める
        return None
    content = got.get("content") if isinstance(got, dict) else None
    if not isinstance(content, str):
        return None
    try:
        return base64.b64decode(content).decode("utf-8")
    except (ValueError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 読めない本文は無いものとして呼び手が止める
        return None


def repo_listing(hub: GitHub, repo: str, path: str) -> list[str]:
    """リポジトリ `repo` の既定ブランチのディレクトリ `path` にあるファイルのパス。ディレクトリが無ければ空（404）。"""
    try:
        got = hub.rest("GET", f"/repos/{repo}/contents/{quote(path)}")
    except GitHubError as exc:
        if exc.status == 404:
            return []
        raise
    return (
        [f["path"] for f in got if isinstance(f, dict) and f.get("type") == "file" and isinstance(f.get("path"), str)]
        if isinstance(got, list)
        else []
    )


# 変更ファイルの全体の上限（GitHub の仕様の値。1 ページの件数は `PER_PAGE`）
FILES_MAX = 3000


# entries を 1 ページ（`QUEUE_ENTRIES_PER_PAGE` 件）ずつ読むクエリの外枠（`nodes` の中身は呼び手が選ぶ）
_QUEUE_QUERY = (
    "query($owner: String!, $name: String!, $branch: String!, $after: String) { repository(owner: $owner, name: $name) {"
    " mergeQueue(branch: $branch) { %s } } }"
)


def entry_nodes(hub: GitHub, branch: str, pages: int, fields: str) -> tuple[list[dict], bool]:
    """ブランチ `branch` のキューの項目の節点（`nodes { fields }`）を先頭から `pages` ページまで読み、（節点, 読み切ったか）を返す。
    キューが無ければ（`mergeQueue` が null）空で読み切った。"""
    owner, _, name = hub.repo.partition("/")
    query = _QUEUE_QUERY % entries_selection(fields)
    nodes: list[dict] = []
    after = None
    for _ in range(pages):
        data = hub.graphql(query, {"owner": owner, "name": name, "branch": branch, "after": after})
        repo = repository_of(data)
        if repo is None:
            raise GitHubError(f"{hub.repo} を GraphQL で読めない（repository が null。リポジトリが無いか、権限が無い）")
        queue = repo.get("mergeQueue")
        if queue is None:
            return [], True
        got, after = read_page(queue.get("entries") if isinstance(queue, dict) else None)
        nodes += got
        if after is None:
            return nodes, True
    return nodes, False


@dataclass(frozen=True)
class QueueItem:
    number: int
    head: str
    position: int
    enqueued_at: str


@dataclass(frozen=True)
class QueueRead:
    items: tuple[QueueItem, ...]  # 位置の昇順
    complete: bool  # 全ページを読み切ったか


@dataclass(frozen=True)
class PullFiles:
    head: str
    base: str  # `<base.ref>@<base.sha>`
    paths: frozenset[str]  # `filename` と `previous_filename` の両方
    unknown_origin: bool  # 改名・複製で `previous_filename` が無い
    complete: bool


def queue_items(hub: GitHub, branch: str, pages: int) -> QueueRead:
    """ブランチ `branch` のキューの項目を 100 件ずつ `pages` ページまで読む。キューが無ければ空で完全。

    項目が読めない（`pullRequest` が null・必須の値が無い）なら `GitHubError`。位置が連続しない（ページの間で項目が抜け・
    重なり・入れ替わった）ときと、`pages` で読み切れないときは不完全。"""
    nodes, complete = entry_nodes(hub, branch, pages, "position enqueuedAt pullRequest { number headRefOid }")
    items: list[QueueItem] = []
    for node in nodes:
        pr = node.get("pullRequest") if isinstance(node, dict) else None
        if not isinstance(pr, dict) or not isinstance(pr.get("number"), int) or not isinstance(node.get("position"), int):
            raise GitHubError(f"{hub.repo} のブランチ {branch} の merge queue の項目を読めない（pullRequest か position が無い）")
        items.append(QueueItem(pr["number"], target_of(pr)[1], node["position"], text_of(node.get("enqueuedAt"))))
    positions = [i.position for i in items]
    numbers = [i.number for i in items]
    if len(set(numbers)) != len(numbers):
        complete = False  # ページの間に先頭へ足され、同じ PR が 2 回現れた
    if any(b != a + 1 for a, b in zip(positions, positions[1:])):
        complete = False  # ページの間で項目が抜け・重なり・入れ替わり、位置が連続しなくなった
    return QueueRead(tuple(sorted(items, key=lambda i: i.position)), complete)


def _pull_basis(pull: Any) -> Optional[tuple[str, str, Optional[int]]]:
    """同じ差分を読んだ根拠（HEAD・マージ先の ref と SHA・変更ファイルの総数）。HEAD かマージ先を読めなければ None。"""
    head, base = (pull.get("head"), pull.get("base")) if isinstance(pull, dict) else (None, None)
    if not isinstance(head, dict) or not isinstance(base, dict):
        return None
    sha, ref, base_sha = text_of(head.get("sha")), text_of(base.get("ref")), text_of(base.get("sha"))
    if not sha or not ref or not base_sha:
        return None
    total = pull.get("changed_files")
    return sha, f"{ref}@{base_sha}", total if isinstance(total, int) else None


def _read_file_rows(hub: GitHub, pull_path: str) -> list[dict]:
    """変更ファイルの行を `FILES_MAX` 件まで読む。"""
    rows: list[dict] = []
    for page in range(1, FILES_MAX // PER_PAGE + 1):
        got = hub.rest("GET", f"{pull_path}/files", params={"per_page": PER_PAGE, "page": page})
        if not isinstance(got, list) or not all(
            isinstance(r, dict) and text_of(r.get("filename")) and text_of(r.get("status")) for r in got
        ):
            raise GitHubError(f"{pull_path} の変更ファイルの応答の形が違う（配列でない、または filename・status が無い行がある）")
        rows += got
        if len(got) < PER_PAGE:
            break
    return rows


def _old_and_new_paths(rows: list[dict]) -> tuple[frozenset[str], bool]:
    """行のパス（新旧）と、改名・複製なのに元のパスが無い行があるか。"""
    paths: set[str] = set()
    unknown = False
    for row in rows:
        paths.add(text_of(row.get("filename")))
        before = previous_name(row)
        if before:  # 空の元のパスは欠落として扱う
            paths.add(before)
        elif row.get("status") in ("renamed", "copied"):
            unknown = True
    return frozenset(paths), unknown


def pull_files(hub: GitHub, number: int, retries: int) -> PullFiles:
    """PR `number` の変更ファイルのパス（新旧）。複数ページの読み取りの間に根拠が変われば `retries` 回まで読み直し、尽きたら不完全。"""
    pull_path = f"/repos/{hub.repo}/pulls/{int(number)}"
    last = PullFiles("", "", frozenset(), False, False)
    for _ in range(retries + 1):
        before = _pull_basis(hub.rest("GET", pull_path))
        if before is None:
            return last
        total = before[2]
        last = PullFiles(before[0], before[1], frozenset(), False, False)
        if total is None:
            continue  # 件数が取れるまでは PR 本体だけを読み直す
        rows = _read_file_rows(hub, pull_path)
        paths, unknown = _old_and_new_paths(rows)
        last = PullFiles(before[0], before[1], paths, unknown, False)
        if len(rows) >= FILES_MAX and total > FILES_MAX:
            return last  # 3,000 件を超える（読み直しても増えない）
        if len(rows) != total:
            continue  # 件数が合わない。完全と判定できないので判定に使えない一覧のために PR を読まず読み直す
        if _pull_basis(hub.rest("GET", pull_path)) != before:
            continue  # 読む間に根拠が変わった
        return PullFiles(before[0], before[1], paths, unknown, True)
    return last


def may_change(files: PullFiles, path: str) -> bool:
    """`files` が `path` を変えうるか。不完全・改名元が分からない・新旧どちらかが `path` のとき真。"""
    return not files.complete or files.unknown_origin or path in files.paths


# マージの方式（追加の記録の「マージの方式:」の値）
_MERGE, _SQUASH, _REBASE = "merge", "squash", "rebase"


# 適用前のコミットを特定する読み取り（#5099）: PR のコミット数・マージ先・マージの時刻（#4990）と、マージのコミットからの履歴（各コミットの
# 親の数と SHA）を 1 回で読む。rebase は履歴のページを `after` で続けて読み、コミット数に比例した直列の往復を作らない（`Commit.history` の 1 ページは最大 100 件）
_HISTORY_PAGE = 100
HISTORY_QUERY = (
    "query($owner: String!, $name: String!, $number: Int!, $sha: GitObjectID!, $first: Int!, $after: String) {"
    " repository(owner: $owner, name: $name) { pullRequest(number: $number) { commits { commitCount: totalCount }"
    " baseRefName mergedAt }"
    " object(oid: $sha) { ... on Commit { history(first: $first, after: $after) { pageInfo { hasNextPage endCursor }"
    " nodes { oid parents(first: 2) { parentCount: totalCount nodes { oid } } } } } } } }"
)


class _Step(NamedTuple):
    """履歴の 1 コミット: SHA と、親の数・親の SHA（第 1 親から順。最大 2 つ）。"""

    oid: str
    count: int
    parents: tuple[str, ...]


class _Page(NamedTuple):
    """履歴の 1 ページ: PR のコミット数（読めなければ None）・コミットの並び（履歴の形が違えば空）・次のページの cursor（無ければ None）・
    PR のマージ先とマージの時刻（読めなければ None）。"""

    commits: Optional[int]
    steps: list[_Step]
    after: Optional[str]
    base_ref: Optional[str]
    merged_at: Optional[str]


def _commit_step(node: Any) -> Optional[_Step]:
    """履歴の 1 件を `_Step` にする。形が違えば None。"""
    parents = node.get("parents") if isinstance(node, dict) else None
    found = parents.get("nodes") if isinstance(parents, dict) else None
    count = parents.get("parentCount") if isinstance(parents, dict) else None
    if not isinstance(node.get("oid"), str) or not isinstance(found, list) or not isinstance(count, int):
        return None
    shas = tuple(text_of(p.get("oid")) for p in found if isinstance(p, dict))
    return _Step(node["oid"], count, shas) if len(shas) == min(count, 2) else None


def _history_page(hub: GitHub, number: int, sha: str, first: int, after: Optional[str]) -> _Page:
    """マージのコミット `sha` からの履歴の 1 ページ（`HISTORY_QUERY`）。履歴の形が違えばコミットの並びを空にする（特定しない）。"""
    repo = hub.repository(HISTORY_QUERY, {"number": int(number), "sha": sha, "first": first, "after": after})
    pull = repo.get("pullRequest")
    pull = pull if isinstance(pull, dict) else {}
    commits = pull.get("commits")
    total = commits.get("commitCount") if isinstance(commits, dict) else None
    node = repo.get("object")
    history = node.get("history") if isinstance(node, dict) else None
    nodes = history.get("nodes") if isinstance(history, dict) else None
    steps = [_commit_step(n) for n in nodes] if isinstance(nodes, list) else [None]
    info = history.get("pageInfo") if isinstance(history, dict) else None
    more = isinstance(info, dict) and info.get("hasNextPage") is True and isinstance(info.get("endCursor"), str)
    found = [step for step in steps if step is not None]
    return _Page(
        total if isinstance(total, int) else None,
        found if len(found) == len(steps) else [],
        info["endCursor"] if more else None,
        filled_text(target_of(pull)[0]),
        merged_at_of(pull),
    )


class MergedBasis(NamedTuple):
    """マージの後の突き合わせが使う値。`before` は PR を適用する前のマージ先のコミット、`base_ref` は PR がマージされた先、
    `merged_at` はマージの時刻。読めない・特定できない値は None。"""

    before: Optional[str]
    base_ref: Optional[str]
    merged_at: Optional[str]


def merged_basis(hub: GitHub, number: int, merge_sha: str, method: str) -> MergedBasis:
    """マージ済みの PR `number` のマージ先・マージの時刻と、適用する前のマージ先のコミット。失敗は値の None で返し、送出しない。

    `merge_sha` は GitHub が返したマージのコミット、`method` はマージの方式（`merge`・`squash`・`rebase`。分からなければ空）。
    適用する前のコミットは次のとおり特定する。
    - merge commit: 親が 2 つで、第 1 親
    - squash: 親が 1 つで、その親
    - rebase: マージのコミットは更新後の最後のコミットで、PR のコミット数 n だけ第 1 親をたどる（複数コミットでは第 1 親が PR 内の別のコミットになるため）。
      たどる途中のコミットが親を 1 つずつ持たなければ（線形でなければ）特定しない
    方式が無いときは、PR のコミットが 1 つなら squash と rebase は同じなので親が 1 つのときの第 1 親、2 つ以上なら squash と rebase を
    区別できず特定しない。コミットの形が方式と矛盾するときも特定しない。

    PR の値・コミット数・履歴は GraphQL の 1 回の要求で読む。rebase 以外（方式が空も）はマージのコミットの親と PR のコミット数で決まるので
    マージのコミットの 1 件だけを読み、rebase は 1 ページ（100 件）を読んで、超えるときだけ続きのページを読む。"""
    unread = MergedBasis(None, None, None)
    if not merge_sha:
        return unread
    first = _HISTORY_PAGE if method == _REBASE else 1  # rebase 以外はマージのコミットの 1 件で決まる
    try:
        page = _history_page(hub, number, merge_sha, first, None)
    except GitHubError:  # 読めなければ呼び手が突き合わせ不能（unknown）にする
        return unread
    try:
        before = _before_of(hub, number, merge_sha, method, page)
    except GitHubError:  # 続きのページを読めなくても、読めた PR の値は残す
        before = None
    return MergedBasis(before, page.base_ref, page.merged_at)


def pre_merge_commit(hub: GitHub, number: int, merge_sha: str, method: str) -> Optional[str]:
    """マージ済みの PR `number` を適用する前のマージ先のコミット（`merged_basis`）。特定できなければ None（呼び手が突き合わせ不能として扱う）。"""
    return merged_basis(hub, number, merge_sha, method).before


def _before_of(hub: GitHub, number: int, merge_sha: str, method: str, page: _Page) -> Optional[str]:
    """最初のページ `page` から、PR を適用する前のコミットを方式ごとに特定する（`merged_basis`）。"""
    if not page.steps or page.steps[0].oid != merge_sha:
        return None
    tip = page.steps[0]
    if tip.count == 2 or method in (_MERGE, _SQUASH):
        return _by_parents(tip, method)
    if tip.count != 1 or page.commits is None or page.commits < 1:
        return None
    if method == "":
        return tip.parents[0] if page.commits == 1 else None
    return _rebase_base(hub, number, merge_sha, page) if method == _REBASE else None


def _by_parents(tip: _Step, method: str) -> Optional[str]:
    """親の数だけで決まる方式の適用前のコミット: 親が 2 つなら merge commit（方式が `merge` か無いとき）、1 つなら squash（方式が `squash`）。"""
    if tip.count == 2:  # 方式が分からないときも、親が 2 つなら merge commit
        return tip.parents[0] if method in (_MERGE, "") else None
    return tip.parents[0] if tip.count == 1 and method == _SQUASH else None


def _rebase_base(hub: GitHub, number: int, merge_sha: str, page: _Page) -> Optional[str]:
    """rebase の適用前のコミット。PR のコミット数だけの履歴がそろうまで続きのページを読み、`_walk_linear` でたどる。"""
    assert page.commits is not None  # 呼び手が先に確かめる
    steps, after = list(page.steps), page.after
    while len(steps) < page.commits and after is not None:
        more = _history_page(hub, number, merge_sha, _HISTORY_PAGE, after)
        if not more.steps:
            return None
        steps, after = steps + more.steps, more.after
    return _walk_linear(steps, page.commits)


def _walk_linear(steps: list[_Step], count: int) -> Optional[str]:
    """最後のコミットから `count` 個のコミットが、親を 1 つずつ持ち、第 1 親で次のコミットへつながるとき、最後にたどった
    コミットの親（PR を適用する前のコミット）。足りない・線形でない・つながらなければ None。"""
    if len(steps) < count:
        return None
    for i in range(count):
        if steps[i].count != 1 or len(steps[i].parents) != 1:
            return None
        if i + 1 < count and steps[i].parents[0] != steps[i + 1].oid:
            return None
    return steps[count - 1].parents[0]


def config_oid_at(hub: GitHub, base_ref: str, path: str, sha: str) -> Optional[str]:
    """コミット `sha` の設定ファイル `path` の blob の oid。そのコミットにファイルが無ければ None（読めない失敗は `GitHubError`）。"""
    selection = {"at": f"object(expression: {json.dumps(f'{sha}:{path}')}) {{ ... on Blob {{ oid }} }}"}
    _, got, _ = hub.branch_file_with(base_ref, path, selection)
    found = got.get("at")
    oid = found.get("oid") if isinstance(found, dict) else None
    return oid if isinstance(oid, str) and oid else None


# PR がマージキューから外れた出来事（#5099）。キューでマージされると理由 `merged` の出来事が残り、利用者・NDF・キューの検査が外すと別の理由で
# 残る（GitHub の実データで確かめた）。新しい順に 100 件まで読む（マージされた項目の追加時刻より後の出来事だけを使うので、古い出来事は要らない）
_REMOVALS_PAGE = 100
REMOVALS_QUERY = (
    "query($owner: String!, $name: String!, $number: Int!, $last: Int!) { repository(owner: $owner, name: $name) {"
    " pullRequest(number: $number) { timelineItems(last: $last, itemTypes: [REMOVED_FROM_MERGE_QUEUE_EVENT]) {"
    " nodes { ... on RemovedFromMergeQueueEvent { removedAt: createdAt reason } } } } } }"
)
MERGED_REASON = "merged"


def queue_removals(hub: GitHub, number: int) -> Optional[list[tuple[str, str]]]:
    """PR `number` がマージキューから外れた出来事の（時刻, 理由を小文字にした値）の並び。形が違えば None（呼び手が特定しない）。
    読めない失敗は `GitHubError`。"""
    repo = hub.repository(REMOVALS_QUERY, {"number": int(number), "last": _REMOVALS_PAGE})
    pull = repo.get("pullRequest")
    items = pull.get("timelineItems") if isinstance(pull, dict) else None
    nodes = items.get("nodes") if isinstance(items, dict) else None
    if not isinstance(nodes, list):
        return None
    out: list[tuple[str, str]] = []
    for node in nodes:
        at, why = (node.get("removedAt"), node.get("reason")) if isinstance(node, dict) else (None, None)
        if not isinstance(at, str) or not isinstance(why, str):
            return None
        out.append((at, why.lower()))
    return out
