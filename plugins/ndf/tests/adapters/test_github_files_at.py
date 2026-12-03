"""`GitHub.files_at`（複数のコミットの 1 ファイルの本文を `github.graphql-batch` 件ごとの照会で読む。#5133）。"""

from __future__ import annotations

import re
from typing import Any

from ndf.adapters import github, github_pulls

PATH = ".ndf/project.json"
A, B = "a" * 40, "b" * 40


class Wire:
    def __init__(self, repository: dict[str, Any]) -> None:
        self.repository, self.seen = repository, []

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        self.seen.append((query, variables))
        return {"repository": self.repository}


def _hub(wire: Wire) -> github.GitHub:
    from githubkit import GitHub as Client

    hub = github.GitHub("o/r", Client("t", http_cache=False, auto_retry=False))
    object.__setattr__(hub, "graphql", wire.graphql)
    return hub


def _file(text: str) -> dict[str, Any]:
    return {"file": {"object": {"text": text}}}


def test_files_at_returns_the_texts_in_the_order_given_with_one_query() -> None:
    wire = Wire({"a0": _file("旧"), "a1": _file("新")})
    assert _hub(wire).files_at([A, B], PATH) == ["旧", "新"]
    assert len(wire.seen) == 1
    assert f'object(oid: "{A}")' in wire.seen[0][0] and f'file(path: "{PATH}")' in wire.seen[0][0]


def test_files_at_selects_a_repeated_commit_once_and_keeps_the_order() -> None:
    wire = Wire({"a0": _file("旧"), "a1": _file("新")})
    assert _hub(wire).files_at([A, B, A], PATH) == ["旧", "新", "旧"]
    assert wire.seen[0][0].count("object(oid:") == 2


def test_files_at_gives_none_for_a_missing_file_or_commit_and_no_query_for_no_commits() -> None:
    wire = Wire({"a0": {"file": None}, "a1": None})
    assert _hub(wire).files_at([A, B], PATH) == [None, None]
    empty = Wire({})
    assert _hub(empty).files_at([], PATH) == [] and empty.seen == []


class _BySha(Wire):
    """照会に載ったコミットごとに、そのコミットを本文とする応答を返す（分けた照会のどれにどのコミットが載っても応答を返す）。"""

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        self.seen.append((query, variables))
        return {"repository": {a: _file(sha) for a, sha in re.findall(r'(a\d+): object\(oid: "([0-9a-f]+)"\)', query)}}


def test_files_at_splits_commits_by_the_graphql_batch_and_returns_every_text(monkeypatch) -> None:
    """`github.graphql-batch`（100 件）を超える 101 件は 2 回に分けて読み、全件の本文を渡した順に返す。
    GitHub は 1,000 件を 1 回に載せた照会を 502 で打ち切ったので、全件を 1 回に載せない（#5133）。"""
    original = github.limits.value
    monkeypatch.setattr(github.limits, "value", lambda name, key: 100 if name == "github.graphql-batch" else original(name, key))
    commits = [f"{i:040x}" for i in range(101)]
    wire = _BySha({})
    assert _hub(wire).files_at(commits, PATH) == commits
    assert [q.count("object(oid:") for q, _ in wire.seen] == [100, 1]


def test_files_at_selections_escape_the_path() -> None:
    assert 'file(path: "a\\"b")' in github_pulls.files_at_selections([A], 'a"b')[A]
