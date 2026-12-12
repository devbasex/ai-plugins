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


# --- 設定のバージョンの読み取り（#5133） ---

OPENED = "2026-01-10T00:00:00Z"
C = [f"{i:040x}" for i in range(1, 8)]  # C[0] が最も古いコミット


def _update(i: int, before: str, after: str, at: str) -> dict[str, Any]:
    return {"id": 100 + i, "before": before, "after": after, "timestamp": at}


def _history(*afters: tuple[str, str]) -> list[dict[str, Any]]:
    """古い順の (コミット, 時刻) から、新しい順の更新の一覧を作る（各更新の before は 1 つ前のコミット）。"""
    prev, items = "0" * 40, []
    for i, (commit, at) in enumerate(afters):
        items.append(_update(i, prev, commit, at))
        prev = commit
    return items[::-1]


class _Activity:
    """`branch_activity`（新しい順の反復子）と `files_at` を持つ偽物。読んだ項目の数と、本文の照会を残す。"""

    def __init__(self, items: list[dict[str, Any]], texts: Optional[dict[str, Optional[str]]] = None, fail: bool = False) -> None:
        self.items, self.texts, self.fail = items, texts or {}, fail
        self.activity_calls: list[Any] = []
        self.read, self.files = 0, []

    def branch_activity(self, branch: str):
        self.activity_calls.append(branch)
        if self.fail:
            raise GitHubError("通信の失敗")
        for item in self.items:
            self.read += 1
            yield item

    def files_at(self, commits: list[str], path: str) -> tuple[list[Optional[str]], set[str]]:
        self.files.append((list(commits), path))
        return [self.texts.get(c) for c in commits], set()


def _versions(hub: _Activity, tip: Optional[str] = C[3], created_at: str = OPENED):
    return release_config.config_versions(hub, "main", created_at, tip)  # type: ignore[arg-type]


def test_5133_config_versions_includes_the_old_setting_merged_after_the_pull_opened() -> None:
    """設定を変えたコミット C[2] は PR より前に作られても、PR を開いた後に入った更新の後に有効になる。開いた時点の C[1] の設定も含む。"""
    hub = _Activity(
        _history(
            (C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-09T00:00:00Z"), (C[2], "2026-01-11T00:00:00Z"), (C[3], "2026-01-12T00:00:00Z")
        ),
        {C[1]: "旧", C[2]: "中", C[3]: "新"},
    )
    got = _versions(hub)
    assert got == release_config.Versions(["旧", "中", "新"], C[3], 103)
    assert hub.files == [([C[1], C[2], C[3]], ".ndf/project.json")]


def test_5133_config_versions_without_updates_since_the_pull_opened_reads_no_text() -> None:
    hub = _Activity(_history((C[0], "2026-01-01T00:00:00Z"), (C[3], "2026-01-09T00:00:00Z")))
    assert _versions(hub) == release_config.Versions([], C[3], 101) and hub.files == []


def test_5133_config_versions_returns_the_unreadable_versions_instead_of_none() -> None:
    """ファイルが無いバージョンは None の要素、形が違う本文は文字列のまま入る。履歴ごと捨てない。"""
    hub = _Activity(
        _history((C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-11T00:00:00Z"), (C[3], "2026-01-12T00:00:00Z")),
        {C[0]: None, C[1]: "[1]", C[3]: "{}"},
    )
    assert _versions(hub) == release_config.Versions([None, "[1]", "{}"], C[3], 102)


@pytest.mark.parametrize("items", [[], [_update(1, C[1], C[3], "2026-01-11T00:00:00Z")]], ids=["empty", "never-reaches-the-opening"])
def test_5133_config_versions_is_none_when_the_history_does_not_reach_the_opening(items) -> None:
    assert _versions(_Activity(items)) is None


def test_5133_config_versions_stops_at_a_gap_without_reading_further() -> None:
    items = _history((C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-11T00:00:00Z"), (C[3], "2026-01-12T00:00:00Z"))
    items[1] = {**items[1], "after": C[5]}  # 新しい側の before と古い側の after がつながらない
    hub = _Activity(items)
    assert _versions(hub) is None and hub.read == 2


def test_5133_config_versions_is_none_when_the_judged_commit_is_not_in_the_history() -> None:
    hub = _Activity(_history((C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-11T00:00:00Z")))
    assert _versions(hub, tip=C[6]) is None


@pytest.mark.parametrize(("tip", "created_at"), [(None, OPENED), ("", OPENED), (C[1], ""), (C[1], "どこかの時刻")])
def test_5133_config_versions_is_none_without_a_tip_or_a_creation_time(tip, created_at) -> None:
    hub = _Activity(_history((C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-11T00:00:00Z")))
    assert _versions(hub, tip=tip, created_at=created_at) is None


def test_5133_config_versions_is_none_when_the_history_fails() -> None:
    assert _versions(_Activity([], fail=True)) is None


def test_5133_config_versions_returns_no_text_but_not_none_when_every_text_fails() -> None:
    """最初の照会で本文が読めなくても None にせず、履歴の HEAD と ID を 読めなかったコミットとともに返す（送信の直前の差分の照会を省かせない）。"""
    hub = _Activity(_history((C[0], "2026-01-01T00:00:00Z"), (C[3], "2026-01-11T00:00:00Z")))
    hub.files_at = lambda commits, path: ([None] * len(commits), set(commits))  # type: ignore[method-assign]
    assert _versions(hub) == release_config.Versions([], C[3], 101, (C[0], C[3]))


def test_5133_config_versions_keeps_the_texts_read_beside_an_unread_one() -> None:
    """一部のコミットの本文が読めなくても、読めた旧設定を古い順のまま捨てない（工程の PR の根拠に使える）。"""
    hub = _Activity(
        _history((C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-11T00:00:00Z"), (C[3], "2026-01-12T00:00:00Z")),
        {C[0]: "旧", C[3]: "新"},
    )
    reads = hub.files_at
    hub.files_at = lambda commits, path: (reads(commits, path)[0], {C[1]})  # type: ignore[method-assign]
    assert _versions(hub) == release_config.Versions(["旧", "新"], C[3], 102, (C[1],))


def test_5133_config_versions_passes_the_whole_history_to_one_files_at_call() -> None:
    """同じコミットへ戻る履歴も分けずに 1 回で渡し、重なるコミットの除去を `files_at` に任せる。"""
    hub = _Activity(
        _history((C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-11T00:00:00Z"), (C[0], "2026-01-12T00:00:00Z")),
        {C[0]: "旧", C[1]: "中"},
    )
    assert _versions(hub, tip=C[0]) == release_config.Versions(["旧", "中", "旧"], C[0], 102)
    assert hub.files == [([C[0], C[1], C[0]], ".ndf/project.json")]


def test_5133_config_versions_uses_the_known_text_without_selecting_it_again() -> None:
    """呼び手が読み済みの本文（マージ先の HEAD のコミット）は照会に載せず、その本文を履歴に使う。未取得のコミットだけを照会する。"""
    hub = _Activity(
        _history((C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-11T00:00:00Z"), (C[3], "2026-01-12T00:00:00Z")),
        {C[0]: "旧", C[1]: "中"},
    )
    got = release_config.config_versions(hub, "main", OPENED, C[3], {C[3]: "新"})  # type: ignore[arg-type]
    assert got == release_config.Versions(["旧", "中", "新"], C[3], 102)
    assert hub.files == [([C[0], C[1]], ".ndf/project.json")]


def test_5133_effective_commits_returns_the_commits_oldest_first_with_the_origin() -> None:
    items = _history((C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-11T00:00:00Z"), (C[2], "2026-01-12T00:00:00Z"))
    commits, last_id, origin = release_config.effective_commits(items, lambda u: u["id"] == 100, C[2])  # type: ignore[misc]
    assert (commits, last_id, origin["id"]) == ([C[0], C[1], C[2]], 102, 100)


def test_5133_effective_commits_keeps_the_middle_commit_when_the_tip_goes_a_b_a() -> None:
    """HEAD が A → B → A と動いても、途中の B のコミットを返す。"""
    a, b = C[0], C[1]
    items = [
        _update(3, b, a, "2026-01-13T00:00:00Z"),
        _update(2, a, b, "2026-01-12T00:00:00Z"),
        _update(1, "0" * 40, a, "2026-01-01T00:00:00Z"),
    ]
    commits, last_id, _ = release_config.effective_commits(items, lambda u: u["id"] == 101, a)  # type: ignore[misc]
    assert commits == [a, b, a] and last_id == 103


def _since(hub: _Activity, last_id: int, texts: list[Optional[str]], tip: str, created_at: str = OPENED):
    held = release_config.Versions(texts, tip, last_id)
    return release_config.versions_since(hub, "main", created_at, held)  # type: ignore[arg-type]


def test_5133_versions_since_returns_only_the_difference_without_reading_texts() -> None:
    hub = _Activity(
        _history(
            (C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-11T00:00:00Z"), (C[2], "2026-01-12T00:00:00Z"), (C[3], "2026-01-13T00:00:00Z")
        )
    )
    got = _since(hub, 101, ["旧", "中"], C[1])
    assert got == release_config.Since(["旧", "中"], [C[2], C[3]], C[3], 103)
    assert hub.activity_calls == ["main"] and hub.files == [] and hub.read == 3


def test_5133_versions_since_returns_the_commits_whose_text_was_not_read_before() -> None:
    """前回に本文を読めなかったコミットを、新しい更新のコミットより前に返す（確認位置を進めても読み直させる）。"""
    hub = _Activity(_history((C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-11T00:00:00Z"), (C[2], "2026-01-12T00:00:00Z")))
    held = release_config.Versions(["旧"], C[1], 101, (C[1],))
    got = release_config.versions_since(hub, "main", OPENED, held)  # type: ignore[arg-type]
    assert got == release_config.Since(["旧"], [C[1], C[2]], C[2], 102)


def test_5133_versions_since_without_news_returns_the_held_tip() -> None:
    hub = _Activity(_history((C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-11T00:00:00Z")))
    assert _since(hub, 101, ["旧"], C[1]) == release_config.Since(["旧"], [], C[1], 101)


def test_5133_versions_since_without_news_still_returns_the_unread_commits() -> None:
    """新しい更新が無くても、前回に本文を読めなかったコミットだけは返す（送信の直前に読み直させる）。"""
    hub = _Activity(_history((C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-11T00:00:00Z")))
    held = release_config.Versions([], C[1], 101, (C[1],))
    got = release_config.versions_since(hub, "main", OPENED, held)  # type: ignore[arg-type]
    assert got == release_config.Since([], [C[1]], C[1], 101)


def test_5133_versions_since_walks_back_to_the_opening_when_the_held_position_is_gone() -> None:
    """前回の項目が一覧から消えていても、`branch_activity` は 1 回だけで、作成時刻まで遡ったバージョンを返す。"""
    hub = _Activity(
        _history(
            (C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-09T00:00:00Z"), (C[2], "2026-01-11T00:00:00Z"), (C[3], "2026-01-12T00:00:00Z")
        )
    )
    got = _since(hub, 999, ["古い"], C[2])
    assert got == release_config.Since([], [C[1], C[2], C[3]], C[3], 103)
    assert hub.activity_calls == ["main"] and hub.files == []


def test_5133_versions_since_is_none_at_a_gap_and_does_not_read_again() -> None:
    items = _history((C[0], "2026-01-01T00:00:00Z"), (C[1], "2026-01-11T00:00:00Z"), (C[2], "2026-01-12T00:00:00Z"))
    items[0] = {**items[0], "before": C[6]}
    hub = _Activity(items)
    assert _since(hub, 101, ["旧"], C[1]) is None and hub.activity_calls == ["main"]


def test_5133_versions_since_is_none_for_an_empty_response_or_a_failure() -> None:
    assert _since(_Activity([]), 101, ["旧"], C[1]) is None
    assert _since(_Activity([], fail=True), 101, ["旧"], C[1]) is None


def test_5133_versions_since_does_not_mistake_the_last_a_for_the_held_position() -> None:
    """HEAD が A → B → A と動いたとき、最後の A への更新（新しい ID）を前回の確認位置と取り違えず、B のコミットも返す。"""
    a, b = C[0], C[1]
    items = [
        _update(3, b, a, "2026-01-13T00:00:00Z"),
        _update(2, a, b, "2026-01-12T00:00:00Z"),
        _update(1, "0" * 40, a, "2026-01-11T00:00:00Z"),
    ]
    got = _since(_Activity(items), 101, ["旧"], a)
    assert got == release_config.Since(["旧"], [b, a], a, 103)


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
    assert len(hub.asked) == 1 and hub.tolerated == ["v0", "v1", "base_env", "head_env", "trial", "start"]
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
    assert pair.versions == () and set(hub.asked[0][2]) == {"head", "pull", "default", "strict", "base_env", "head_env", "trial", "start"}
