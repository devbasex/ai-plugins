"""GitHub の GraphQL の問い合わせ文と、その応答の読み取り（`ndf.adapters.github.GitHub` が使う）。

送受信はしない。マージ先の設定・token の利用者・番号ごとのエイリアス・Issue の一覧・head の開いた PR・公開範囲の問い合わせを持つ。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ndf.adapters.github_pulls import PER_PAGE, PULL_FIELDS, graphql_string, text_of


# マージ先の設定の読み取りに、token の利用者の login とアカウント ID（`viewer`）も同じ 1 回の要求で載せる（承認の証跡の書き手を照らす。#4409）
def branch_file_query(body: str = "") -> str:
    """マージ先の設定を読む問い合わせ文。`body` は `repository` の下へ並べて載せる選択（空なら載せない）。"""
    extra = f" {body}" if body else ""
    return (
        "query($owner: String!, $name: String!, $expr: String!) { viewer { login databaseId } repository(owner: $owner, name: $name) {"
        f" nameWithOwner object(expression: $expr) {{ ... on Blob {{ oid text }} }}{extra} }} }}"
    )


BRANCH_FILE = branch_file_query()
# token の利用者の login だけを読む問い合わせ。REST の `/user` と違い、GitHub App のインストールトークンと Actions の
# `GITHUB_TOKEN` でもボットの login を返す
VIEWER = "query { viewer { login databaseId } }"
# リポジトリの公開範囲（GraphQL の `visibility`）。読めないリポジトリは UNKNOWN で、公開でないとして扱う
PUBLIC, UNKNOWN = "PUBLIC", "UNKNOWN"


def alias(i: int) -> str:
    """1 回のクエリの中の `i` 番目のエイリアスの名前（`a0`・`a1`…）。"""
    return f"a{i}"


def aliased_query(aliases: dict[str, str]) -> str:
    body = " ".join(f"{alias}: {selection}" for alias, selection in aliases.items())
    return f"query($owner: String!, $name: String!) {{ repository(owner: $owner, name: $name) {{ {body} }} }}"


def issue_filter(labels: Sequence[str], state: str) -> dict[str, Any]:
    """Issue の絞り込みの変数（`count_issues`・`issue_numbers`）。ラベルが無ければ null で渡し、絞り込まない。"""
    return {"labels": list(labels) if labels else None, "states": [state]}


# Issue の番号の 1 ページ（`GitHub.issue_numbers`）
ISSUE_PAGE = (
    "query($owner: String!, $name: String!, $labels: [String!], $states: [IssueState!], $after: String) {"
    f" repository(owner: $owner, name: $name) {{ issues(labels: $labels, states: $states, first: {PER_PAGE}, after: $after) {{"
    " totalCount pageInfo { hasNextPage endCursor } nodes { number } } } }"
)

# head のブランチの開いた PR の 1 ページ（`GitHub.open_pulls_of_head`。新しい順。`$base` が null ならマージ先で絞らない）。1 ブランチ専用の照会なので、
# フォークの同名ブランチが先に並んでも往復が増えないよう、上限の件数（`PER_PAGE`）で読む
OPEN_HEAD_PAGE = (
    "query($owner: String!, $name: String!, $head: String!, $base: String, $after: String) {"
    f" repository(owner: $owner, name: $name) {{ pullRequests(headRefName: $head, baseRefName: $base, states: [OPEN], first: {PER_PAGE},"
    f" after: $after, orderBy: {{field: CREATED_AT, direction: DESC}}) {{ pageInfo {{ hasNextPage endCursor }} nodes {{ {PULL_FIELDS} }} }} }} }}"
)


def visibility_query(repos: Sequence[str]) -> str:
    """リポジトリごとの `visibility` を、最上位のエイリアス（`a0`・`a1`…）で 1 回に読むクエリ。"""
    parts = []
    for i, repo in enumerate(repos):
        owner, name = repo.split("/", 1)
        parts.append(f"{alias(i)}: repository(owner: {graphql_string(owner)}, name: {graphql_string(name)}) {{ visibility }}")
    return "query { " + " ".join(parts) + " }"


def visibility_of(data: Any, i: int) -> str:
    """`visibility_query` の応答の `i` 番目のリポジトリの公開範囲（大文字）。読めなければ `UNKNOWN`。"""
    node = data[alias(i)] if isinstance(data, dict) and alias(i) in data else None
    return text_of(node["visibility"]).upper() if isinstance(node, dict) else UNKNOWN
