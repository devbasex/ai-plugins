"""設定の照会の選択式（設定ファイルの Blob・マージ先の tip の target）を固定する（I-005 の共通化の前の振る舞い）。

`read_pair`・`read_base`・`read_queue_group` が GitHub へ送る選択式の文字列と、応答からの oid・本文の読み取りを
完全一致で確かめ、組み立てを共通の関数へ移しても照会が変わらないことを示す。"""

from __future__ import annotations

from typing import Any

import pytest

from ndf.adapters.github import FileAt, GitHubError
from ndf.core import release_config

HEAD, GROUP, BASE = "a" * 40, "c" * 40, "d" * 40


def _pull(**changed: Any) -> dict[str, Any]:
    node = {"number": 7, "state": "OPEN", "merged": False, "headRefOid": HEAD, "headRefName": "sprint/x", "baseRefName": "main", "body": "",
            "mergeStateStatus": "CLEAN", "author": {"login": "octocat"}, "authorAssociation": "OWNER", "mergeCommit": None, "title": "題",
            "isInMergeQueue": False, "isCrossRepository": False, "mergedAt": None, "mergeQueueEntry": None}  # fmt: skip
    return {**node, **changed}


class _Hub:
    """`branch_file_with` だけを持つ偽物。届いた選択を残し、`answers` の値を選択の鍵ごとに返す。"""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.asked: list[tuple[str, str, dict[str, str]]] = []

    def branch_file_with(self, base: str, path: str, selections: dict[str, str]):
        self.asked.append((base, path, selections))
        return FileAt("o/r", "base の本文", "c1"), {k: self.answers.get(k) for k in selections}, []


def _blob(sha: str, fields: str) -> str:
    return f'object(expression: "{sha}:.ndf/project.json") {{ ... on Blob {{ {fields} }} }}'


def _tip(ref: str) -> str:
    return f'ref(qualifiedName: "refs/heads/{ref}") {{ target {{ oid }} }}'


def test_read_pair_sends_the_exact_blob_and_tip_selections() -> None:
    hub = _Hub({"pull": _pull(), "tip": {"target": {"oid": BASE}}})
    pair = release_config.read_pair(hub, 7, "main", HEAD)  # type: ignore[arg-type]
    _, _, selections = hub.asked[0]
    assert selections["head"] == _blob(HEAD, "oid text")
    assert selections["tip"] == _tip("main")
    assert selections["strict"] == 'ref(qualifiedName: "refs/heads/main") { branchProtectionRule { requiresStrictStatusChecks } }'
    assert selections["default"] == "defaultBranchRef { name }"
    assert set(selections) == {"head", "pull", "default", "strict", "tip"}
    assert pair.base_sha == BASE


@pytest.mark.parametrize("tip", [None, {}, {"target": None}, {"target": {}}])
def test_read_pair_leaves_base_sha_empty_when_the_tip_is_unreadable(tip: Any) -> None:
    pair = release_config.read_pair(_Hub({"pull": _pull(), "tip": tip}), 7, "main", HEAD)  # type: ignore[arg-type]
    assert pair.base_sha == ""


def test_read_base_sends_the_exact_tip_selection_only() -> None:
    hub = _Hub({"tip": {"target": {"oid": BASE}}})
    release_config.read_base(hub, "release/1.0")  # type: ignore[arg-type]
    assert hub.asked[0][2] == {"tip": _tip("release/1.0")}


@pytest.mark.parametrize("tip", [None, {}, {"target": None}, {"target": {"oid": ""}}, {"target": {"oid": 3}}])
def test_read_base_refuses_an_unreadable_tip(tip: Any) -> None:
    with pytest.raises(GitHubError, match="HEAD のコミットを読めない"):
        release_config.read_base(_Hub({"tip": tip}), "main")  # type: ignore[arg-type]


def test_read_queue_group_sends_the_exact_blob_selections() -> None:
    hub = _Hub({"pull": _pull()})
    release_config.read_queue_group(hub, 7, "main", GROUP, BASE, HEAD)  # type: ignore[arg-type]
    base, path, selections = hub.asked[0]
    assert (base, path) == ("main", ".ndf/project.json")
    assert selections["group"] == _blob(GROUP, "oid")
    assert selections["base"] == _blob(BASE, "oid text")
    assert selections["head"] == _blob(HEAD, "oid text")
    assert set(selections) == {"pull", "group", "base", "head", "queue"}
    assert selections["queue"].startswith('mergeQueue(branch: "main") { configuration { mergingStrategy } ')
    assert 'file(path: ".ndf/project.json") { oid object { ... on Blob { text } } }' in selections["queue"]


def test_read_queue_group_reads_oids_and_texts_from_the_blobs() -> None:
    hub = _Hub({"pull": _pull(), "group": {"oid": "g1"}, "base": {"oid": "b1", "text": "base"}, "head": {"oid": "h1", "text": "head"}})
    got = release_config.read_queue_group(hub, 7, "main", GROUP, BASE, HEAD)  # type: ignore[arg-type]
    assert (got.group_oid, got.base_oid, got.head_oid) == ("g1", "b1", "h1")
    assert (got.base_text, got.head_text) == ("base", "head")
    assert got.pull.number == 7 and (got.grouping, got.ahead) == (None, None)


def test_read_queue_group_keeps_missing_or_malformed_blobs_as_none() -> None:
    hub = _Hub({"pull": _pull(), "group": None, "base": {"oid": 1, "text": None}, "head": {"oid": "h1"}})
    got = release_config.read_queue_group(hub, 7, "main", GROUP, BASE, HEAD)  # type: ignore[arg-type]
    assert (got.group_oid, got.base_oid, got.head_oid) == (None, None, "h1")
    assert (got.base_text, got.head_text) == (None, None)


def test_read_queue_group_without_the_pull_raises() -> None:
    with pytest.raises(GitHubError, match="#7 の PR の状態を読めない"):
        release_config.read_queue_group(_Hub({}), 7, "main", GROUP, BASE, HEAD)  # type: ignore[arg-type]
