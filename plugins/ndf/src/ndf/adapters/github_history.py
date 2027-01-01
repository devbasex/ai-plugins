"""Issue の題と本文の編集の履歴と、コメントを編集した人の読み取り（GraphQL。#7580）。

REST は編集した人も前のバージョンも返さないので、GraphQL の `userContentEdits`（本文とコメントのバージョン。新しい順で、いちばん古いバージョンは作成したときの文）と
`RenamedTitleEvent`（題の変更。古い順）から読む。返すのは GitHub の応答の節点のままで、意味は `domains/run/issue_history` が決める。
"""

from __future__ import annotations

from typing import Any, Optional

from ndf.adapters.github import GitHub, GitHubError
from ndf.adapters.github_pulls import CREATED_AT
from ndf.contracts import limits

# 書いた人。退会した人は節点が null になる
_WHO = "{ login " + " ".join(f"... on {kind} {{ databaseId }}" for kind in ("User", "Bot", "Mannequin", "Organization")) + " }"
_TITLES = f"timelineItems(first: 100, itemTypes: [RENAMED_TITLE_EVENT]%s) {{ pageInfo {{ hasNextPage endCursor }} nodes {{ ... on RenamedTitleEvent {{ createdAt actor {_WHO} previousTitle currentTitle }} }} }}"
_EDITS = f"userContentEdits(first: %d%s) {{ pageInfo {{ hasNextPage endCursor }} nodes {{ editedAt deletedAt editor {_WHO} %s }} }}"
# コメントの 1 ページ。編集した人の全員と、いちばん古いバージョン（書いたときの文）を添える
_COMMENTS = (
    "comments(first: 100%s) { pageInfo { hasNextPage endCursor } nodes {"
    f" databaseId createdAt lastEditedAt body author {_WHO}"
    f" edits: userContentEdits(first: 100) {{ total: totalCount nodes {{ editor {_WHO} }} }}"
    " oldest: userContentEdits(last: 1) { nodes { deletedAt diff } } } }"
)
# 編集の履歴の 1 ページの件数。バージョンごとの全文（本文は 6 万字まで）を読むときは小さくする
_LIGHT, _WITH_TEXTS = 100, 20


def _issue_node(hub: GitHub, number: int, fields: str, after: str = "") -> dict[str, Any]:
    head = "query($owner: String!, $name: String!, $number: Int!%s) { repository(owner: $owner, name: $name) { issue(number: $number) { %s } } }"
    variables = {"number": int(number), **({"after": after} if after else {})}
    found = hub.repository(head % (", $after: String!" if after else "", fields), variables)["issue"]
    if found is None:
        raise GitHubError(f"{hub.repo} の Issue #{int(number)} を読めない（無いか、権限が無い）")
    return dict(found)


def _all_nodes(hub: GitHub, number: int, first: dict[str, Any], selection: str) -> list[dict[str, Any]]:
    """1 ページ目 `first` から始めて、一覧の節点をすべて読む。`selection` は続きのページの選択（`%s` に続きの位置が入る）。"""
    conn, nodes = first, list(first["nodes"])
    pages = int(limits.value("github.list-pages", "count"))
    for _ in range(pages - 1):
        if not conn["pageInfo"]["hasNextPage"]:
            return nodes
        conn = _issue_node(hub, number, f"page: {selection % ', after: $after'}", conn["pageInfo"]["endCursor"])["page"]
        nodes += conn["nodes"]
    if conn["pageInfo"]["hasNextPage"]:
        raise hub.too_many_pages(f"Issue #{int(number)} の履歴かコメントが", pages, "github.list-pages")
    return nodes


def read_history(hub: GitHub, number: int, texts: bool) -> dict[str, Any]:
    """Issue の作成者・更新の時刻・題・本文と、題の変更 `titles`（古い順）・本文のバージョン `edits`（新しい順）。`texts` が偽なら、バージョンの全文（`diff`）を読まない。"""
    edits = _EDITS % (_WITH_TEXTS if texts else _LIGHT, "%s", "diff" if texts else "")
    fields = f"createdAt updatedAt title body lastEditedAt author {_WHO} titles: {_TITLES % ''} edits: {edits % ''}"
    found = _issue_node(hub, number, fields)
    return {**found, "titles": _all_nodes(hub, number, found["titles"], _TITLES), "edits": _all_nodes(hub, number, found["edits"], edits)}


def last_reopened_at(hub: GitHub, number: int) -> Optional[str]:
    """Issue が最後に開き直された時刻（ISO 8601）。一度も開き直されていなければ None。"""
    fields = "reopened: timelineItems(last: 1, itemTypes: [REOPENED_EVENT]) { nodes { ... on ReopenedEvent { createdAt } } }"
    nodes = _issue_node(hub, number, fields)["reopened"]["nodes"]
    return str(nodes[0][CREATED_AT]) if nodes else None


def read_newest_issue(hub: GitHub) -> None:
    """Issue を読む照会が今通るかを確かめる。通らなければ `GitHubError`。"""
    query = (
        "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { issues(last: 1) { nodes { number title } } } }"
    )
    hub.repository(query)


def read_comments(hub: GitHub, number: int) -> list[dict[str, Any]]:
    """Issue のコメントを古い順にすべて。"""
    return _all_nodes(hub, number, _issue_node(hub, number, _COMMENTS % "")["comments"], _COMMENTS)
