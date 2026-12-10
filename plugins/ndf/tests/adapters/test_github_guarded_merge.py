"""承認に結び付いた通常のマージ（`MergeExpect.guard`）が、送る直前に保護を確かめてから送る手順（#4990 の Task 4）。

`GitHub.merge` を直接呼び、githubkit のクライアントへ渡した GitHub の代役でネットワークへ出ずに確かめる。
判定の中身（必須チェック・レビュー・マージの状態の表）は `test_github_guard.py` が確かめる。
"""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Optional

import httpx
import pytest
from githubkit import GitHub as Client
from githubkit.throttling import BaseThrottler

from ndf.adapters import github, github_guard, github_guarded_merge, github_merge, github_queue, write_gate
from ndf.adapters.github_guard import Guard
from ndf.adapters.github_merge import MergeExpect, MergeOutcome
from ndf.adapters.github_pulls import Pull

HEAD, OTHER, TIP, MOVED, MERGE_SHA, TEST_MERGE = ("a" * 40, "b" * 40, "c" * 40, "d" * 40, "e" * 40, "f" * 40)
CONFIG_OID = "c1"
NOW = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run(name: str, conclusion: str = "SUCCESS", rid: int = 1) -> dict:
    return {"databaseId": rid, "name": name, "status": "COMPLETED", "conclusion": conclusion, "completedAt": NOW, "isRequired": False}


def _page(nodes: list, cursor: Optional[str] = None) -> dict:
    return {"pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor}, "nodes": nodes}


def _suite(runs: list, sid: int = 1, workflow: int = 1, cursor: Optional[str] = None) -> dict:
    return {
        "id": f"S{sid}",
        "databaseId": sid,
        "createdAt": NOW,
        "app": {"databaseId": 15368},
        "workflowRun": {"event": "pull_request", "workflow": {"databaseId": workflow}},
        "checkRuns": _page(runs, cursor),
    }


def _commit(oid: str, suites: list, cursor: Optional[str] = None) -> dict:
    return {"oid": oid, "checkSuites": _page(suites, cursor), "status": None}


class Server:
    """承認に結び付いた通常のマージが読み書きする GitHub の代役。属性を書き換えて場面を作り、要求は `log` に順に残る。"""

    def __init__(self) -> None:
        self.log: list[str] = []
        self.lock = threading.Lock()
        self.rules: list[dict] = []
        self.rule_status = 200
        self.branch: dict = {"protected": False, "protection": {"enabled": False}}
        self.branch_status = 200
        self.protection: Optional[dict] = None
        self.tip = TIP
        self.head, self.base = HEAD, "main"
        self.updated = "2026-12-01T00:00:00Z"
        self.test_merge: Optional[str] = TEST_MERGE
        self.merged = False
        self.draft, self.merge_state, self.decision = False, "CLEAN", None
        self.in_queue = False
        self.queue_enabled: Optional[bool] = False
        self.suites: list[dict] = [_suite([_run("ci")])]
        self.suites_cursor: Optional[str] = None
        self.next_suites: dict[str, list[dict]] = {}
        self.next_runs: dict[str, list[dict]] = {}
        self.reviews: list[dict] = []
        self.graphql_errors: Optional[list[dict]] = None
        self.merge_replies: list[Callable[[], httpx.Response]] = []
        self.on_page: Optional[Callable[[], None]] = None
        self.page_queries: list[str] = []
        self.sent: list[dict] = []
        self.dequeued: list[str] = []

    def count(self, entry: str) -> int:
        return self.log.count(entry)

    def land(self, base: str = "main", head: str = HEAD) -> None:
        self.merged, self.base, self.head = True, base, head

    def _pin(self) -> dict:
        return {
            "baseRefName": self.base,
            "headRefOid": self.head,
            "updatedAt": self.updated,
            "potentialMergeCommit": {"oid": self.test_merge} if self.test_merge else None,
        }

    def _ref(self) -> dict:
        return {"target": {"oid": self.tip}, "branchProtectionRule": self.protection}

    def _first(self) -> dict:
        merge_commit = _commit(self.test_merge, self.suites, self.suites_cursor) if self.test_merge else None
        pull = {
            **self._pin(),
            "id": "PR_7",
            "isInMergeQueue": self.in_queue,
            "mergeQueueEntry": {"enqueuedAt": NOW} if self.in_queue else None,
            "potentialMergeCommit": merge_commit,
            "isDraft": self.draft,
            "mergeStateStatus": self.merge_state,
            "reviewDecision": self.decision,
            "merged": self.merged,
            "mergeCommit": {"oid": MERGE_SHA} if self.merged else None,
            "commits": {"nodes": [{"commit": _commit(self.head, [])}]},
            "latestOpinionatedReviews": _page(self.reviews),
        }
        return {
            "nameWithOwner": "o/r",
            "pullRequest": pull,
            "protection": self._ref(),
            "config": {"target": {"oid": self.tip, "file": {"object": {"oid": CONFIG_OID, "text": "{}"}}}},
        }

    def _graphql(self, body: dict) -> httpx.Response:
        query, variables = body["query"], body["variables"]
        if "dequeuePullRequest" in query:
            self.log.append("dequeue")
            self.dequeued.append(variables["id"])
            return httpx.Response(200, json={"data": {"dequeuePullRequest": {"mergeQueueEntry": None}}})
        if "reviewDecision" in query:
            self.log.append("guarded")
            payload: dict = {"data": {"repository": self._first()}}
            if self.graphql_errors is not None:
                payload["errors"] = self.graphql_errors
            return httpx.Response(200, json=payload)
        if "isMergeQueueEnabled" in query:
            self.log.append("queue_state")
            if self.queue_enabled is None:
                return httpx.Response(502, json={"message": "bad gateway"})
            node = {"id": "PR_7", "isMergeQueueEnabled": self.queue_enabled, "isInMergeQueue": False, "baseRefName": "main"}
            return httpx.Response(200, json={"data": {"repository": {"pullRequest": node, "mergeQueue": None}}})
        self.log.append("page")
        self.page_queries.append(query)
        if self.on_page is not None:
            self.on_page()
        repo: dict = {"pullRequest": self._pin(), "protection": {"target": {"oid": self.tip}}}
        data: dict = {"repository": repo}
        if "node(id:" in query:
            data["node"] = {"checkRuns": _page(self.next_runs[variables["suite"]])}
        elif "object(oid:" in query:
            cursor = query.split('after: "')[1].split('"')[0]
            repo["object"] = _commit(TEST_MERGE, self.next_suites[cursor])
        else:
            repo["pullRequest"]["latestOpinionatedReviews"] = _page([])
        return httpx.Response(200, json={"data": data})

    def _pull_json(self) -> dict:
        return {
            "number": 7,
            "state": "closed" if self.merged else "open",
            "merged": self.merged,
            "body": "",
            "mergeable_state": self.merge_state.lower(),
            "merge_commit_sha": MERGE_SHA if self.merged else None,
            "head": {"sha": self.head, "ref": "release/x"},
            "base": {"ref": self.base},
            "user": {"login": "octocat"},
            "author_association": "OWNER",
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        with self.lock:
            if path == "/graphql":
                return self._graphql(json.loads(request.content))
            if path == "/repos/o/r":
                return httpx.Response(200, json={})
            if path == "/repos/o/r/rules/branches/main":
                self.log.append("rules")
                if self.rule_status != 200 and "guarded" in self.log:  # 方式の選択の読み取りは通す
                    return httpx.Response(self.rule_status, json={"message": "no"})
                page = int(dict(request.url.params).get("page", "1"))
                return httpx.Response(200, json=self.rules[(page - 1) * 100 : page * 100])
            if path == "/repos/o/r/branches/main":
                self.log.append("branch")
                return httpx.Response(self.branch_status, json=self.branch)
            if path == "/repos/o/r/pulls/7":
                self.log.append("pull")
                return httpx.Response(200, json=self._pull_json())
            assert (method, path) == ("PUT", "/repos/o/r/pulls/7/merge")
            self.log.append("merge")
            self.sent.append(json.loads(request.content))
            if self.merge_replies:
                return self.merge_replies.pop(0)()
            self.land()
            return httpx.Response(200, json={"sha": MERGE_SHA, "merged": True})


class _Waiting(BaseThrottler):
    """書き込みの順番を待つ間を作る throttler。マージの要求の順番を渡す前に `during` を呼ぶ。"""

    def __init__(self, during: Callable[[], None]) -> None:
        self.during = during

    @contextmanager
    def acquire(self, request: httpx.Request) -> Iterator[None]:
        if request.method == "PUT":
            self.during()
        yield

    async def async_acquire(self, request: httpx.Request):  # pragma: no cover - 同期のクライアントだけを使う
        raise NotImplementedError


def _hub(server: Server, **client: Any) -> github.GitHub:
    api = Client("t", transport=httpx.MockTransport(server), http_cache=False, auto_retry=False, **client)
    return github.GitHub("o/r", api)


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(github_queue, "pause", lambda seconds: None)


def _pull() -> Pull:
    return Pull(7, "open", False, HEAD, "release/x", "main", "", "clean", "octocat", "OWNER")


def _expect(server: Server, *, guard: Optional[Guard] = None, rejudge: Any = None, record: Any = None) -> MergeExpect:
    def sent_record() -> Optional[MergeOutcome]:
        server.log.append("record")
        return None

    return MergeExpect(
        pull=_pull(),
        base="main",
        head=HEAD,
        config_path=".ndf/project.json",
        config_oid=CONFIG_OID,
        rejudge=rejudge if rejudge is not None else (lambda *_a, **_k: None),
        always=True,
        guard=guard if guard is not None else Guard("merge", False, TIP),
        record_send=record if record is not None else sent_record,
    )


def _merge(server: Server, expect: Optional[MergeExpect] = None, method: str = "merge", **client: Any) -> MergeOutcome:
    expect = expect if expect is not None else _expect(server)
    return _hub(server, **client).merge(7, expect_head=HEAD, method=method, require_method=True, expect=expect)


def _required(*names: str) -> dict:
    return {"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": n} for n in names]}}


def _assert_not_sent(server: Server, out: MergeOutcome, kind: str) -> None:
    assert (out.merged, out.kind) == (False, kind), out
    assert server.sent == [] and server.dequeued == []


def test_4990_a_guarded_merge_records_then_checks_then_sends_the_approved_method_and_head() -> None:
    server = Server()
    out = _merge(server)
    assert out.merged and out.merge_sha == MERGE_SHA and out.already == "", out
    assert server.sent == [{"sha": HEAD, "merge_method": "merge"}]
    steps = [e for e in server.log if e in ("record", "guarded", "merge", "page")]
    assert steps == ["record", "guarded", "merge"]
    # 規則の一覧とブランチの GET は、順番の中の照会の後に読み、要求より前にそろう（保護の無い `direct` でも）
    turn = server.log[server.log.index("guarded") : server.log.index("merge")]
    assert sorted(turn[1:]) == ["branch", "rules"]


def test_4990_the_rules_are_read_once_per_attempt_and_only_in_the_turn() -> None:
    server = Server()
    assert _merge(server).merged
    assert server.count("rules") == 1 and server.log.index("rules") > server.log.index("guarded")


def test_4990_a_method_that_a_rule_does_not_allow_is_refused_by_the_protection_after_the_approval() -> None:
    server = Server()
    server.rules = [{"type": "pull_request", "parameters": {"allowed_merge_methods": ["squash"]}}]
    judged: list[int] = []

    def rejudge(*_a: Any, **_k: Any) -> Optional[MergeOutcome]:
        judged.append(1)
        return None

    out = _merge(server, _expect(server, rejudge=rejudge))
    _assert_not_sent(server, out, "refused")
    assert "squash" in out.detail and judged == [1]


def test_4990_a_head_given_by_the_caller_that_differs_from_the_approved_one_is_refused_before_the_record() -> None:
    server = Server()
    expect = _expect(server)
    out = _hub(server).merge(7, expect_head=OTHER, method="merge", require_method=True, expect=expect)
    _assert_not_sent(server, out, "refused")
    assert "record" not in server.log and "guarded" not in server.log


def test_4990_a_guard_without_a_send_record_stops_before_the_query() -> None:
    server = Server()
    out = _merge(server, _expect(server)._replace(record_send=None))
    _assert_not_sent(server, out, "unknown")
    assert "guarded" not in server.log and "rules" not in server.log


@pytest.mark.parametrize(("base", "head"), [("develop", HEAD), ("main", OTHER)], ids=["other-base", "other-head"])
def test_4990_a_pull_read_as_merged_elsewhere_before_the_record_is_refused(base, head) -> None:
    server = Server()
    merged = _pull()._replace(merged=True, base_ref=base, head_sha=head, merge_sha=MERGE_SHA)
    out = _merge(server, _expect(server)._replace(pull=merged))
    _assert_not_sent(server, out, "refused")
    assert "record" not in server.log


class _Unlocked(BaseThrottler):
    """送信のロックを取れずに進んだ順番（I5）を作る throttler。最初の `unlocked` 回だけ `missed` の順番を渡す。"""

    def __init__(
        self, unlocked: int, missed: write_gate.SendLock = write_gate.SendLock(False, True, "lock を 60 秒待っても取れない")
    ) -> None:
        self.unlocked, self.missed = unlocked, missed

    @contextmanager
    def acquire(self, request: httpx.Request) -> Iterator[None]:
        if request.method != "PUT":
            yield
            return
        held = write_gate._SEND_HELD.set(write_gate.HELD if self.unlocked <= 0 else self.missed)
        self.unlocked -= 1
        try:
            yield
        finally:
            write_gate._SEND_HELD.reset(held)

    async def async_acquire(self, request: httpx.Request):  # pragma: no cover - 同期のクライアントだけを使う
        raise NotImplementedError


def test_4990_a_turn_without_the_send_lock_is_not_checked_nor_sent_and_is_taken_again() -> None:
    server = Server()
    out = _merge(server, throttler=_Unlocked(1))
    assert out.merged and len(server.sent) == 1
    assert server.count("guarded") == 1 and server.count("record") == 1


def test_4990_a_send_lock_that_is_never_held_does_not_send() -> None:
    server = Server()
    with pytest.raises(github.GitHubError):
        _merge(server, throttler=_Unlocked(github_queue.SEND_TRIES))
    assert server.sent == [] and "guarded" not in server.log


def test_4990_a_send_lock_that_cannot_be_used_stops_at_once_with_the_reason(monkeypatch) -> None:
    server = Server()
    pauses: list[float] = []
    monkeypatch.setattr(github_queue, "pause", pauses.append)
    denied = write_gate.SendLock(False, False, "write-gate.send.lock を取れない（Permission denied）")
    out = _merge(server, throttler=_Unlocked(github_queue.SEND_TRIES, denied))
    _assert_not_sent(server, out, "unknown")
    assert "Permission denied" in out.detail and pauses == [] and "guarded" not in server.log


def test_4990_a_later_page_of_check_suites_does_not_ask_for_the_statuses_again() -> None:
    query = github_guard.commit_suites_query(TEST_MERGE, "c1")
    assert "checkSuites" in query and "contexts" not in query and "isRequired(pullRequestNumber" in query.split("checkRuns")[1]


def test_4990_a_method_other_than_the_approved_one_stops_before_the_record() -> None:
    server = Server()
    out = _merge(server, method="squash")
    _assert_not_sent(server, out, github_merge.METHOD_REFUSED)
    assert "record" not in server.log and "guarded" not in server.log


def test_4990_a_record_that_cannot_be_written_stops_before_the_query() -> None:
    server = Server()
    stop = MergeOutcome(False, "unknown", "記録を書けない", HEAD)
    out = _merge(server, _expect(server, record=lambda: stop))
    assert out == stop and server.sent == [] and "guarded" not in server.log


@pytest.mark.parametrize(
    ("change", "kind"),
    [
        (lambda s: setattr(s, "head", OTHER), github_merge.TARGET_MOVED),
        (lambda s: setattr(s, "base", "develop"), github_merge.TARGET_MOVED),
        (lambda s: setattr(s, "draft", True), "not_ci"),
        (lambda s: setattr(s, "merge_state", "DIRTY"), "base_conflict"),
    ],
    ids=["head", "base", "draft", "dirty"],
)
def test_4990_a_change_found_in_the_turn_is_not_sent(change, kind) -> None:
    server = Server()
    change(server)
    _assert_not_sent(server, _merge(server), kind)


def test_4990_an_approval_withdrawn_after_the_first_check_is_stopped_in_the_turn() -> None:
    """I1（決定 4）: 送信の記録の後に承認が取り消されると、順番の中の再検査が止める。"""
    server = Server()
    stale = MergeOutcome(False, "approval_stale", "却下された", HEAD)
    out = _merge(server, _expect(server, rejudge=lambda *_a, **_k: stale if "record" in server.log else None))
    _assert_not_sent(server, out, "approval_stale")


def test_4990_a_base_that_moved_after_the_up_to_date_check_stops_a_strict_merge() -> None:
    """I1（決定 5）: マージの状態が clean でも、本番の先頭が動いていれば送らない。"""
    server = Server()
    server.tip = MOVED
    out = _merge(server, _expect(server, guard=Guard("merge", True, TIP)))
    _assert_not_sent(server, out, github_merge.TARGET_MOVED)


def test_4990_a_direct_merge_stops_when_a_rule_requires_up_to_date() -> None:
    server = Server()
    server.rules = [
        {"type": "required_status_checks", "parameters": {"required_status_checks": [], "strict_required_status_checks_policy": True}}
    ]
    out = _merge(server)
    _assert_not_sent(server, out, "refused")
    assert "strict" in out.detail


def test_4990_a_required_check_on_the_second_page_of_rules_is_read() -> None:
    server = Server()
    server.rules = [{"type": "deletion"} for _ in range(100)] + [_required("e2e")]
    out = _merge(server)
    _assert_not_sent(server, out, "not_ci")
    assert "e2e" in out.detail


@pytest.mark.parametrize("rows", [250, 200], ids=["more-pages", "the-last-page-is-full"])
def test_4990_a_rule_list_that_does_not_end_within_the_page_limit_is_unknown(monkeypatch, rows) -> None:
    monkeypatch.setattr(github, "_page_cap", lambda name: 2)
    server = Server()
    server.rules = [{"type": "deletion"} for _ in range(rows)]
    out = _merge(server)
    _assert_not_sent(server, out, "unknown")
    # 順番の中の上限の 2 ページだけ。3 ページ目も、事前の方式の確かめの読み取りも無い
    assert server.count("rules") == 2


@pytest.mark.parametrize("failing", ["rule_status", "branch_status"])
def test_4990_rules_that_cannot_be_read_by_permission_are_unknown(failing) -> None:
    server = Server()
    if failing == "branch_status":
        server.branch_status = 403
    else:
        server.rule_status = 403
        server.branch_status = 502
    _assert_not_sent(server, _merge(server), "unknown")


def test_4990_a_5xx_on_the_rules_releases_the_turn_and_reads_again(monkeypatch) -> None:
    server = Server()
    server.branch_status = 502
    pauses: list[float] = []

    def pause(seconds: float) -> None:
        pauses.append(seconds)
        server.branch_status = 200

    monkeypatch.setattr(github_queue, "pause", pause)
    out = _merge(server)
    assert out.merged and len(server.sent) == 1 and pauses == [1.0]
    assert server.count("guarded") == 2


def test_4990_a_rule_added_while_waiting_for_the_turn_is_seen() -> None:
    server = Server()

    def add() -> None:
        server.rules = [{"type": "workflows", "parameters": {}}]

    out = _merge(server, throttler=_Waiting(add))
    _assert_not_sent(server, out, "refused")
    assert "workflows" in out.detail


def test_4990_a_protection_that_the_query_does_not_return_is_unknown() -> None:
    server = Server()
    server.branch = {"protected": True, "protection": {"enabled": True, "required_status_checks": {"contexts": ["ci"]}}}
    _assert_not_sent(server, _merge(server), "unknown")


def _two_pages(server: Server) -> None:
    server.suites_cursor = "c1"
    server.next_suites = {"c1": [_suite([_run("e2e", "FAILURE", rid=2)], sid=2, workflow=2)]}
    server.rules = [_required("ci", "e2e")]


def test_4990_results_on_the_second_page_are_read_by_the_commit_of_the_first_page() -> None:
    server = Server()
    _two_pages(server)
    out = _merge(server)
    _assert_not_sent(server, out, "not_ci")
    assert "e2e" in out.detail and f'object(oid: "{TEST_MERGE}")' in server.page_queries[0]


def test_4990_a_passing_second_page_sends() -> None:
    server = Server()
    _two_pages(server)
    server.next_suites = {"c1": [_suite([_run("e2e", rid=2)], sid=2, workflow=2)]}
    assert _merge(server).merged and server.count("page") == 1


def test_4990_the_check_runs_of_a_suite_are_read_to_the_last_page() -> None:
    server = Server()
    server.suites = [_suite([_run("ci")], cursor="r1")]
    server.next_runs = {"S1": [_run("e2e", "FAILURE", rid=2)]}
    server.rules = [_required("ci", "e2e")]
    out = _merge(server)
    _assert_not_sent(server, out, "not_ci")


@pytest.mark.parametrize(
    "move",
    [
        lambda s: setattr(s, "head", OTHER),
        lambda s: setattr(s, "tip", MOVED),
        lambda s: setattr(s, "test_merge", OTHER),
        lambda s: setattr(s, "updated", "2026-12-02T00:00:00Z"),
    ],
    ids=["head", "base_tip", "test_merge", "updated_at"],
)
def test_4990_a_pull_that_moves_between_pages_is_not_sent(move) -> None:
    server = Server()
    _two_pages(server)
    server.on_page = lambda: move(server)
    _assert_not_sent(server, _merge(server), github_merge.TARGET_MOVED)


def test_4990_pages_over_the_limit_are_unknown(monkeypatch) -> None:
    monkeypatch.setattr(github_guarded_merge, "_connection_cap", lambda: 1)
    server = Server()
    _two_pages(server)
    _assert_not_sent(server, _merge(server), "unknown")


def test_4990_an_error_on_the_protection_only_is_unknown_and_keeps_the_queue() -> None:
    server = Server()
    server.in_queue = True
    server.graphql_errors = [{"message": "denied", "type": "FORBIDDEN", "path": ["repository", "protection", "branchProtectionRule"]}]
    _assert_not_sent(server, _merge(server), "unknown")


def test_4990_a_pull_already_merged_in_the_turn_is_not_judged_nor_sent() -> None:
    server = Server()
    server.land()
    server.test_merge = None

    def rejudge(*_a: Any, **_k: Any) -> Optional[MergeOutcome]:
        raise AssertionError("マージ済みの PR は判定し直さない")

    out = _merge(server, _expect(server, rejudge=rejudge))
    assert (out.merged, out.already, out.merge_sha) == (True, github_merge.ALREADY_IN_TURN, MERGE_SHA), out
    assert server.sent == [] and "rules" not in server.log[server.log.index("guarded") :]


@pytest.mark.parametrize(("base", "head"), [("develop", HEAD), ("main", OTHER)], ids=["other-base", "other-head"])
def test_4990_a_pull_merged_elsewhere_in_the_turn_is_refused(base, head) -> None:
    server = Server()
    server.land(base, head)
    _assert_not_sent(server, _merge(server), "refused")


def _reply(status: int, then: Callable[[], None] = lambda: None) -> Callable[[], httpx.Response]:
    def reply() -> httpx.Response:
        then()
        return httpx.Response(status, json={"message": "not mergeable"})

    return reply


def test_4990_an_approval_withdrawn_after_a_5xx_stops_before_the_resend() -> None:
    server = Server()
    server.merge_replies = [_reply(502)]
    stale = MergeOutcome(False, "approval_stale", "却下された", HEAD)
    out = _merge(server, _expect(server, rejudge=lambda *_a, **_k: stale if server.sent else None))
    assert out == stale and len(server.sent) == 1


def test_4990_a_5xx_that_did_not_merge_is_checked_and_sent_again() -> None:
    server = Server()
    server.merge_replies = [_reply(502)]
    assert _merge(server).merged
    assert len(server.sent) == 2 and server.count("guarded") == 2 and server.count("record") == 1


def test_4990_a_5xx_that_did_merge_returns_settled_without_a_resend() -> None:
    server = Server()
    server.merge_replies = [_reply(502, server.land)]
    out = _merge(server)
    assert (out.merged, out.already, out.merge_sha) == (True, github_merge.ALREADY_SETTLED, MERGE_SHA), out
    assert len(server.sent) == 1


@pytest.mark.parametrize("status", [502, 405, 409])
@pytest.mark.parametrize(("base", "head"), [("develop", HEAD), ("main", OTHER)], ids=["other-base", "other-head"])
def test_4990_a_merge_elsewhere_after_a_failed_request_is_refused(status, base, head) -> None:
    server = Server()
    server.merge_replies = [_reply(status, lambda: server.land(base, head))]
    out = _merge(server)
    assert (out.merged, out.kind) == (False, "refused"), out
    assert "queue_state" not in server.log and len(server.sent) == 1


@pytest.mark.parametrize("status", [405, 409])
def test_4990_a_refusal_after_another_run_merged_is_a_rejected_success(status) -> None:
    server = Server()
    server.merge_replies = [_reply(status, server.land)]
    out = _merge(server)
    assert (out.merged, out.already, out.merge_sha) == (True, github_merge.ALREADY_REJECTED, MERGE_SHA), out
    assert "queue_state" not in server.log


def _after_merge(server: Server) -> list[str]:
    return server.log[server.log.index("merge") + 1 :]


def test_4990_a_405_with_a_queue_is_refused_without_enqueueing() -> None:
    """I2: キューへ切り替えない。"""
    server = Server()
    server.queue_enabled = True
    server.merge_replies = [_reply(405)]
    out = _merge(server)
    assert (out.merged, out.kind) == (False, "refused") and "merge-queue" in out.detail
    assert _after_merge(server) == ["pull", "queue_state"]


@pytest.mark.parametrize("enabled", [False, None], ids=["no-queue", "unreadable"])
def test_4990_a_405_without_a_queue_is_classified_as_before(enabled) -> None:
    server = Server()
    server.queue_enabled = enabled
    server.merge_replies = [_reply(405, lambda: setattr(server, "merge_state", "BLOCKED"))]
    out = _merge(server)
    assert (out.merged, out.kind) == (False, "not_ci") and "merge-queue" not in out.detail
    assert _after_merge(server).count("pull") == 1


def test_4990_a_409_is_classified_from_a_single_read() -> None:
    server = Server()
    server.merge_replies = [_reply(409, lambda: setattr(server, "head", OTHER))]
    out = _merge(server)
    assert (out.merged, out.kind, out.head_sha) == (False, "refused", OTHER)
    assert _after_merge(server) == ["pull"]


def test_4990_a_merge_without_a_guard_asks_the_plain_query_and_sends_when_blocked() -> None:
    """9（決定 6）: フラグの無い送り方は、足した項目を読まず、ページも読まず、blocked でも送る。"""
    server = Server()
    server.merge_state = "BLOCKED"
    queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/graphql":
            queries.append(json.loads(request.content)["query"])
            return httpx.Response(200, json={"data": {"repository": server._first()}})
        return server(request)

    api = Client("t", transport=httpx.MockTransport(handler), http_cache=False, auto_retry=False)
    expect = _expect(server)._replace(guard=None, record_send=None)
    out = github.GitHub("o/r", api).merge(7, expect_head=HEAD, method="merge", expect=expect)
    assert out.merged and len(queries) == 1
    assert "reviewDecision" not in queries[0] and "checkSuites" not in queries[0]
    assert "branch" not in server.log


def test_4990_a_5xx_while_rereading_the_approval_releases_the_turn_and_reads_again() -> None:
    server = Server()
    calls: list[int] = []

    def rejudge(*_a: Any, **_k: Any) -> Optional[MergeOutcome]:
        calls.append(1)
        if len(calls) == 1:
            raise github.GitHubError("502", status=502)
        return None

    assert _merge(server, _expect(server, rejudge=rejudge)).merged
    assert len(calls) == 2 and len(server.sent) == 1


def test_4990_reading_gives_a_rejudge_that_reads_through_the_reader_and_keeps_the_verdict() -> None:
    from ndf.core import merge_approval
    from ndf.domains.release import merge_rejudge

    first, reader = _hub(Server()), _hub(Server())
    target = merge_approval.MergeTarget("o/r", 7, "main", HEAD)
    rejudge = merge_rejudge.Rejudge(first, _pull(), target, merge_rejudge.Verdict.UNKNOWN, "alice")
    other = rejudge.reading(reader)
    assert other is not rejudge and other._hub is reader and rejudge._hub is first
    # 承認を求めない設定へ変わった判定し直しは、写しで呼んでも元の `verdict` に残る
    assert other(github_merge.FileAt("o/r", None, None)) is None
    assert rejudge.verdict == other.verdict and rejudge.approved_by == "alice"


def test_4990_a_client_with_the_http_cache_reads_the_rules_in_parallel_and_sends() -> None:
    """製品のクライアントは ETag のキャッシュを使う。並行の 2 本の読み取りがキャッシュを通っても送れる。"""
    server = Server()
    api = Client("t", transport=httpx.MockTransport(server), http_cache=True, auto_retry=False)
    out = github.GitHub("o/r", api).merge(7, expect_head=HEAD, method="merge", require_method=True, expect=_expect(server))
    assert out.merged and len(server.sent) == 1


def test_4990_an_approval_is_rechecked_even_when_the_expectation_does_not_ask_for_it() -> None:
    server = Server()
    stale = MergeOutcome(False, "approval_stale", "却下された", HEAD)
    expect = _expect(server, rejudge=lambda *_a, **_k: stale)._replace(always=False)
    _assert_not_sent(server, _merge(server, expect), "approval_stale")


def test_4990_a_missing_required_review_is_not_sent_even_when_github_says_clean() -> None:
    """条件 11: 保護を迂回できるアカウントには GitHub が clean を返しうるので、レビューの一覧を NDF が数えて止める。"""
    server = Server()
    server.rules = [{"type": "pull_request", "parameters": {"required_approving_review_count": 1}}]
    out = _merge(server)
    _assert_not_sent(server, out, "not_ci")
    assert "承認が 0 件" in out.detail
