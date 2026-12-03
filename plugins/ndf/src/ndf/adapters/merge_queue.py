"""ブランチの merge queue に入っている PR を GitHub の GraphQL で読む（版上げの衝突の確かめが使う）。

通信の形（クエリ・ページの上限）はここが持ち、呼び手は PR の番号と head の SHA の組を受ける。1 ページの件数と `entries` と
`pageInfo` の解釈は、キューの検査（`release_config.read_queue_group`）と共有する `github_queue` の `entries_selection`・`read_page`
を使う（PR 5197 の r5-9）。
"""

from __future__ import annotations

from typing import Any, Protocol

from ndf.adapters.github import GitHubError, text_of
from ndf.adapters.github_queue import entries_selection, read_page

# 読むページの上限
QUEUE_PAGES = 10

_QUEUE_QUERY = (
    "query($owner: String!, $name: String!, $branch: String!, $after: String) { repository(owner: $owner, name: $name) {"
    f" mergeQueue(branch: $branch) {{ {entries_selection('pullRequest { number headRefOid }')} }} }} }}"
)


class GraphQLHub(Protocol):
    """読むのに要る `GitHub` の部分（`owner/name` のリポジトリと、GraphQL の 1 回の要求）。"""

    repo: str

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]: ...


def heads(hub: GraphQLHub, branch: str) -> list[tuple[int, str]]:
    """ブランチ `branch` の merge queue の PR の番号と head の SHA（キューの並び）。全ページを先頭から順に読む。

    キューの無いブランチ（`mergeQueue` が null）は空。`QUEUE_PAGES` ページで読み切れなければ `GitHubError`。
    """
    owner, _, name = hub.repo.partition("/")
    nodes: list[dict] = []
    after = None
    for _ in range(QUEUE_PAGES):
        data = hub.graphql(_QUEUE_QUERY, {"owner": owner, "name": name, "branch": branch, "after": after})
        queue = data["repository"]["mergeQueue"]
        if queue is None:
            return []
        got, after = read_page(queue["entries"])
        nodes += got
        if after is None:
            return [(int(n["pullRequest"]["number"]), text_of(n["pullRequest"]["headRefOid"])) for n in nodes]
    raise GitHubError(f"本番ブランチ {branch} の merge queue を {QUEUE_PAGES} ページで読み切れない")
