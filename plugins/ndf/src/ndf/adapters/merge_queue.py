"""ブランチの merge queue に入っている PR を GitHub の GraphQL で読む（版上げの衝突の確かめが使う）。

通信の形（クエリ・ページの上限・`entries` と `pageInfo` の解釈）はここだけが持ち、呼び手は PR の番号と head の SHA の組を受ける。
"""

from __future__ import annotations

from typing import Any, Protocol

from ndf.adapters.github_limits import GitHubError
from ndf.adapters.github_pulls import text_of

# entries を 1 ページ（100 件）ずつ読むクエリの外枠（`nodes` の中身は呼び手が選ぶ）と、`heads` が読むページの上限
_QUEUE_QUERY = (
    "query($owner: String!, $name: String!, $branch: String!, $after: String) { repository(owner: $owner, name: $name) {"
    " mergeQueue(branch: $branch) { entries(first: 100, after: $after) { pageInfo { hasNextPage endCursor }"
    " nodes { %s } } } } }"
)
QUEUE_PAGES = 10


class GraphQLHub(Protocol):
    """読むのに要る `GitHub` の部分（`owner/name` のリポジトリと、GraphQL の 1 回の要求）。"""

    repo: str

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]: ...


def entry_nodes(hub: GraphQLHub, branch: str, pages: int, fields: str) -> tuple[list[dict], bool]:
    """ブランチ `branch` のキューの項目の節点（`nodes { fields }`）を先頭から `pages` ページまで読み、（節点, 読み切ったか）を返す。
    キューが無ければ（`mergeQueue` が null）空で読み切った。"""
    owner, _, name = hub.repo.partition("/")
    query = _QUEUE_QUERY % fields
    nodes: list[dict] = []
    after = None
    for _ in range(pages):
        data = hub.graphql(query, {"owner": owner, "name": name, "branch": branch, "after": after})
        repo = data.get("repository") if isinstance(data, dict) else None
        if not isinstance(repo, dict):
            raise GitHubError(f"{hub.repo} を GraphQL で読めない（repository が null。リポジトリが無いか、権限が無い）")
        queue = repo.get("mergeQueue")
        if queue is None:
            return [], True
        entries = queue["entries"]
        nodes += entries["nodes"]
        page = entries["pageInfo"]
        if not page["hasNextPage"]:
            return nodes, True
        after = page["endCursor"]
    return nodes, False


def heads(hub: GraphQLHub, branch: str) -> list[tuple[int, str]]:
    """ブランチ `branch` の merge queue の PR の番号と head の SHA（キューの並び）。全ページを先頭から順に読む。

    キューの無いブランチ（`mergeQueue` が null）は空。`QUEUE_PAGES` ページで読み切れなければ `GitHubError`。
    """
    nodes, complete = entry_nodes(hub, branch, QUEUE_PAGES, "pullRequest { number headRefOid }")
    if not complete:
        raise GitHubError(f"本番ブランチ {branch} の merge queue を {QUEUE_PAGES} ページで読み切れない")
    return [(int(n["pullRequest"]["number"]), text_of(n["pullRequest"]["headRefOid"])) for n in nodes]
