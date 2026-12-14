"""マージキューへの追加を GitHub が断ったときの結果（`github_queue.put_in_queue`。#6045）。ネットワークへ出ない。"""

from __future__ import annotations

import httpx
import pytest

from ndf.adapters import github, github_merge, github_queue

from ._github_helpers import RouteServer, hub, pull_json

REPO = "devbasex/ai-plugins"
HEAD = "2bb66a6c14a618cbac108b61737ad49cfb1ac48b"


def _refused_enqueue(refusal: httpx.Response, *after: dict) -> RouteServer:
    """REST のマージを 405 で、キューへの追加を `refusal` で断り、その後の PR の読み取りに `after` を順に返す。"""
    node = {"id": "PR_7", "isMergeQueueEnabled": True, "isInMergeQueue": False, "baseRefName": "develop", "headRefOid": HEAD}
    state = {"data": {"repository": {"pullRequest": node, "mergeQueue": {"configuration": {"mergeMethod": "SQUASH"}}}}}
    return RouteServer({
        ("GET", f"/repos/{REPO}/rules/branches/develop"): [httpx.Response(200, json=[])],
        ("GET", f"/repos/{REPO}"): [httpx.Response(200, json={"allow_squash_merge": True})],
        ("GET", f"/repos/{REPO}/pulls/7"): [httpx.Response(200, json=p) for p in (pull_json(HEAD), *after)],
        ("PUT", f"/repos/{REPO}/pulls/7/merge"): [httpx.Response(405, json={"message": "merge queue"})],
        ("POST", "/graphql"): [httpx.Response(200, json=state), refusal],
    })  # fmt: skip


def _graphql_error(message: str, kind: str = "UNPROCESSABLE") -> httpx.Response:
    return httpx.Response(200, json={"data": None, "errors": [{"type": kind, "message": message}]})


ENQUEUE_CONFLICT = "Pull request has merge conflicts and Pull request not in mergeable state"


@pytest.mark.parametrize(
    ("states", "kind", "behind", "paused"),
    [
        (["dirty"], "base_conflict", False, []),
        (["behind"], "not_ci", True, []),
        (["unknown", "unknown", "dirty"], "base_conflict", False, [1.0, 4.0]),
        (["unknown"], "unknown", False, [1.0, 4.0, 9.0]),  # 計算が終わらなければ回数の上限で止める
    ],
)
@pytest.mark.parametrize("onto", [False, True])
def test_refused_enqueue_is_classified_from_merge_state(
    monkeypatch: pytest.MonkeyPatch, states: list[str], kind: str, behind: bool, paused: list[float], onto: bool
) -> None:
    # #6045: CI を待つ間に衝突した PR は、キューへの追加を GraphQL の誤りで断られる。PR を読み直して種類を返す
    waits: list[float] = []
    monkeypatch.setattr(github_queue, "pause", waits.append)
    after = [pull_json(HEAD, mergeable_state=s) for s in states]
    # `merge_onto` は送る直前の照らし合わせで PR をもう 1 回読む
    server = _refused_enqueue(_graphql_error(ENQUEUE_CONFLICT), *([pull_json(HEAD)] if onto else []), *after)
    client = hub(REPO, server)
    if onto:
        out = client.merge_onto(7, github_merge.Onto("develop", HEAD, "squash", queue_only=True))
    else:
        out = client.merge(7)
    assert (out.merged, out.kind, out.behind) == (False, kind, behind)
    assert ENQUEUE_CONFLICT in out.detail and waits == paused


@pytest.mark.parametrize(
    "refusal",
    [
        httpx.Response(502, json={"message": "bad gateway"}),
        httpx.Response(401, json={"message": "Bad credentials"}),
        _graphql_error("You have exceeded a secondary rate limit"),
        _graphql_error("Resource not accessible by integration", "FORBIDDEN"),
        _graphql_error("Something went wrong while executing your query"),
        httpx.ConnectError("届かない"),
    ],
    ids=["5xx", "401", "limit", "forbidden", "transient", "unreached"],
)
def test_enqueue_failures_other_than_refusals_still_raise(refusal: httpx.Response | Exception) -> None:
    server = _refused_enqueue(httpx.Response(200), pull_json(HEAD, mergeable_state="dirty"))

    def handler(request: httpx.Request) -> httpx.Response:
        if b"enqueuePullRequest" not in request.content:
            return server(request)
        if isinstance(refusal, Exception):
            raise refusal
        return refusal

    with pytest.raises(github.GitHubError):
        hub(REPO, handler).merge(7)
    assert len(server.sent("GET")) == 3  # PR・ブランチの規則・リポジトリの設定だけ。断りの後の読み直しはしない
