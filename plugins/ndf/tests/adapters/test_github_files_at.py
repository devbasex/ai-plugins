"""`GitHub.files_at`（複数のコミットの 1 ファイルの本文を 1 回の照会で読む。#5133）。"""

from __future__ import annotations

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


def test_files_at_reads_more_commits_than_the_graphql_batch_with_one_query(monkeypatch) -> None:
    """`github.graphql-batch` の件数（既定 100）を超える 101 件でも、本文の照会は 1 回（詳細設計の本文の照会 1 回）。"""
    original = github.limits.value
    monkeypatch.setattr(github.limits, "value", lambda name, key: 100 if name == "github.graphql-batch" else original(name, key))
    commits = [f"{i:040x}" for i in range(101)]
    wire = Wire({f"a{i}": _file(str(i)) for i in range(101)})
    assert _hub(wire).files_at(commits, PATH) == [str(i) for i in range(101)]
    assert len(wire.seen) == 1 and wire.seen[0][0].count("object(oid:") == 101


def test_files_at_selections_escape_the_path() -> None:
    assert 'file(path: "a\\"b")' in github_pulls.files_at_selections([A], 'a"b')[A]
