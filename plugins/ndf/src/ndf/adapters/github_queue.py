"""マージキューと参照の書き込み、キューの検査の構成を確かめる読み取り（`ndf.adapters.github.GitHub` から分けた。#4795）。

- `dequeue`: 外す前の照会で、マージ済み・キューに無い・項目が入れ替わったを見分け、外した結果（`github_merge.Dequeued`）を返す。
  外す変更が失敗したら照会を 1 回だけ打ち直し、その間にキューがマージを終えていれば `merged` を返す
- `enqueue_only`: REST のマージを送らずにキューへの追加だけを送る（提示に結び付いたマージ。キューの無いマージ先は `refused`）
- `actions_app_id`・`rule_workflow_text`: キューの検査を照らせる構成か（`merge_method.queue_checkable`）を決める読み取り

`GitHub` の口（`dequeue`・`in_merge_queue`・`update_ref`）はここを呼ぶ。`github` を最上位で読まない
（`github` がこのモジュールを読むので、輪を作らない）。
"""

from __future__ import annotations

import base64
from collections.abc import Callable
from typing import Any, Optional, Protocol
from urllib.parse import quote, urlsplit

from ndf.adapters import github_merge, github_pulls
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.github_merge import Dequeued, MergeExpect, MergeOutcome
from ndf.adapters.github_pulls import Pull, target_of, text_of


class GitHub(Protocol):
    """ここが使う `ndf.adapters.github.GitHub` の口（`github` を読まずに型を書く）。"""

    api: Any

    def repository(self, query: str, variables: Optional[dict[str, Any]] = None) -> dict[str, Any]: ...
    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]: ...
    def pull(self, number: int, timeout: Optional[float] = None) -> Pull: ...
    def rest(self, method: str, path: str, payload: Any = None, params: Optional[dict] = None) -> Any: ...
    def _enqueue(
        self, pull: Pull, method: Optional[str], jump: bool = False, expect: Optional[MergeExpect] = None
    ) -> Optional[MergeOutcome]: ...


# github.com の API のホスト名と、そこでの GitHub Actions のアプリの ID（GitHub Enterprise Server では `GET /apps/github-actions` で読む）
GITHUB_COM_API = "api.github.com"
GITHUB_COM_ACTIONS_APP = 15368


# 権限の不足を表す GraphQL の誤りの種類と、一時的な失敗を表す GraphQL の誤りの文（小文字で比べる）
PERMISSION_TYPES = ("FORBIDDEN", "INSUFFICIENT_SCOPES")
TRANSIENT_PHRASES = ("something went wrong while executing your query",)


def _cause_of(exc: GitHubError) -> str:
    """外せなかった失敗の種類（`github_merge.TRANSIENT` など）。打ち直せば通りうる失敗（上限の 403 も）を先に見分ける。"""
    if exc.recoverable:
        return github_merge.TRANSIENT
    if exc.status in (401, 403) or any(t in PERMISSION_TYPES for t in exc.types):
        return github_merge.PERMISSION
    text = str(exc).lower()
    return github_merge.TRANSIENT if any(p in text for p in TRANSIENT_PHRASES) else github_merge.OTHER_CAUSE


def _failed(exc: GitHubError) -> Dequeued:
    return Dequeued(github_merge.DEQUEUE_FAILED, cause=_cause_of(exc), retry_after=exc.retry_after)


def _queue_node(hub: GitHub, number: int) -> Any:
    return hub.repository(github_merge.IN_MERGE_QUEUE_QUERY, {"number": int(number)}).get("pullRequest")


def leave(hub: GitHub, node_id: Any) -> Optional[str]:
    """ノード ID `node_id` の PR をキューから外す変更を打ち、実際に外れた項目の追加時刻（応答に無ければ None）を返す。"""
    data = hub.graphql(github_merge.DEQUEUE_MUTATION, {"id": node_id})
    return github_merge.entry_of(data.get("dequeuePullRequest"))


def verified_or_leave(hub: GitHub, exc: GitHubError, count: int) -> dict[str, Any]:
    """確かめの照会の誤り `exc` のうち、並べた `count` 件のバージョンの本文だけが読めなかった応答（`github_merge.partial_repo`）。
    使えなければ、PR がキューにあると分かれば外してから（`leave_unverified`）`exc` を送出する（呼び手の `except` の中で呼ぶ）。"""
    repo = github_merge.partial_repo(exc, [github_merge.version_alias(i) for i in range(count)], ("pullRequest",))
    if repo is None:
        leave_unverified(hub, exc)
        raise exc
    return repo


def leave_unverified(hub: GitHub, exc: GitHubError) -> None:
    """確かめの照会が失敗して送らないとき、同じ部分応答で PR がキューにあると分かれば外し、外した結果を `exc` の文面に足す（#5133）。

    今の設定を読めず承認の要否を確かめられないので、キューの項目も残さない（止めた PR をキューがマージしない）。"""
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


def release_stopped(hub: GitHub, number: int, node: dict[str, Any], stop: MergeOutcome) -> None:
    """止めた送信の、キューにある項目の扱い（#5133）。`stop.keep_queue` が無ければ、読み直しの要求を足さずにノード ID で外す。

    あれば、確かめの照会で読んだ項目の追加時刻を渡して承認を確かめ、残してよければ外さない。外すときは、承認を読む間に入れ直された
    項目を外さないよう、追加時刻を照らして外す（`dequeue` の `entry_at`）。"""
    if stop.keep_queue is None:
        leave(hub, node["id"])
        return
    entry_at = github_merge.entry_of(node)
    if not stop.keep_queue(entry_at):
        dequeue(hub, number, entry_at)


def put_in_queue(
    hub: GitHub, pull: Pull, node_id: Any, jump: bool, expect: Optional[MergeExpect]
) -> tuple[Optional[MergeOutcome], Optional[str]]:
    """PR を HEAD のままキューへ入れ、受理された追加の追加時刻を添える。`expect` があれば入れた後に読み直し、マージ先が
    変わっていれば外して `github_merge.TARGET_MOVED` で断る。"""
    data = hub.graphql(github_merge.ENQUEUE_MUTATION, {"id": node_id, "head": pull.head_sha, "jump": bool(jump)})
    entry_at = github_merge.entry_of(data.get("enqueuePullRequest"))
    if expect is None:
        return None, entry_at
    after = hub.pull(pull.number)
    if after.base_ref == expect.base:
        return None, entry_at
    leave(hub, node_id)
    detail = f"#{pull.number} のマージ先がキューへ入れた後に {expect.base} から {after.base_ref} へ変わった。キューから外した"
    return MergeOutcome(False, github_merge.TARGET_MOVED, detail, after.head_sha), None


def in_queue(hub: GitHub, number: int) -> bool:
    """PR `number` が今キューに入っているか（キューが外したら偽）。"""
    return github_merge.dequeue_decision(_queue_node(hub, number), None) is None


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


def enqueue_only(hub: GitHub, pull: Pull, method: Optional[str], jump: bool, expect: Optional[MergeExpect]) -> MergeOutcome:
    """REST のマージを送らずにキューへの追加だけを送る（`GitHub._enqueue`）。マージ先にキューが無ければ `refused`。"""
    queued = hub._enqueue(pull, method, jump, expect)
    if queued is not None:
        return queued
    return MergeOutcome(False, "refused", f"#{pull.number} のマージ先 {pull.base_ref} に merge queue が無い", pull.head_sha)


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


def rule_workflow_text(hub: GitHub, repository_id: int, path: str, sha: str) -> Optional[str]:
    """規則の `workflows` の 1 件が指すリポジトリ（ID）の、SHA `sha` の `path` のファイルの本文。読めなければ None。"""
    try:
        repo = hub.rest("GET", f"/repositories/{int(repository_id)}")
        name = text_of(repo.get("full_name")) if isinstance(repo, dict) else ""
        if not name:
            return None
        got = hub.rest("GET", f"/repos/{name}/contents/{quote(path)}", params={"ref": sha})
    except GitHubError:  # noqa: NDF401 ネットワーク: 読めなければ照らせない構成として呼び手が止める
        return None
    content = got.get("content") if isinstance(got, dict) else None
    if not isinstance(content, str):
        return None
    try:
        return base64.b64decode(content).decode("utf-8")
    except (ValueError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 読めない本文は照らせない構成として呼び手が止める
        return None
