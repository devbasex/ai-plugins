"""マージキューの読み書き（`ndf.adapters.github_queue`。#4795）。`GitHub.rest`・`GitHub.graphql` の口で受け、要求の数と順を確かめる。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Optional

import httpx
import pytest
from githubkit.exception import GraphQLFailed

from ndf import ci_queue
from ndf.adapters import github, github_merge, github_queue, http
from ndf.adapters.github import GitHubError, MergeExpect, MergeOutcome, Pull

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


@pytest.mark.parametrize(
    ("node", "entry_at", "want", "sent"),
    [
        (_node(merged=True, queued=False), None, github_merge.Dequeued("merged", "m" * 40), False),
        (_node(queued=False, entry=None), None, github_merge.Dequeued("not_queued"), False),
        (_node(), None, github_merge.Dequeued("removed", None, AT), True),
        (_node(merged=None), None, github_merge.Dequeued("failed", cause="other"), False),
        (None, None, github_merge.Dequeued("failed", cause="other"), False),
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


def _graphql_error(*types: str, message: str = "断った（偽の失敗）") -> GitHubError:
    error = GitHubError(f"GraphQL の誤り: {message}")
    error.types = types
    return error


@pytest.mark.parametrize(
    ("error", "want"),
    [
        (GitHubError("502", status=502), "transient"),
        (GitHubError("届かない", unreached=True), "transient"),
        (GitHubError("二次の上限", status=403, retry_after=60.0, quota="graphql"), "transient"),
        (_graphql_error(message="Something went wrong while executing your query."), "transient"),
        (GitHubError("403", status=403), "permission"),
        (GitHubError("401", status=401), "permission"),
        (_graphql_error("FORBIDDEN"), "permission"),
        (_graphql_error("INSUFFICIENT_SCOPES"), "permission"),
        (_graphql_error("UNPROCESSABLE"), "other"),
        (GitHubError("404", status=404), "other"),
    ],
)
def test_a_failed_dequeue_names_the_cause_of_the_failure(error, want) -> None:
    """却下で外せなかった失敗の種類（`outputs.dequeue_cause`）。照会の失敗でも外す変更の失敗でも同じ分け方にする。"""
    assert _hub(Wire(error)).dequeue(7).cause == want
    assert _hub(Wire(_node(), _node(), leave_error=error)).dequeue(7).cause == want


def test_a_failed_dequeue_keeps_the_wait_of_a_limit() -> None:
    limit = GitHubError("一次の上限", status=403, retry_after=60.0, quota="graphql")
    assert _hub(Wire(limit)).dequeue(7).retry_after == 60.0
    assert _hub(Wire(_node(), _node(), leave_error=limit)).dequeue(7).retry_after == 60.0


def test_a_graphql_error_keeps_its_types(monkeypatch) -> None:
    """GraphQL の誤りの種類（`errors[].type`）を `GitHubError.types` に残す（権限の不足を見分ける）。"""
    errors = [SimpleNamespace(type="FORBIDDEN", message="Resource not accessible by integration")]
    failed = GraphQLFailed(SimpleNamespace(errors=errors, data=None))

    def refuse(_resp: Any) -> Any:
        raise failed

    hub = github.GitHub(REPO, github.client(auth="t"))
    raw = SimpleNamespace(raw_response=httpx.Response(200))
    monkeypatch.setattr(hub.api.graphql, "_request", lambda *_a: raw)
    monkeypatch.setattr(hub.api.graphql, "parse_graphql_response", refuse)
    with pytest.raises(GitHubError) as caught:
        hub.graphql(github_merge.DEQUEUE_MUTATION, {"id": "PR_7"})
    assert caught.value.types == ("FORBIDDEN",)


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


def test_the_send_guard_stops_a_send_to_a_moved_base() -> None:
    """送る直前の照らし合わせ（`send_guard`）は、読み直した PR のマージ先が決めたマージ先と違えば送らずに断りを投げる。"""
    moved = Pull(7, "open", False, HEAD, "feat/x", "develop", "", "clean", "octocat", "MEMBER")
    hub = SimpleNamespace(pull=lambda number: moved)
    github_queue.send_guard(hub, 7, "develop", HEAD)()
    with pytest.raises(github_merge.NotSent) as raised:
        github_queue.send_guard(hub, 7, "main", HEAD)()
    assert raised.value.outcome.kind == "refused" and not raised.value.outcome.merged


class _Sends:
    """`send_guarded` へ渡す GitHub の代わり。`pulls` は順に返す PR の読み取り（GitHubError なら投げる）。"""

    def __init__(self, pulls: list) -> None:
        self.pulls = pulls
        self.reads = 0

    def pull(self, number: int) -> Pull:
        got = self.pulls[min(self.reads, len(self.pulls) - 1)]
        self.reads += 1
        if isinstance(got, GitHubError):
            raise got
        return got

    def sending_once(self, before_send):
        hub = self

        class Once:
            def pull(self, number: int) -> Pull:
                return hub.pull(number)

            def send(self) -> None:
                before_send()

        return Once()


def _open_pull(merged: bool = False) -> Pull:
    return Pull(
        7,
        "closed" if merged else "open",
        merged,
        HEAD,
        "feat/x",
        "develop",
        "",
        "clean",
        "octocat",
        "MEMBER",
        merge_sha="m1" if merged else "",
    )


def test_a_merge_with_an_unknown_result_that_landed_is_not_sent_again(monkeypatch) -> None:
    """送ったマージが 5xx で結果が分からなくても、読み直した PR がマージ済みなら送り直さずにそのマージを返す。"""
    monkeypatch.setattr(github_queue, "pause", lambda seconds: None)
    hub = _Sends([_open_pull(), _open_pull(merged=True)])
    sent: list[int] = []

    def send(once) -> str:
        once.send()
        sent.append(1)
        raise GitHubError("502", status=502)

    assert (
        github_queue.send_guarded(
            hub, 7, github_queue.Destination("develop"), HEAD, send, github_queue.merged_onto(hub, 7, "develop", HEAD)
        )
        == "m1"
    )
    assert len(sent) == 1


def test_a_merge_with_an_unknown_result_that_landed_elsewhere_is_not_reported_as_merged(monkeypatch) -> None:
    """結果の分からないマージの後に読み直した PR が、決めたマージ先でないブランチへマージ済みなら、成功でなく断りを投げる。"""
    monkeypatch.setattr(github_queue, "pause", lambda seconds: None)
    elsewhere = _open_pull(merged=True)._replace(base_ref="main")
    hub = _Sends([_open_pull(), elsewhere])

    def send(once) -> str:
        once.send()
        raise GitHubError("502", status=502)

    with pytest.raises(github_merge.NotSent) as raised:
        github_queue.send_guarded(
            hub, 7, github_queue.Destination("develop"), HEAD, send, github_queue.merged_onto(hub, 7, "develop", HEAD)
        )
    assert not raised.value.outcome.merged and raised.value.outcome.kind == "refused"


def test_a_rate_limited_guard_read_is_returned_without_waiting(monkeypatch) -> None:
    """送る直前の照らし合わせが API の上限で読めなければ、待たずに送り直さず、回復までの秒を持つ失敗をそのまま返す。"""
    paused: list[float] = []
    monkeypatch.setattr(github_queue, "pause", paused.append)
    limited = GitHubError("上限", status=403, retry_after=1800.0, quota="graphql")
    hub = _Sends([limited])

    def send(once) -> str:
        once.send()
        return "m1"

    with pytest.raises(GitHubError) as raised:
        github_queue.send_guarded(
            hub, 7, github_queue.Destination("develop"), HEAD, send, github_queue.merged_onto(hub, 7, "develop", HEAD)
        )
    assert raised.value.retry_after == 1800.0 and paused == [] and hub.reads == 1


def test_a_merge_with_an_unknown_result_that_did_not_land_is_sent_again(monkeypatch) -> None:
    """結果の分からないマージがマージされていなければ、照らし合わせから送り直す。照らし合わせの一時的な失敗も送り直す。"""
    monkeypatch.setattr(github_queue, "pause", lambda seconds: None)
    hub = _Sends([GitHubError("503", status=503), _open_pull(), _open_pull(), _open_pull()])
    tries: list[int] = []

    def send(once) -> str:
        once.send()
        tries.append(1)
        if len(tries) == 1:
            raise GitHubError("502", status=502)
        return "m2"

    assert (
        github_queue.send_guarded(
            hub, 7, github_queue.Destination("develop"), HEAD, send, github_queue.merged_onto(hub, 7, "develop", HEAD)
        )
        == "m2"
    )
    assert len(tries) == 2


def test_an_enqueue_with_an_unknown_result_that_was_accepted_is_not_sent_again(monkeypatch) -> None:
    """キューへの追加が 5xx で結果が分からなくても、キューの状態を読んで決めたマージ先と HEAD の項目があれば送り直さない。"""
    monkeypatch.setattr(github_queue, "pause", lambda seconds: None)
    hub = _Sends([_open_pull()])
    node = {"isInMergeQueue": True, "merged": False, "baseRefName": "develop", "headRefOid": HEAD, "mergeQueueEntry": {"enqueuedAt": AT}}
    hub.repository = lambda query, variables=None: {"pullRequest": node}
    sent: list[int] = []

    def send(once) -> github_queue.Added:
        once.send()
        sent.append(1)
        raise GitHubError("502", status=502)

    got = github_queue.send_guarded(
        hub, 7, github_queue.Destination("develop"), HEAD, send, github_queue.queued_onto(hub, 7, "develop", HEAD)
    )
    # 照会で見つけた項目は、この要求が入れたか別の実行が入れたかが分からない（外す前に今の承認を確かめる側へ回す）
    assert got == github_queue.Added(AT, unsure=True) and len(sent) == 1


def test_an_enqueue_with_an_unknown_result_found_on_another_base_is_reported(monkeypatch) -> None:
    """結果の分からない追加の後、同じ HEAD が別のマージ先のキューにあれば、送り直さず、残っていることを断りで返す。"""
    monkeypatch.setattr(github_queue, "pause", lambda seconds: None)
    hub = _Sends([_open_pull()])
    node = {"isInMergeQueue": True, "merged": False, "baseRefName": "main", "headRefOid": HEAD, "mergeQueueEntry": {"enqueuedAt": AT}}
    hub.repository = lambda query, variables=None: {"pullRequest": node}
    sent: list[int] = []

    def send(once) -> github_queue.Added:
        once.send()
        sent.append(1)
        raise GitHubError("502", status=502)

    with pytest.raises(github_merge.NotSent) as raised:
        github_queue.send_guarded(
            hub, 7, github_queue.Destination("develop"), HEAD, send, github_queue.queued_onto(hub, 7, "develop", HEAD)
        )
    outcome = raised.value.outcome
    assert outcome.kind == github_merge.TARGET_MOVED and outcome.entry_at == AT and "main" in outcome.detail and len(sent) == 1


def test_a_send_is_not_repeated_after_the_approval_was_withdrawn(monkeypatch) -> None:
    """結果の分からない書き込みを送り直す前に今の設定と承認を照らし、止める結果があれば送り直さずに返す。"""
    monkeypatch.setattr(github_queue, "pause", lambda seconds: None)
    hub = _Sends([_open_pull()])
    sent: list[int] = []
    withdrawn = MergeOutcome(False, "refused", "承認が撤回された", HEAD)

    def send(once) -> str:
        once.send()
        sent.append(1)
        raise GitHubError("502", status=502)

    checked: list[int] = []

    def recheck(reader) -> MergeOutcome:
        checked.append(len(sent))  # 送り直す前（書き込みの順番を取る前）に照らす
        return withdrawn

    with pytest.raises(github_merge.NotSent) as raised:
        github_queue.send_guarded(hub, 7, github_queue.Destination("develop", recheck), HEAD, send, lambda: None)
    assert raised.value.outcome is withdrawn and len(sent) == 1 and checked == [1]


def test_a_failed_recheck_read_releases_the_send_order_and_retries(monkeypatch) -> None:
    """送り直す前の照らし合わせの読み取りが 5xx なら、照らし直し、承認が続いていれば送り直す。"""
    monkeypatch.setattr(github_queue, "pause", lambda seconds: None)
    hub = _Sends([_open_pull(), _open_pull(), _open_pull()])
    sent: list[int] = []
    reads: list[int] = []

    def send(once) -> str:
        once.send()
        sent.append(1)
        if len(sent) == 1:
            raise GitHubError("502", status=502)
        return "done"

    def recheck(reader) -> None:
        reads.append(1)
        if len(reads) == 1:
            raise GitHubError("503", status=503)
        return None

    assert github_queue.send_guarded(hub, 7, github_queue.Destination("develop", recheck), HEAD, send, lambda: None) == "done"
    assert len(sent) == 2 and len(reads) == 2


def test_a_retry_after_an_unread_first_guard_also_rechecks_the_approval(monkeypatch) -> None:
    """最初の照らし合わせが 5xx で読めず送らなかったときも、次の試行は送る前に今の設定と承認を照らす（待つ間の撤回で送らない）。"""
    monkeypatch.setattr(github_queue, "pause", lambda seconds: None)
    hub = _Sends([GitHubError("503", status=503), _open_pull()])
    sent: list[int] = []
    withdrawn = MergeOutcome(False, "refused", "承認が撤回された", HEAD)

    def send(once) -> str:
        once.send()
        sent.append(1)
        return "m1"

    with pytest.raises(github_merge.NotSent) as raised:
        github_queue.send_guarded(hub, 7, github_queue.Destination("develop", lambda reader: withdrawn), HEAD, send, lambda: None)
    assert raised.value.outcome is withdrawn and sent == []
