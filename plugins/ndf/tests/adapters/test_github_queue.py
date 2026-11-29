"""マージキューの読み書き（`ndf.adapters.github_queue`。#4795）。`GitHub.rest`・`GitHub.graphql` の口で受け、要求の数と順を確かめる。"""

from __future__ import annotations

from typing import Any, Optional

import httpx
import pytest

from ndf import ci_queue
from ndf.adapters import github, github_merge, http
from ndf.adapters.github import GitHubError, MergeExpect, MergeOutcome, Pull

REPO = "o/r"
HEAD = "a" * 40
AT, OTHER_AT = "2026-11-29T00:00:00Z", "2026-11-29T00:05:00Z"


class Wire:
    """照会（`IN_MERGE_QUEUE_QUERY`）・外す変更・追加の変更の偽物。`nodes` は照会ごとに先頭から返す PR の節点。"""

    def __init__(self, *nodes: Any, leave_fails: bool = False, removed_at: Optional[str] = AT) -> None:
        self.nodes = list(nodes)
        self.leave_fails, self.removed_at = leave_fails, removed_at
        self.seen: list[str] = []

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        if "dequeuePullRequest" in query:
            self.seen.append("dequeue")
            if self.leave_fails:
                raise GitHubError("外せない（偽の失敗）")
            return {"dequeuePullRequest": {"mergeQueueEntry": {"enqueuedAt": self.removed_at} if self.removed_at else None}}
        if "enqueuePullRequest" in query:
            self.seen.append("enqueue")
            return {"enqueuePullRequest": {"mergeQueueEntry": {"enqueuedAt": AT}}}
        if "config: object" in query:
            # マージの直前の確かめ（`VERIFY_QUERY`）とキューの状態の問い合わせ（`MERGE_QUEUE_VERIFY_QUERY`）
            self.seen.append("queue" if "isMergeQueueEnabled" in query else "verify")
            pr = {"baseRefName": "main", "headRefOid": HEAD, "id": "PR_7", "isMergeQueueEnabled": True, "isInMergeQueue": False}
            return {"repository": {"nameWithOwner": REPO, "pullRequest": pr, "mergeQueue": None, "config": {"oid": "c1", "text": "{}"}}}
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


@pytest.mark.parametrize(
    ("node", "entry_at", "want", "sent"),
    [
        (_node(merged=True, queued=False), None, github_merge.Dequeued("merged", "m" * 40), False),
        (_node(queued=False, entry=None), None, github_merge.Dequeued("not_queued"), False),
        (_node(), None, github_merge.Dequeued("removed", None, AT), True),
        (_node(merged=None), None, github_merge.Dequeued("failed"), False),
        (None, None, github_merge.Dequeued("failed"), False),
        # 確かめた項目と違う項目がキューにあれば外さず、今の項目の追加時刻を返す
        (_node(entry=OTHER_AT), AT, github_merge.Dequeued("entry_changed", None, OTHER_AT), False),
        (_node(), AT, github_merge.Dequeued("removed", None, AT), True),
    ],
)
def test_dequeue_returns_the_table_of_results(node, entry_at, want, sent) -> None:
    wire = Wire(node)
    assert _hub(wire).dequeue(7, entry_at) == want
    assert wire.seen == ["query", *(["dequeue"] if sent else [])]


def test_dequeue_reads_once_more_after_a_failed_change_and_reports_a_merge() -> None:
    wire = Wire(_node(), _node(merged=True, queued=False), leave_fails=True)
    assert _hub(wire).dequeue(7).result == "merged"
    assert wire.seen == ["query", "dequeue", "query"]
    wire = Wire(_node(), _node(), leave_fails=True)
    assert _hub(wire).dequeue(7).result == "failed"


def test_a_failed_query_is_a_failure_not_an_empty_queue() -> None:
    assert _hub(Wire(GitHubError("読めない"))).dequeue(7).result == "failed"


def test_queue_only_sends_no_rest_merge_and_returns_the_accepted_entry() -> None:
    wire = Wire()
    pull = Pull(7, "open", False, HEAD, "sprint/x", "main", "", "clean", "octocat", "OWNER")
    sent: list[str] = []
    expect = MergeExpect(
        pull,
        "main",
        HEAD,
        ".ndf/project.json",
        "c1",
        lambda _t: None,
        before_enqueue=lambda: sent.append("before") or None,
        queue_only=True,
    )
    got = _hub(wire).merge(7, expect_head=HEAD, expect=expect)
    assert got.kind == github_merge.MERGE_QUEUE_PENDING and got.entry_at == AT
    assert not any(s.startswith("PUT") for s in wire.seen) and sent == ["before"]


def test_before_enqueue_can_stop_the_request() -> None:
    wire = Wire()
    pull = Pull(7, "open", False, HEAD, "sprint/x", "main", "", "clean", "octocat", "OWNER")
    stop = MergeOutcome(False, "queue_other", "別のコマンドが追加する", HEAD)
    expect = MergeExpect(pull, "main", HEAD, ".ndf/project.json", "c1", lambda _t: None, before_enqueue=lambda: stop, queue_only=True)
    assert _hub(wire).merge(7, expect_head=HEAD, expect=expect) == stop
    assert "enqueue" not in wire.seen


@pytest.mark.parametrize("query", [github_merge.VERIFY_QUERY, github_merge.MERGE_QUEUE_VERIFY_QUERY])
def test_verify_queries_have_balanced_single_braces(query: str) -> None:
    # 偽の hub はクエリの構文を見ないので、`str.format` で組んだ文字列そのものの波括弧を確かめる
    assert "{{" not in query and "}}" not in query
    depth = 0
    for ch in query:
        depth += {"{": 1, "}": -1}.get(ch, 0)
        assert depth >= 0
    assert depth == 0


@pytest.mark.parametrize(
    ("base_url", "answer", "want"),
    [
        ("https://api.github.com/", (200, {"components": [{"name": "Actions", "status": "major_outage"}]}), "major_outage"),
        ("https://api.github.com/", (0, None), None),
        ("https://ghe.example.invalid/api/v3/", (200, {"components": [{"name": "Actions", "status": "operational"}]}), None),
    ],
)
def test_actions_status_reads_only_github_com(monkeypatch, base_url, answer, want) -> None:
    asked: list[str] = []
    monkeypatch.setattr(http, "request_json", lambda method, url, headers, timeout, options=None: asked.append(url) or answer)
    assert ci_queue.actions_status(base_url) == want
    assert asked == ([ci_queue.STATUS_URL] if "api.github.com" in base_url else [])
