"""設定の照会の選択式（設定ファイルの Blob）とマージ先の HEAD の読み取りを固定する（I-005 の共通化の前の振る舞い）。

`read_pair`・`read_base` が GitHub へ送る選択式の文字列と、応答からの oid・本文の読み取りを
完全一致で確かめ、組み立てを共通の関数へ移しても照会が変わらないことを示す。"""

from __future__ import annotations

from typing import Any

import pytest

from ndf.adapters.github import FileAt, GitHubError
from ndf.core import release_config

HEAD, BASE = "a" * 40, "d" * 40


def _pull(**changed: Any) -> dict[str, Any]:
    node = {"number": 7, "state": "OPEN", "merged": False, "headRefOid": HEAD, "headRefName": "sprint/x", "baseRefName": "main", "body": "",
            "mergeStateStatus": "CLEAN", "author": {"login": "octocat"}, "authorAssociation": "OWNER", "mergeCommit": None, "title": "題",
            "isInMergeQueue": False, "isCrossRepository": False, "mergedAt": None, "mergeQueueEntry": None}  # fmt: skip
    return {**node, **changed}


class _Hub:
    """`branch_file_with` だけを持つ偽物。届いた選択を残し、`answers` の値を選択のキーごとに返す。マージ先の HEAD は `tip`。"""

    def __init__(self, answers: dict[str, Any], tip: Any = BASE) -> None:
        self.answers = answers
        self.tip = tip
        self.asked: list[tuple[str, str, dict[str, str]]] = []

    def branch_file_with(self, base: str, path: str, selections: dict[str, str], **_options: Any):
        self.asked.append((base, path, selections))
        return FileAt("o/r", "base の本文", "c1", self.tip), {k: self.answers.get(k) for k in selections}, []


def _blob(sha: str, fields: str) -> str:
    return f'object(expression: "{sha}:.ndf/project.json") {{ ... on Blob {{ {fields} }} }}'


def test_read_pair_sends_the_exact_blob_selections() -> None:
    hub = _Hub({"pull": _pull()})
    pair = release_config.read_pair(hub, 7, "main", HEAD)  # type: ignore[arg-type]
    _, _, selections = hub.asked[0]
    assert selections["head"] == _blob(HEAD, "oid text")
    assert selections["strict"] == 'ref(qualifiedName: "refs/heads/main") { branchProtectionRule { requiresStrictStatusChecks } }'
    assert selections["default"] == "defaultBranchRef { name }"
    assert set(selections) == {"head", "pull", "default", "strict"}
    assert pair.versions == ()


def test_read_base_sends_no_extra_selection_and_reads_the_tip_of_the_file() -> None:
    hub = _Hub({})
    got = release_config.read_base(hub, "release/1.0")  # type: ignore[arg-type]
    assert hub.asked[0][2] == {}
    assert got.tip_sha == BASE


@pytest.mark.parametrize("tip", [None, ""])
def test_read_base_refuses_an_unreadable_tip(tip: Any) -> None:
    with pytest.raises(GitHubError, match="HEAD のコミットを読めない"):
        release_config.read_base(_Hub({}, tip), "main")  # type: ignore[arg-type]
