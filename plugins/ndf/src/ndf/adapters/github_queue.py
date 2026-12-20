"""マージキューと参照の書き込み（`ndf.adapters.github.GitHub` から分けた。#4795）。

- `in_queue`: PR が今キューに入っているか
- `queue_place`: キューの項目の追加時刻・位置・状態
- `enqueue`・`put_in_queue`: キューへの追加と、その送信
- `contents_text`: ある時点のファイルの本文を内容の API で読む（版数の確かめと Latest の書式の解決が共有する）
- `entries_selection`・`read_page`: merge queue の項目を 1 ページ読む選択と、読み切れたかの解釈（版上げの衝突の確かめが使う）

`GitHub` の口（`in_merge_queue`・`update_ref`）はここを呼ぶ。`github` を最上位で読まない
（`github` がこのモジュールを読むので、輪を作らない）。
"""

from __future__ import annotations

import base64
import time
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Optional, Protocol
from urllib.parse import quote, urlsplit

from ndf.adapters import github_merge, github_pulls
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.github_merge import MergeExpect, MergeOutcome
from ndf.adapters.github_pulls import (
    PER_PAGE,
    Pull,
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
    def _queue_state(self, pull: Pull, expect: Optional[MergeExpect]) -> dict[str, Any]: ...
    def _verify_before_send(self, number: int, repo: dict[str, Any], expect: MergeExpect) -> Optional[MergeOutcome]: ...


# merge queue の entries の 1 ページの件数（GitHub の上限）。版上げの衝突の確かめ（`merge_queue.heads`）が読む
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


# github.com の API のホスト名
GITHUB_COM_API = "api.github.com"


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


def _queue_node(hub: GitHub, number: int) -> Any:
    return hub.repository(github_merge.IN_MERGE_QUEUE_QUERY, {"number": int(number)}).get("pullRequest")


def leave(hub: GitHub, node_id: Any) -> Optional[str]:
    """ノード ID `node_id` の PR をキューから外す変更を打ち、実際に外れた項目の追加時刻（応答に無ければ None）を返す。"""
    data = hub.graphql(github_merge.DEQUEUE_MUTATION, {"id": node_id})
    return github_merge.entry_of(data.get("dequeuePullRequest"))


def leave_unverified(hub: GitHub, exc: GitHubError) -> None:
    """確かめの照会が失敗して送らないとき、同じ部分応答で PR がキューにあると分かれば外し、外した結果を `exc` の文面に足す（#5133）。

    今の設定を読めず送ってよいかを確かめられないので、キューの項目も残さない（止めた PR をキューがマージしない）。"""
    repo = github_pulls.partial_repository(exc)
    node = repo.get("pullRequest") if repo is not None else None
    if not github_merge.queued_node(node):
        return
    try:
        leave(hub, node["id"])
        note = "キューにあった PR を外した"
    except GitHubError as failed:  # 外せなかったことを元の失敗の文面に添えて報告する
        note = f"キューにあった PR を外せなかった（{failed}）"
    exc.args = (f"{exc}（送信の直前の確かめを読めなかったので送らない。{note}）", *exc.args[1:])


def in_queue(hub: GitHub, number: int) -> bool:
    """PR `number` が今キューに入っているか（キューが外したら偽）。"""
    return github_merge.dequeue_decision(_queue_node(hub, number), None) is None


def queue_place(hub: GitHub, number: int) -> Optional[tuple[tuple[str, Any], ...]]:
    """PR `number` のキューの項目（追加時刻・位置・状態の名前と値の組）。キューに無ければ None（`ndf run` が待つ間に動きを見る値。#6211）。"""
    node = _queue_node(hub, number)
    entry = node.get("mergeQueueEntry") if isinstance(node, dict) else None
    return tuple(sorted(entry.items())) if isinstance(entry, dict) else None


def enqueue(hub: GitHub, pull: Pull, method: Optional[str], jump: bool, expect: Optional[MergeExpect]) -> Optional[MergeOutcome]:
    """基底がマージキューを持てば PR を HEAD のままキューへ入れ、待ち（`ci_pending`）を返す。持たなければ None（`GitHub._enqueue`）。

    既にキューにあれば入れ直さず、その項目の追加時刻を `queued_before` を立てて返す（この要求が入れた項目と分ける）。
    `method`（方式を必須とする呼び手だけが渡す）を指定したときは、キューのマージの方式が同じでなければ（読めないときも）入れずに断る。
    `jump` は先頭へ入れる（版上げの PR。#3672 の決定 18）。`expect` があれば、キューの状態の問い合わせで照らしてから入れる。"""
    repo = hub._queue_state(pull, expect)
    node = repo["pullRequest"]
    if not isinstance(node, dict) or not node["isMergeQueueEnabled"]:
        return None
    stop = hub._verify_before_send(pull.number, repo, expect) if expect is not None else None
    if stop is None and method is not None:
        stop = github_merge.queue_method_refusal(pull, method, github_merge.queue_merge_method(repo.get("mergeQueue")))
    before = github_merge.queued_in(node)
    entry_at = github_merge.entry_of(node)
    if stop is None and not before:
        stop, entry_at = put_in_queue(hub, pull, node["id"], jump, expect)
    if stop is not None:
        return stop
    detail = f"#{pull.number} をマージキューへ入れた（マージキューの待ち）"
    return MergeOutcome(False, github_merge.MERGE_QUEUE_PENDING, detail, pull.head_sha, entry_at=entry_at, queued_before=before)


# 追加を断られた後に、GitHub がマージの状態を計算中の PR を読み直す回数の上限と、n 回目の読み直しの前に待つ秒（n の 2 乗）
SEND_TRIES = 4


def pause(seconds: float) -> None:
    """読み直しの前に待つ（テストが差し替える）。"""
    time.sleep(seconds)


def _add_refused(exc: GitHubError) -> bool:
    """キューへの追加の誤りが GitHub の断り（届いて断られた）か。不達・上限・権限の不足・一時的な失敗は偽（呼び手が投げ直す）。"""
    return github_merge.refused_by_graphql(exc) and failure_kind(exc) == github_merge.OTHER_CAUSE


def _after_refusal(hub: GitHub, pull: Pull, refusal: GitHubError) -> MergeOutcome:
    """追加を断られた後に PR を読み直し、断りの結果（`github_merge.refused_outcome`）を返す。GitHub がマージの状態を計算中
    （`unknown`）の間は、`SEND_TRIES` 回まで間隔を広げて読み直す。"""
    after = hub.pull(pull.number)
    for attempt in range(1, SEND_TRIES):
        if after.merged or after.merge_state != "unknown":
            break
        pause(float(attempt**2))
        after = hub.pull(pull.number)
    return github_merge.refused_outcome(pull, after, str(refusal))


def put_in_queue(
    hub: GitHub, pull: Pull, node_id: Any, jump: bool, expect: Optional[MergeExpect]
) -> tuple[Optional[MergeOutcome], Optional[str]]:
    """PR を HEAD のままキューへ入れ、受理された追加の追加時刻を添える。`expect` があれば入れた後に読み直し、マージ先が変わって
    いれば外して `github_merge.TARGET_MOVED` で断る。GitHub が追加を断れば、PR を読み直した断りの結果を返す（`_after_refusal`。
    衝突は `base_conflict`、遅れは `behind`）。"""
    variables = {"id": node_id, "head": pull.head_sha, "jump": bool(jump)}
    try:
        entry_at = github_merge.entry_of(hub.graphql(github_merge.ENQUEUE_MUTATION, variables).get("enqueuePullRequest"))
    except GitHubError as exc:
        if not _add_refused(exc):
            raise
        return _after_refusal(hub, pull, exc), None
    if expect is None:
        return None, entry_at
    after = hub.pull(pull.number)
    if after.base_ref == expect.base:
        return None, entry_at
    leave(hub, node_id)
    detail = f"#{pull.number} のマージ先がキューへ入れた後に {expect.base} から {after.base_ref} へ変わった。キューから外した"
    return MergeOutcome(False, github_merge.TARGET_MOVED, detail, after.head_sha), None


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


def pull_file_rows(hub: GitHub, number: int) -> list[dict]:
    """PR `number` の変更ファイルの行（`filename`・`status` を持つ。`FILES_MAX` 件まで）。"""
    return _read_file_rows(hub, f"/repos/{hub.repo}/pulls/{int(number)}")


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
