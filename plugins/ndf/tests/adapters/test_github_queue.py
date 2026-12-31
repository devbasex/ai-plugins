"""マージキューの読み書き（`ndf.adapters.github_queue`。#4795）。`GitHub.rest`・`GitHub.graphql` の口で受け、要求の数と順を確かめる。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Optional

import httpx
import pytest
from githubkit.exception import GraphQLFailed

from ndf.adapters import github, github_merge
from ndf.adapters.github import GitHubError

REPO = "o/r"
HEAD = "a" * 40
AT, OTHER_AT = "2026-11-29T00:00:00Z", "2026-11-29T00:05:00Z"


class Wire:
    """照会（`IN_MERGE_QUEUE_QUERY`）・外す変更・追加の変更の偽物。`nodes` は照会ごとに先頭から返す PR の節点。"""

    def __init__(
        self, *nodes: Any, leave_fails: bool = False, removed_at: Optional[str] = AT, leave_error: Optional[GitHubError] = None
    ) -> None:
        self.nodes = list(nodes)
        self.leave_fails, self.removed_at = leave_fails or leave_error is not None, removed_at
        self.leave_error = leave_error or GitHubError("外せない（偽の失敗）")
        self.seen: list[str] = []

    def graphql(self, query: str, variables: dict[str, Any], every_error: bool = False) -> dict[str, Any]:
        if "dequeuePullRequest" in query:
            self.seen.append("dequeue")
            if self.leave_fails:
                raise self.leave_error
            return {"dequeuePullRequest": {"mergeQueueEntry": {"enqueuedAt": self.removed_at} if self.removed_at else None}}
        if "enqueuePullRequest" in query:
            self.seen.append("enqueue")
            return {"enqueuePullRequest": {"mergeQueueEntry": {"enqueuedAt": AT}}}
        if "config: ref" in query:
            # マージの直前の確かめ（`VERIFY_QUERY`）とキューの状態の問い合わせ（`MERGE_QUEUE_VERIFY_QUERY`）
            self.seen.append("queue" if "isMergeQueueEnabled" in query else "verify")
            pr = {"baseRefName": "main", "headRefOid": HEAD, "id": "PR_7", "isMergeQueueEnabled": True, "isInMergeQueue": False}
            return {
                "repository": {
                    "nameWithOwner": REPO,
                    "pullRequest": pr,
                    "mergeQueue": None,
                    "config": {"target": {"oid": "t" * 40, "file": {"object": {"oid": "c1", "text": "{}"}}}},
                }
            }
        self.seen.append("query")
        node = self.nodes.pop(0) if self.nodes else None
        if isinstance(node, Exception):
            raise node
        return {"repository": {"pullRequest": node}}

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        self.seen.append(f"{method} {path}")
        if path == f"/repos/{REPO}":
            return {"allow_merge_commit": True}
        if path == f"/repos/{REPO}/pulls/7":
            return {
                "number": 7, "state": "open", "merged": False, "body": "", "mergeable_state": "clean",
                "head": {"sha": HEAD, "ref": "sprint/x"}, "base": {"ref": "main"},
                "user": {"login": "octocat"}, "author_association": "OWNER",
            }  # fmt: skip
        return []


def _hub(wire: Wire) -> github.GitHub:
    hub = github.GitHub(REPO, github.client(auth="t", transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    object.__setattr__(hub, "graphql", wire.graphql)
    object.__setattr__(hub, "rest", wire.rest)
    return hub


def _node(merged: Any = False, queued: Any = True, entry: Optional[str] = AT) -> dict:
    node: dict[str, Any] = {"id": "PR_7", "mergeCommit": {"oid": "m" * 40} if merged is True else None}
    if merged is not None:
        node["merged"] = merged
    if queued is not None:
        node["isInMergeQueue"] = queued
    node["mergeQueueEntry"] = {"enqueuedAt": entry} if entry else None
    return node


def test_a_graphql_error_keeps_its_types(monkeypatch) -> None:
    """GraphQL の誤りの種類（`errors[].type`）を `GitHubError.types` に残す（権限の不足を見分ける）。"""
    errors = [SimpleNamespace(type="FORBIDDEN", message="Resource not accessible by integration")]
    failed = GraphQLFailed(SimpleNamespace(errors=errors, data=None))

    def refuse(_resp: Any) -> Any:
        raise failed

    hub = github.GitHub(REPO, github.client(auth="t", transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    raw = SimpleNamespace(raw_response=httpx.Response(200))
    monkeypatch.setattr(hub.api.graphql, "_request", lambda *_a: raw)
    monkeypatch.setattr(hub.api.graphql, "parse_graphql_response", refuse)
    with pytest.raises(GitHubError) as caught:
        hub.graphql(github_merge.DEQUEUE_MUTATION, {"id": "PR_7"})
    assert caught.value.types == ("FORBIDDEN",)


@pytest.mark.parametrize("query", [github_merge.VERIFY_QUERY, github_merge.MERGE_QUEUE_VERIFY_QUERY])
def test_verify_queries_have_balanced_single_braces(query: str) -> None:
    # 偽の hub はクエリの構文を見ないので、`str.format` で組んだ文字列そのものの波括弧を確かめる
    assert "{{" not in query and "}}" not in query
    depth = 0
    for ch in query:
        depth += {"{": 1, "}": -1}.get(ch, 0)
        assert depth >= 0
    assert depth == 0
