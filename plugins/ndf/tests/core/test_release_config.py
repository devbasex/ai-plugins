"""マージ先と PR の HEAD の設定を 1 回の照会で読む（`release_config.read_pair`。#4795 の I2）。"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from ndf.adapters.github import FileAt, GitHubError
from ndf.core import release_config

HEAD, OTHER = "a" * 40, "b" * 40


class _Hub:
    """`branch_file_with` だけを持つ偽物。届いた要求（マージ先・パス・選択）を残す。"""

    def __init__(self, pull: Optional[dict[str, Any]], head: Any = None, strict: Any = None) -> None:
        self.pull, self.head, self.strict = pull, head, strict
        self.asked: list[tuple[str, str, dict[str, str]]] = []

    def branch_file_with(self, base: str, path: str, selections: dict[str, str]):
        self.asked.append((base, path, selections))
        got = {"head": self.head, "pull": self.pull, "default": {"name": "main"}, "strict": self.strict}
        return FileAt("o/r", "base の本文", "c1"), {k: got.get(k) for k in selections}, []


def _pull(**changed: Any) -> dict[str, Any]:
    node = {"number": 7, "state": "OPEN", "merged": False, "headRefOid": HEAD, "headRefName": "sprint/x", "baseRefName": "main", "body": "",
            "mergeStateStatus": "CLEAN", "author": {"login": "octocat"}, "authorAssociation": "OWNER", "mergeCommit": None, "title": "題",
            "isInMergeQueue": False, "isCrossRepository": False, "mergedAt": None, "mergeQueueEntry": None}  # fmt: skip
    return {**node, **changed}


def test_read_pair_reads_both_settings_and_the_pull_in_one_request() -> None:
    hub = _Hub(_pull(), head={"oid": "h1", "text": "head の本文"}, strict={"branchProtectionRule": {"requiresStrictStatusChecks": True}})
    pair = release_config.read_pair(hub, 7, "main", HEAD)  # type: ignore[arg-type]
    assert len(hub.asked) == 1
    base, path, selections = hub.asked[0]
    assert (base, path) == ("main", ".ndf/project.json")
    assert f"{HEAD}:.ndf/project.json" in selections["head"] and "pullRequest(number: 7)" in selections["pull"]
    assert pair.base == FileAt("o/r", "base の本文", "c1") and pair.head == FileAt("o/r", "head の本文", "h1")
    assert (pair.pull.base_ref, pair.pull.head_sha, pair.pull.head_ref) == ("main", HEAD, "sprint/x")
    assert pair.default_branch == "main" and pair.strict_protected is True


def test_read_pair_keeps_a_missing_head_file_as_none() -> None:
    pair = release_config.read_pair(_Hub(_pull()), 7, "main", HEAD)  # type: ignore[arg-type]
    assert pair.head.text is None and pair.head.oid is None and pair.strict_protected is False


def test_read_pair_without_the_pull_raises() -> None:
    with pytest.raises(GitHubError):
        release_config.read_pair(_Hub(None), 7, "main", HEAD)  # type: ignore[arg-type]


@pytest.mark.parametrize("changed", [{"headRefOid": OTHER}, {"baseRefName": "develop"}])
def test_read_pair_refuses_a_pull_that_moved_while_reading(changed) -> None:
    """照会に使った ref と SHA が同じ応答の PR の状態と違えば、組を返さずに PairMoved。"""
    with pytest.raises(release_config.PairMoved, match="照会の間に PR が更新された"):
        release_config.read_pair(_Hub(_pull(**changed)), 7, "main", HEAD)  # type: ignore[arg-type]


class _BaseHub:
    def __init__(self, tip: Any) -> None:
        self.tip = tip
        self.asked: list[tuple[str, str, dict[str, str]]] = []

    def branch_file_with(self, base: str, path: str, selections: dict[str, str]):
        self.asked.append((base, path, selections))
        return FileAt("o/r", "base の本文", "c1", self.tip), {}, []


def test_4795_read_base_reads_the_setting_and_the_tip_in_one_request() -> None:
    """PR を作る前の集計: マージ先の設定と HEAD の SHA（設定と同じ照会の `FileAt.tip`）を 1 回の照会で読む。HEAD を読めなければ止まる。"""
    hub = _BaseHub(OTHER)
    got = release_config.read_base(hub, "main")  # type: ignore[arg-type]
    assert got == release_config.BaseConfig(FileAt("o/r", "base の本文", "c1", OTHER), "main", OTHER)
    assert hub.asked == [("main", ".ndf/project.json", {})]
    with pytest.raises(GitHubError, match="HEAD"):
        release_config.read_base(_BaseHub(None), "main")  # type: ignore[arg-type]


def test_4795_release_differs_compares_only_the_release_section() -> None:
    base = {"branches": {"production": "main"}, "release": {"form": "package-plugin", "tag": None}}
    assert not release_config.release_differs(base, {**base, "branches": {"production": "other"}})
    assert release_config.release_differs(base, {**base, "release": {"form": "package-plugin", "tag": "v{version}"}})


class _VersionHub(_Hub):
    """`extra` のバージョンの本文の選択に応じる偽物。`tolerate` を受け取った回数も残す。"""

    def branch_file_with(self, base: str, path: str, selections: dict[str, str], tolerate: Any = (), every_error: bool = False):
        self.tolerated = list(tolerate)
        self.every_error = every_error
        file, got, unread = super().branch_file_with(base, path, selections)
        got["v0"] = {"file": {"object": {"text": "古いバージョン"}}}
        got["v1"] = None
        return file, got, unread


def test_5133_read_pair_reads_the_texts_of_the_extra_commits_in_the_same_request() -> None:
    hub = _VersionHub(_pull())
    pair = release_config.read_pair(hub, 7, "main", HEAD, ["c9", "c8"])  # type: ignore[arg-type]
    assert len(hub.asked) == 1 and hub.tolerated == ["v0", "v1"]
    _, _, selections = hub.asked[0]
    assert 'object(oid: "c9")' in selections["v0"] and 'object(oid: "c8")' in selections["v1"]
    assert pair.versions == ("古いバージョン", None)
    assert hub.every_error is False


def test_5133_the_final_check_of_the_fast_forward_takes_every_error() -> None:
    """早送りの最終確認（`every_error`）は、`NOT_FOUND` を含むすべての誤りを受け取るよう `branch_file_with` へ渡す。"""
    hub = _VersionHub(_pull())
    release_config.read_pair(hub, 7, "main", HEAD, ["c9"], every_error=True)  # type: ignore[arg-type]
    assert hub.every_error is True


def test_5133_read_pair_without_extra_commits_keeps_the_request() -> None:
    hub = _Hub(_pull())
    pair = release_config.read_pair(hub, 7, "main", HEAD)  # type: ignore[arg-type]
    assert pair.versions == () and set(hub.asked[0][2]) == {"head", "pull", "default", "strict"}
