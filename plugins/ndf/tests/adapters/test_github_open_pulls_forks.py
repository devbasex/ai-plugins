"""`GitHub.open_pulls_of_head` の `forks`（フォークの同名ブランチの PR も候補に数える。#5133）。"""

from __future__ import annotations

import httpx

from ._github_helpers import graphql_pull_node, hub

HEAD = "2bb66a6c14a618cbac108b61737ad49cfb1ac48b"


def test_5133_open_pulls_of_head_counts_fork_pulls_when_asked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        nodes = [{**graphql_pull_node(n, "OPEN", False, HEAD, f"b{n}", None), "isCrossRepository": n == 7} for n in (7, 5)]
        conn = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}
        return httpx.Response(200, json={"data": {"repository": {"pullRequests": conn}}})

    got = hub("devbasex/ai-plugins", handler)
    assert [(p.number, p.cross_repository) for p in got.open_pulls_of_head("x", enough=2, forks=True)] == [(7, True), (5, False)]
    assert [p.number for p in got.open_pulls_of_head("x", enough=2)] == [5]
