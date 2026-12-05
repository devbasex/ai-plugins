"""`GitHub.merge` の直前の確かめと、マージ先の設定の読み取り（#4409 の決定 3・決定 8）。

要求は `GitHub.rest`・`GitHub.graphql` の口で受け、数と順を確かめる（通信の層は `test_github.py` が見る）。
"""

from __future__ import annotations

from typing import Any, Callable, Optional

import pytest

from ndf.adapters import github
from ndf.adapters.github import FileAt, GitHubError, MergeExpect, MergeOutcome, Pull

import scenes

REPO = "o/r"
HEAD = "a" * 40
OTHER = "b" * 40
PATH = ".ndf/project.json"
METHODS = {("GET", f"/repos/{REPO}/rules/branches/main"): [], ("GET", f"/repos/{REPO}"): {"allow_merge_commit": True}}


def _pull(base: str = "main", head: str = HEAD) -> Pull:
    return Pull(7, "open", False, head, "sprint/x", base, "", "clean", "octocat", "OWNER")


class Wire:
    """`rest`・`graphql` の偽物。要求を `seen` に残し、応答は関数で決める。"""

    def __init__(
        self,
        verify: Optional[dict] = None,
        queue: Optional[dict] = None,
        put: Any = None,
        after: Optional[Pull] = None,
        viewer: Optional[dict] = None,
    ) -> None:
        self.seen: list[tuple[str, str]] = []
        self.dequeued_ids: list[str] = []
        # `graphql` が受けた `every_error`（要求ごと）
        self.every_error: list[bool] = []
        self.verify = verify if verify is not None else _verify_data()
        self.queue = queue
        self.put = put
        self.after = after
        self.viewer = viewer if viewer is not None else {"login": "octocat", "databaseId": 1}

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        self.seen.append((method, path))
        if method == "PUT":
            if isinstance(self.put, Exception):
                raise self.put
            return {"merged": True}
        if path == f"/repos/{REPO}/pulls/7":
            pr = self.after or _pull()
            return {
                "number": 7, "state": "open", "merged": False, "body": "", "mergeable_state": "clean",
                "head": {"sha": pr.head_sha, "ref": pr.head_ref}, "base": {"ref": pr.base_ref},
                "user": {"login": "octocat"}, "author_association": "OWNER",
            }  # fmt: skip
        if path == "/user":
            return {"login": "octocat"}
        return METHODS.get((method, path), {})

    def graphql(self, query: str, variables: dict[str, Any], every_error: bool = False) -> dict[str, Any]:
        self.every_error.append(every_error)
        name = "enqueue" if "enqueuePullRequest" in query else "dequeue" if "dequeuePullRequest" in query else "query"
        if name == "query" and "isMergeQueueEnabled" in query:
            name = "queue"
        elif name == "query" and "pullRequest" in query:
            name = "verify"
        elif name == "query" and "repository" not in query:
            name = "viewer"
        elif name == "query":
            name = "file"
        self.seen.append(("GRAPHQL", name))
        if name == "dequeue":
            self.dequeued_ids.append(variables["id"])
        if name == "queue":
            return {"repository": self.queue}
        if name == "verify":
            return {"repository": self.verify}
        if name == "viewer":
            return {"viewer": self.viewer}
        if name == "file":
            return {"viewer": self.viewer or None, "repository": {"nameWithOwner": REPO, "config": _at_tip("c1", "{}")}}
        return {}


def _at_tip(oid: str, text: str) -> dict:
    """`CONFIG_AT_TIP` の応答（マージ先の HEAD と、そのコミットの設定の blob）。"""
    return {"target": {"oid": "t" * 40, "file": {"object": {"oid": oid, "text": text}}}}


def _verify_data(base: str = "main", head: str = HEAD, oid: str = "c1", text: str = "{}", repo: str = REPO, in_queue: bool = False) -> dict:
    pr = {"baseRefName": base, "headRefOid": head, "id": "PR_7", "isInMergeQueue": in_queue, "merged": False}
    return {"nameWithOwner": repo, "pullRequest": pr, "config": _at_tip(oid, text)}


def _queue_data(base: str = "main", oid: str = "c1", in_queue: bool = False) -> dict:
    pr = {"baseRefName": base, "headRefOid": HEAD, "id": "PR_7", "isMergeQueueEnabled": True, "isInMergeQueue": in_queue}
    return {"nameWithOwner": REPO, "pullRequest": pr, "config": _at_tip(oid, "{}"), "mergeQueue": None}


def _hub(wire: Wire) -> github.GitHub:
    hub = github.GitHub(REPO, _client())
    object.__setattr__(hub, "rest", wire.rest)
    object.__setattr__(hub, "graphql", wire.graphql)
    return hub


def _client() -> Any:
    from githubkit import GitHub as Client

    return Client("t", http_cache=False, auto_retry=False)


def _expect(rejudge: Callable[..., Optional[MergeOutcome]] = lambda now, extra=(), **_: None, base: str = "main") -> MergeExpect:
    return MergeExpect(_pull(), base, HEAD, PATH, "c1", rejudge)


def _merge_without_expect_keeps_the_request_count():
    wire = Wire()
    out = _hub(wire).merge(7, expect_head=HEAD)
    assert out.merged
    assert [s[0] for s in wire.seen] == ["GET", "GET", "GET", "PUT"]


def _merge_with_expect_verifies_right_before_sending_and_does_not_reread_the_pull():
    wire = Wire()
    out = _hub(wire).merge(7, expect_head=HEAD, expect=_expect())
    assert out.merged
    # 最初の PR の読み直しは確かめへ移る（方式の問い合わせ 2 回の後、PUT の直前）
    assert wire.seen == [
        ("GET", f"/repos/{REPO}/rules/branches/main"),
        ("GET", f"/repos/{REPO}"),
        ("GRAPHQL", "verify"),
        ("PUT", f"/repos/{REPO}/pulls/7/merge"),
    ]


def _merge_refuses_when_the_pr_changed_after_the_verdict(verify, kind):
    """r1-6: マージ先か HEAD が動いたら `TARGET_MOVED`（呼び手が承認を取り直す）、ベースリポジトリが違えば `refused`。"""
    wire = Wire(verify=verify)
    out = _hub(wire).merge(7, expect_head=HEAD, expect=_expect())
    assert (out.merged, out.kind) == (False, kind)
    assert ("PUT", f"/repos/{REPO}/pulls/7/merge") not in wire.seen


def _changed_config_is_rejudged_from_the_same_response():
    texts: list[Optional[str]] = []

    def rejudge(now: Any, extra: Any = (), **_: Any) -> Optional[MergeOutcome]:
        texts.append(now.text)
        return MergeOutcome(False, "production_gate", "承認が要る", HEAD)

    wire = Wire(verify=_verify_data(oid="c2", text='{"x": 1}'))
    out = _hub(wire).merge(7, expect_head=HEAD, expect=_expect(rejudge))
    assert (out.merged, out.kind) == (False, "production_gate")
    assert texts == ['{"x": 1}']
    # 設定を読み直す要求を足さない
    assert [s for s in wire.seen if s[0] == "GRAPHQL"] == [("GRAPHQL", "verify")]
    assert ("PUT", f"/repos/{REPO}/pulls/7/merge") not in wire.seen


def _rejudged(now: Any, extra: Any = ()) -> Optional[MergeOutcome]:
    return MergeOutcome(False, "production_gate", "承認が要る", HEAD)


def _a_rejudged_stop_takes_a_queued_pr_out_of_the_queue():
    """r1-4: 直前の確かめで判定をやり直して止めるとき、確かめの応答でキューにある PR は外す（読み直しの要求を足さない）。"""
    wire = Wire(verify=_verify_data(oid="c2", in_queue=True))
    out = _hub(wire).merge(7, expect_head=HEAD, expect=_expect(_rejudged))
    assert (out.merged, out.kind) == (False, "production_gate")
    assert [s for s in wire.seen if s[0] == "GRAPHQL"] == [("GRAPHQL", "verify"), ("GRAPHQL", "dequeue")]


def _a_rejudged_stop_with_a_release_hook_leaves_the_entry_to_the_caller():
    """#5099 r1-1: 呼び手が外し方（`MergeExpect.release`）を渡したら、PR の ID だけで外さず、それを呼ぶ（承認と追加時刻を呼び手が確かめる）。"""
    called: list[object] = []
    verify = _verify_data(oid="c2", in_queue=True)
    verify["pullRequest"]["mergeQueueEntry"] = {"enqueuedAt": "2026-12-01T00:00:00Z"}
    wire = Wire(verify=verify)
    expect = _expect(_rejudged)._replace(release=called.append)
    out = _hub(wire).merge(7, expect_head=HEAD, expect=expect)
    assert (out.merged, out.kind) == (False, "production_gate")
    # 停止を決めた照会で読んだ項目の追加時刻を渡す（r2-2）
    assert called == ["2026-12-01T00:00:00Z"] and wire.dequeued_ids == [] and ("GRAPHQL", "dequeue") not in wire.seen


def _a_rejudged_stop_in_the_queue_state_takes_the_pr_out_of_the_queue():
    """r1-4: キューの状態の問い合わせで判定をやり直して止めるとき、既にキューにある PR は外す。"""
    queue = _queue_data(oid="c2", in_queue=True)
    wire = Wire(verify=_verify_data(), queue=queue, put=_queue_refusal())
    out = _hub(wire).merge(7, expect_head=HEAD, expect=_expect(_rejudged))
    assert (out.merged, out.kind) == (False, "production_gate")
    assert wire.seen[-1] == ("GRAPHQL", "dequeue") and ("GRAPHQL", "enqueue") not in wire.seen


def _changed_config_that_still_allows_the_merge_sends_it():
    wire = Wire(verify=_verify_data(oid="c2"))
    assert _hub(wire).merge(7, expect_head=HEAD, expect=_expect(lambda now, extra=(), **_: None)).merged


def _queue_refusal() -> GitHubError:
    return GitHubError("merge queue", 405)


def _queue_is_verified_in_the_same_request_and_reread_after_enqueue():
    wire = Wire(queue=_queue_data(), put=_queue_refusal())
    out = _hub(wire).merge(7, expect_head=HEAD, expect=_expect())
    assert (out.merged, out.kind) == (False, "ci_pending")
    assert [s for s in wire.seen if s[0] == "GRAPHQL"] == [("GRAPHQL", "verify"), ("GRAPHQL", "queue"), ("GRAPHQL", "enqueue")]
    assert wire.seen[-1] == ("GET", f"/repos/{REPO}/pulls/7")


def _queue_refuses_when_the_base_changed_before_enqueue():
    wire = Wire(queue=_queue_data(base="release"), put=_queue_refusal())
    out = _hub(wire).merge(7, expect_head=HEAD, expect=_expect())
    assert (out.merged, out.kind) == (False, github.github_merge.TARGET_MOVED)
    assert ("GRAPHQL", "enqueue") not in wire.seen


def _queue_dequeues_when_the_base_changed_after_enqueue():
    wire = Wire(queue=_queue_data(), put=_queue_refusal(), after=_pull(base="release"))
    out = _hub(wire).merge(7, expect_head=HEAD, expect=_expect())
    assert (out.merged, out.kind) == (False, github.github_merge.TARGET_MOVED)
    assert ("GRAPHQL", "dequeue") in wire.seen


def _a_verify_stop_takes_a_queued_pr_out_of_the_queue(changed, kind):
    """判定のやり直しに限らず、直前の確かめのどの停止でも、キューにある PR は確かめの応答の ID で外す。"""
    wire = Wire(verify=_verify_data(in_queue=True, **changed))
    out = _hub(wire).merge(7, expect_head=HEAD, expect=_expect())
    assert (out.merged, out.kind) == (False, kind)
    assert [s for s in wire.seen if s[0] == "GRAPHQL"] == [("GRAPHQL", "verify"), ("GRAPHQL", "dequeue")]
    assert wire.dequeued_ids == ["PR_7"]


def _a_queue_state_stop_leaves_the_queue_only_when_queued(in_queue, dequeued):
    wire = Wire(queue=_queue_data(base="release", in_queue=in_queue), put=_queue_refusal())
    out = _hub(wire).merge(7, expect_head=HEAD, expect=_expect())
    assert (out.merged, out.kind) == (False, github.github_merge.TARGET_MOVED)
    assert wire.dequeued_ids == dequeued
    assert ("GRAPHQL", "enqueue") not in wire.seen


def _a_queue_method_refusal_keeps_a_queued_pr_in_the_queue(verified):
    """キューから外すのは直前の確かめの停止だけ。方式の違いの断りは、キューにある PR を外さない。"""
    wire = Wire(queue=_queue_data(in_queue=True), put=_queue_refusal())
    out = _hub(wire).merge(7, expect_head=HEAD, method="merge", require_method=True, expect=_expect() if verified else None)
    assert (out.merged, out.kind) == (False, "refused")
    assert wire.dequeued_ids == []
    assert ("GRAPHQL", "enqueue") not in wire.seen


def _the_dequeue_after_enqueue_uses_the_queue_state_id():
    wire = Wire(queue=_queue_data(), put=_queue_refusal(), after=_pull(base="release"))
    _hub(wire).merge(7, expect_head=HEAD, expect=_expect())
    assert [s for s in wire.seen if s[0] == "GRAPHQL"][-2:] == [("GRAPHQL", "enqueue"), ("GRAPHQL", "dequeue")]
    assert wire.dequeued_ids == ["PR_7"]


def _dequeue_takes_out_only_a_queued_pr(verify, dequeued):
    wire = Wire(verify=verify)
    _hub(wire).dequeue(7)
    assert wire.dequeued_ids == dequeued
    assert wire.seen == [("GRAPHQL", "verify"), *[("GRAPHQL", "dequeue")] * len(dequeued)]


def _branch_file_reads_text_and_oid_with_the_repository_name():
    wire = Wire()
    got = _hub(wire).branch_file("main", PATH)
    assert got == FileAt(REPO, "{}", "c1", "t" * 40)
    assert wire.seen == [("GRAPHQL", "file")]


def _viewer_is_read_once():
    wire = Wire()
    hub = _hub(wire)
    assert hub.viewer() == github.Viewer("octocat", 1)
    assert hub.viewer() == github.Viewer("octocat", 1)
    assert wire.seen == [("GRAPHQL", "viewer")]


def _viewer_after_branch_file_sends_no_request(viewer, want):
    """r1-7・r2-5: マージ先の設定の読み取りが同じ要求で利用者を読むので、空だったときも利用者の読み取りの要求を増やさない。"""
    wire = Wire(viewer=viewer)
    hub = _hub(wire)
    hub.branch_file("main", PATH)
    assert hub.viewer() == want
    assert wire.seen == [("GRAPHQL", "file")]


@pytest.mark.parametrize(
    scenes.ARGS,
    [
        scenes.scene(_merge_without_expect_keeps_the_request_count, id="merge_without_expect_keeps_the_request_count"),
        scenes.scene(
            _merge_with_expect_verifies_right_before_sending_and_does_not_reread_the_pull,
            id="merge_with_expect_verifies_right_before_sending_and_does_not_reread_the_pull",
        ),
        *[
            scenes.scene(
                _merge_refuses_when_the_pr_changed_after_the_verdict,
                id=f"merge_refuses_when_the_pr_changed_after_the_verdict-{label}",
                verify=v,
                kind=k,
            )
            for label, v, k in zip(
                ["base-changed", "head-changed", "other-repo"],
                [_verify_data(base="release"), _verify_data(head=OTHER), _verify_data(repo="o/other")],
                [github.github_merge.TARGET_MOVED, github.github_merge.TARGET_MOVED, "refused"],
                strict=True,
            )
        ],
        scenes.scene(_changed_config_is_rejudged_from_the_same_response, id="changed_config_is_rejudged_from_the_same_response"),
        scenes.scene(_changed_config_that_still_allows_the_merge_sends_it, id="changed_config_that_still_allows_the_merge_sends_it"),
        scenes.scene(_a_rejudged_stop_takes_a_queued_pr_out_of_the_queue, id="a_rejudged_stop_takes_a_queued_pr_out_of_the_queue"),
        scenes.scene(
            _a_rejudged_stop_with_a_release_hook_leaves_the_entry_to_the_caller,
            id="a_rejudged_stop_with_a_release_hook_leaves_the_entry_to_the_caller",
        ),
        scenes.scene(
            _a_rejudged_stop_in_the_queue_state_takes_the_pr_out_of_the_queue,
            id="a_rejudged_stop_in_the_queue_state_takes_the_pr_out_of_the_queue",
        ),
        scenes.scene(
            _queue_is_verified_in_the_same_request_and_reread_after_enqueue,
            id="queue_is_verified_in_the_same_request_and_reread_after_enqueue",
        ),
        scenes.scene(_queue_refuses_when_the_base_changed_before_enqueue, id="queue_refuses_when_the_base_changed_before_enqueue"),
        scenes.scene(_queue_dequeues_when_the_base_changed_after_enqueue, id="queue_dequeues_when_the_base_changed_after_enqueue"),
        *[
            scenes.scene(
                _a_verify_stop_takes_a_queued_pr_out_of_the_queue,
                id=f"a_verify_stop_takes_a_queued_pr_out_of_the_queue-{label}",
                changed=c,
                kind=k,
            )
            for label, c, k in [
                ("base-changed", {"base": "release"}, github.github_merge.TARGET_MOVED),
                ("head-changed", {"head": OTHER}, github.github_merge.TARGET_MOVED),
                ("other-repo", {"repo": "o/other"}, "refused"),
            ]
        ],
        *[
            scenes.scene(
                _a_queue_state_stop_leaves_the_queue_only_when_queued,
                id=f"a_queue_state_stop_leaves_the_queue_only_when_queued-{label}",
                in_queue=q,
                dequeued=d,
            )
            for label, q, d in [("queued", True, ["PR_7"]), ("not-queued", False, [])]
        ],
        *[
            scenes.scene(
                _a_queue_method_refusal_keeps_a_queued_pr_in_the_queue,
                id=f"a_queue_method_refusal_keeps_a_queued_pr_in_the_queue-{label}",
                verified=v,
            )
            for label, v in [("with-expect", True), ("without-expect", False)]
        ],
        scenes.scene(_the_dequeue_after_enqueue_uses_the_queue_state_id, id="the_dequeue_after_enqueue_uses_the_queue_state_id"),
        *[
            scenes.scene(
                _dequeue_takes_out_only_a_queued_pr,
                id=f"dequeue_takes_out_only_a_queued_pr-{label}",
                verify=v,
                dequeued=d,
            )
            for label, v, d in [
                ("queued", _verify_data(in_queue=True), ["PR_7"]),
                ("not-queued", _verify_data(), []),
                ("no-pr", {"pullRequest": None}, []),
            ]
        ],
        scenes.scene(
            _branch_file_reads_text_and_oid_with_the_repository_name, id="branch_file_reads_text_and_oid_with_the_repository_name"
        ),
        scenes.scene(_viewer_is_read_once, id="viewer_is_read_once"),
        *[
            scenes.scene(
                _viewer_after_branch_file_sends_no_request,
                id=f"viewer_after_branch_file_sends_no_request-{label}",
                viewer=v,
                want=w,
            )
            for label, v, w in [
                ("read", {"login": "octocat", "databaseId": 1}, github.Viewer("octocat", 1)),
                ("empty", {}, github.Viewer("", 0)),
            ]
        ],
    ],
)
def test_merge_verification_scenes(request, scene, values):
    """GitHub.merge の直前の確かめとマージ先の設定の読み取りの場面（#4409 の決定 3・決定 8）。"""
    scenes.play(request, scene, values)


# --- 確かめの照会に、承認を省く送信の履歴の差分のバージョンの本文を並べる（#5133） ---


class _VersionWire(Wire):
    """確かめの照会の問い合わせ文を残し、`error` があれば誤りと一緒に `data` を返す（実行資源の上限などに当たった GitHub の応答）。"""

    def __init__(self, error: Optional[GitHubError] = None) -> None:
        verify = _verify_data()
        verify.update({"v0": {"file": {"object": {"text": "A"}}}, "v1": None})
        super().__init__(verify=verify)
        self.queries: list[str] = []
        self.error = error
        if error is not None:
            error.partial = {"repository": verify}

    def graphql(self, query: str, variables: dict[str, Any], every_error: bool = False) -> dict[str, Any]:
        if "pullRequest" in query and "isMergeQueueEnabled" not in query:
            self.queries.append(query)
            if self.error is not None:
                self.every_error.append(every_error)
                raise self.error
        return super().graphql(query, variables, every_error)


def _read_versions(wire: _VersionWire) -> tuple[MergeOutcome, list[tuple[Any, ...]]]:
    got: list[tuple[Any, ...]] = []

    def rejudge(now: Any, extra: Any = (), **_: Any) -> Optional[MergeOutcome]:
        got.append(tuple(extra))
        return None

    expect = _expect(rejudge)._replace(always=True, before_verify=lambda: ("c9", "c8"))
    return _hub(wire).merge(7, expect_head=HEAD, expect=expect), got


def test_5133_versions_are_read_in_the_same_verification_query() -> None:
    wire = _VersionWire()
    out, got = _read_versions(wire)
    assert out.merged and got == [("A", None)]
    assert len(wire.queries) == 1 and 'v0: object(oid: "c9")' in wire.queries[0] and 'v1: object(oid: "c8")' in wire.queries[0]


def test_5133_an_error_on_a_version_only_keeps_the_verification() -> None:
    """並べたバージョンの本文だけに誤りが返り、確認に要る項目が同じ応答にそろっていれば、そのバージョンを読めないバージョン（None）として続ける（打ち直さない）。"""
    error = GitHubError("resource limits")
    error.paths = (("repository", "v1", "file"),)
    wire = _VersionWire(error)
    out, got = _read_versions(wire)
    assert out.merged and got == [("A", None)] and len(wire.queries) == 1


@pytest.mark.parametrize("paths", [(None,), (("repository", "pullRequest"),), (("repository", "v1"), None), ()])
def test_5133_other_errors_stop_the_verification(paths) -> None:
    error = GitHubError("boom")
    error.paths = paths
    wire = _VersionWire(error)
    with pytest.raises(GitHubError):
        _read_versions(wire)
    assert ("PUT", f"/repos/{REPO}/pulls/7/merge") not in wire.seen


def test_5133_the_queue_state_query_carries_the_versions_too() -> None:
    """直接のマージを断られて打つキューの状態の照会も、同じバージョンの本文を並べて読む。履歴は読み直さない（`before_verify` は同じ値を返す）。"""
    queue = _queue_data()
    queue["v0"] = {"file": {"object": {"text": "B"}}}
    wire = Wire(queue=queue, put=GitHubError("merge queue", 405))
    got: list[tuple[Any, ...]] = []
    asked: list[int] = []

    def rejudge(now: Any, extra: Any = (), **_: Any) -> Optional[MergeOutcome]:
        got.append(tuple(extra))
        return None

    def before_verify() -> tuple[str, ...]:
        asked.append(1)
        return ("c9",)

    expect = _expect(rejudge)._replace(always=True, before_verify=before_verify)
    out = _hub(wire).merge(7, expect_head=HEAD, expect=expect)
    assert (out.merged, out.kind) == (False, "ci_pending")
    assert got and all(g == (None,) or g == ("B",) for g in got) and ("B",) in got


@pytest.mark.parametrize("drop", ["file", "pullRequest"])
def test_5133_a_partial_answer_without_the_current_config_stops(drop) -> None:
    """並べたバージョンの本文だけに誤りが返っても、今の設定の項目か PR が応答から欠けていれば（ファイルが無い応答と区別して）送らずに止まる。"""
    error = GitHubError("resource limits")
    error.paths = (("repository", "v1", "file"),)
    wire = _VersionWire(error)
    if drop == "file":
        del error.partial["repository"]["config"]["target"]["file"]
    else:
        del error.partial["repository"]["pullRequest"]
    with pytest.raises(GitHubError):
        _read_versions(wire)
    assert ("PUT", f"/repos/{REPO}/pulls/7/merge") not in wire.seen


def test_5133_a_partial_answer_for_a_missing_config_file_is_used() -> None:
    """今の設定のファイルが無い応答（`file` が null）は、項目の欠けた応答と違い、そろった応答として使う。"""
    error = GitHubError("resource limits")
    error.paths = (("repository", "v1", "file"),)
    wire = _VersionWire(error)
    error.partial["repository"]["config"]["target"]["file"] = None
    out, got = _read_versions(wire)
    assert out.merged and got == [("A", None)]


def test_5133_the_final_check_takes_every_error_into_account() -> None:
    """送信の直前の確かめの照会は、バージョンを並べるかによらず、`NOT_FOUND` を含むすべての誤りを受け取る（今の設定の誤りを見落とさない）。"""
    wire = _VersionWire()
    _read_versions(wire)
    assert wire.every_error[-1] is True
    plain = Wire()
    _hub(plain).merge(7, expect_head=HEAD, expect=_expect())
    assert plain.every_error == [True]
    unchecked = Wire()
    _hub(unchecked).merge(7, expect_head=HEAD)
    assert True not in unchecked.every_error


def test_5133_a_version_whose_file_failed_under_a_returned_node_is_unread() -> None:
    """誤りが `v0.file` を指せば、親の節点が返っても読めなかったバージョンとして渡す。誤りの無い `file: null` は読めたものとする。"""
    error = GitHubError("resource limits")
    error.paths = (("repository", "v0", "file"),)
    wire = _VersionWire(error)
    error.partial["repository"]["v0"] = {"file": None}
    error.partial["repository"]["v1"] = {"file": None}
    seen: list[Any] = []

    def rejudge(now: Any, extra: Any = (), unread: Any = ()) -> Optional[MergeOutcome]:
        seen.append(tuple(unread))
        return None

    expect = _expect(rejudge)._replace(always=True, before_verify=lambda: ("c9", "c8"))
    assert _hub(wire).merge(7, expect_head=HEAD, expect=expect).merged
    assert seen == [(0,)]


@pytest.mark.parametrize(("approved", "dequeued"), [(True, []), (False, ["PR_7"])])
def test_5133_a_queued_entry_with_a_valid_approval_is_kept(approved, dequeued) -> None:
    """送信の直前の確かめで止めても、キューにある項目に有効な承認があると確かめられれば（`keep_queue`）外さない。無ければ外す。"""
    wire = Wire(verify=_verify_data(in_queue=True))
    stop = MergeOutcome(False, github.github_merge.TARGET_MOVED, "moved", HEAD, keep_queue=lambda at: approved)
    expect = _expect(lambda now, extra=(), **_: stop)._replace(always=True)
    out = _hub(wire).merge(7, expect_head=HEAD, expect=expect)
    assert out.kind == github.github_merge.TARGET_MOVED and wire.dequeued_ids == dequeued


def test_5133_an_entry_queued_again_while_the_approval_is_read_is_not_removed() -> None:
    """項目の承認を読む間に同じ PR が入れ直されたら（追加時刻が違えば）、外さない。照らすのは確かめの照会で読んだ追加時刻である。"""
    verify = _verify_data(in_queue=True)
    verify["pullRequest"]["mergeQueueEntry"] = {"enqueuedAt": "2026-06-01T00:00:00Z"}
    wire = Wire(verify=verify)
    asked: list[Optional[str]] = []

    def keep(at: Optional[str]) -> bool:
        asked.append(at)
        verify["pullRequest"]["mergeQueueEntry"] = {"enqueuedAt": "2026-06-01T00:05:00Z"}
        return False

    stop = MergeOutcome(False, github.github_merge.TARGET_MOVED, "moved", HEAD, keep_queue=keep)
    _hub(wire).merge(7, expect_head=HEAD, expect=_expect(lambda now, extra=(), **_: stop)._replace(always=True))
    assert asked == ["2026-06-01T00:00:00Z"] and wire.dequeued_ids == []


def test_5133_a_failed_verification_still_removes_a_queued_pull() -> None:
    """確かめの照会が今の設定を読めずに失敗しても、同じ応答で PR がキューにあると分かれば外し、外したことを失敗の文面に添える。"""
    error = GitHubError("config not found")
    error.paths = (("repository", "config"),)
    error.partial = {"repository": {"nameWithOwner": REPO, "pullRequest": _verify_data(in_queue=True)["pullRequest"]}}
    wire = Wire()

    def fail(query: str, variables: dict[str, Any], every_error: bool = False) -> dict[str, Any]:
        if "dequeuePullRequest" not in query and "pullRequest(number" in query:
            raise error
        return Wire.graphql(wire, query, variables, every_error)

    hub = _hub(wire)
    object.__setattr__(hub, "graphql", fail)
    with pytest.raises(GitHubError, match="キューにあった PR を外した"):
        hub.merge(7, expect_head=HEAD, expect=_expect())
    assert wire.dequeued_ids == ["PR_7"]
    # NDF だけで照らす経路（`release`）では、PR の ID で外さず、部分応答の追加時刻を渡して項目と承認の確かめを任せる
    error.args = ("config not found",)
    released: list[Optional[str]] = []
    with pytest.raises(GitHubError, match="確かめを読めなかったので送らない"):
        hub.merge(7, expect_head=HEAD, expect=_expect()._replace(release=released.append))
    assert wire.dequeued_ids == ["PR_7"] and released == [github.github_merge.entry_of(error.partial["repository"]["pullRequest"])]


def test_5133_the_approval_of_an_entry_is_not_checked_outside_the_queue() -> None:
    """PR がキューに無ければ、項目の承認を確かめない（照会を増やさない）。"""
    asked: list[int] = []

    def keep(at: Optional[str]) -> bool:
        asked.append(1)
        return True

    wire = Wire()
    stop = MergeOutcome(False, github.github_merge.TARGET_MOVED, "moved", HEAD, keep_queue=keep)
    _hub(wire).merge(7, expect_head=HEAD, expect=_expect(lambda now, extra=(), **_: stop)._replace(always=True))
    assert asked == [] and wire.dequeued_ids == []


def test_5133_versions_that_could_not_be_read_are_passed_to_the_rejudge() -> None:
    """誤りで読めなかったバージョン（節点が null）の位置を判定し直しへ渡す。ファイルが無いバージョン（`file` が null）は含めない。"""
    error = GitHubError("resource limits")
    error.paths = (("repository", "v1"),)
    wire = _VersionWire(error)
    error.partial["repository"]["v0"] = {"file": None}
    seen: list[Any] = []

    def rejudge(now: Any, extra: Any = (), unread: Any = ()) -> Optional[MergeOutcome]:
        seen.append((tuple(extra), tuple(unread)))
        return None

    expect = _expect(rejudge)._replace(always=True, before_verify=lambda: ("c9", "c8"))
    assert _hub(wire).merge(7, expect_head=HEAD, expect=expect).merged
    assert seen == [((None, None), (1,))]
