"""ブランチの merge queue に入っている PR を GitHub の GraphQL で読む（版上げの衝突の確かめが使う）。

読む項目とページの上限はここが持ち、呼び手は PR の番号と head の SHA の組を受ける。ページを読む処理は `github_queue.entry_nodes`
が持ち、1 ページの件数と `entries` と `pageInfo` の解釈は、キューの検査（`release_config.read_queue_group`）と共有する
`github_queue` の `entries_selection`・`read_page` を使う（PR 5197 の r5-9）。
"""

from __future__ import annotations

from typing import Any, Protocol

from ndf.adapters import github_queue
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.github_pulls import text_of

QUEUE_PAGES = 10  # `heads` が読むページの上限


class GraphQLHub(Protocol):
    """読むのに要る `GitHub` の部分（`owner/name` のリポジトリと、GraphQL の 1 回の要求）。"""

    repo: str

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]: ...


def heads(hub: GraphQLHub, branch: str) -> list[tuple[int, str]]:
    """ブランチ `branch` の merge queue の PR の番号と head の SHA（キューの並び）。全ページを先頭から順に読む。

    キューの無いブランチ（`mergeQueue` が null）は空。`QUEUE_PAGES` ページで読み切れなければ `GitHubError`。
    """
    nodes, complete = github_queue.entry_nodes(hub, branch, QUEUE_PAGES, "pullRequest { number headRefOid }")
    if not complete:
        raise GitHubError(f"本番ブランチ {branch} の merge queue を {QUEUE_PAGES} ページで読み切れない")
    return [(int(n["pullRequest"]["number"]), text_of(n["pullRequest"]["headRefOid"])) for n in nodes]
