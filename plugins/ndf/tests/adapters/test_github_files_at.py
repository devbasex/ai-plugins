"""`GitHub.files_at`（複数のコミットの 1 ファイルの本文を `github.graphql-batch` 件ごとの照会で読む。#5133）。"""

from __future__ import annotations

import re
from typing import Any

import httpx
import pytest

from ndf.adapters import github, github_pulls

from ._github_helpers import offline_client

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
    assert _hub(wire).files_at([A, B], PATH) == (["旧", "新"], set())
    assert len(wire.seen) == 1
    assert f'object(oid: "{A}")' in wire.seen[0][0] and f'file(path: "{PATH}")' in wire.seen[0][0]


def test_files_at_selects_a_repeated_commit_once_and_keeps_the_order() -> None:
    wire = Wire({"a0": _file("旧"), "a1": _file("新")})
    assert _hub(wire).files_at([A, B, A], PATH) == (["旧", "新", "旧"], set())
    assert wire.seen[0][0].count("object(oid:") == 2


def test_files_at_gives_none_for_a_missing_file_or_commit_and_no_query_for_no_commits() -> None:
    wire = Wire({"a0": {"file": None}, "a1": None})
    assert _hub(wire).files_at([A, B], PATH) == ([None, None], set())
    empty = Wire({})
    assert _hub(empty).files_at([], PATH) == ([], set()) and empty.seen == []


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
    assert _hub(wire).files_at(commits, PATH) == (commits, set())
    assert [q.count("object(oid:") for q, _ in wire.seen] == [100, 1]


def test_files_at_removes_a_repeated_commit_across_the_batch_boundary(monkeypatch) -> None:
    """同じコミットが分割の境界をまたいでも、全体で 1 回だけ選ぶ。101 項目で異なるコミットが 100 件なら照会は 1 回（#5133）。"""
    original = github.limits.value
    monkeypatch.setattr(github.limits, "value", lambda name, key: 100 if name == "github.graphql-batch" else original(name, key))
    commits = [f"{i:040x}" for i in range(100)]
    wire = _BySha({})
    assert _hub(wire).files_at([*commits, commits[0]], PATH) == ([*commits, commits[0]], set())
    assert len(wire.seen) == 1


def _answering(answer: dict[str, Any]) -> github.GitHub:
    """どの要求にも `answer` を HTTP 200 で返す（GitHub の GraphQL の応答の読み方を本物で通す）。"""
    return github.GitHub("o/r", offline_client(lambda request: httpx.Response(200, json=answer)))  # type: ignore[arg-type]


def test_files_at_keeps_the_texts_returned_with_an_error_in_the_same_response() -> None:
    """実行資源の上限に当たった応答は、読めた本文と誤りを一緒に返す。読めた本文は残し、誤りが指すコミットだけを読めなかったとする（#5133）。"""
    limited = {"type": "RESOURCE_LIMITS_EXCEEDED", "message": "上限", "path": ["repository", "a1"]}
    hub = _answering({"data": {"repository": {"a0": _file("旧"), "a1": None}}, "errors": [limited]})
    assert hub.files_at([A, B], PATH) == (["旧", None], {B})


def test_files_at_marks_only_the_missing_values_when_the_error_has_no_path() -> None:
    hub = _answering({"data": {"repository": {"a0": _file("旧"), "a1": None}}, "errors": [{"message": "上限"}]})
    assert hub.files_at([A, B], PATH) == (["旧", None], {B})


def test_files_at_treats_a_missing_commit_as_read_beside_another_error() -> None:
    """読めない番号（`NOT_FOUND`）が指すコミットは、別の誤りと一緒でもファイルが無いとして読めた側に数える。"""
    errors = [
        {"type": "NOT_FOUND", "message": "無い", "path": ["repository", "a0"]},
        {"type": "RESOURCE_LIMITS_EXCEEDED", "message": "上限", "path": ["repository", "a1"]},
    ]
    hub = _answering({"data": {"repository": {"a0": None, "a1": None}}, "errors": errors})
    assert hub.files_at([A, B], PATH) == ([None, None], {B})


def test_files_at_returns_every_commit_as_unread_when_the_response_has_no_data() -> None:
    hub = _answering({"data": None, "errors": [{"type": "INTERNAL", "message": "失敗"}]})
    assert hub.files_at([A, B], PATH) == ([None, None], {A, B})


def test_aliased_still_raises_on_an_error_with_partial_data() -> None:
    """一部だけの結果を返さない `aliased` は、同じ応答に読めた分があっても送出する。"""
    limited = {"type": "RESOURCE_LIMITS_EXCEEDED", "message": "上限", "path": ["repository", "a1"]}
    hub = _answering({"data": {"repository": {"a0": _file("旧"), "a1": None}}, "errors": [limited]})
    with pytest.raises(github.GitHubError) as err:
        hub.aliased({"x": "x", "y": "y"})
    assert err.value.partial == {"repository": {"a0": _file("旧"), "a1": None}}


def test_files_at_selections_escape_the_path() -> None:
    assert 'file(path: "a\\"b")' in github_pulls.files_at_selections([A], 'a"b')[A]
