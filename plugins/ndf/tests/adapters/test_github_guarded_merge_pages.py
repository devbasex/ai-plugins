"""`github_guarded_merge._read_pages` の振る舞い（後続のページを読む順・ページの連結・止まり方）を固定する。

接続 1 件の続きを読み切ってから次の接続へ移り、読んだページで見つけた CheckRun の続きを持つ check suite は、見つけた順で
待ち行列の末尾へ足す。照会は偽の reader に返させ、読んだ照会の順を記録して確かめる。
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from ndf.adapters import github_guard, github_guarded_merge, github_merge
from ndf.adapters.github_merge import NotSent

HEAD = "a" * 40
TIP = "b" * 40
TEST_MERGE = "c" * 40
UPDATED = "2026-12-01T00:00:00Z"


def _conn(nodes: list, cursor: Optional[str] = None) -> dict:
    return {"pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor}, "nodes": nodes}


def _suite(sid: str, runs: list, cursor: Optional[str] = None) -> dict:
    return {"id": sid, "checkRuns": _conn(runs, cursor)}


def _repo(merge_suites: Optional[dict] = None, head_suites: Optional[dict] = None, reviews: Optional[dict] = None, **pull: Any) -> dict:
    node: dict[str, Any] = {
        "baseRefName": "main",
        "headRefOid": HEAD,
        "updatedAt": UPDATED,
        "potentialMergeCommit": {"oid": TEST_MERGE, "checkSuites": merge_suites} if merge_suites is not None else {"oid": TEST_MERGE},
        "commits": {"nodes": [{"commit": {"oid": HEAD, "checkSuites": head_suites}}]} if head_suites is not None else {"nodes": []},
        **pull,
    }
    if reviews is not None:
        node["latestOpinionatedReviews"] = reviews
    return {"pullRequest": node, github_guard.PROTECTION: {"target": {"oid": TIP}}}


class Reader:
    """後続のページの照会に回答する偽の reader。`pages` はカーソル → 返す接続。読んだ照会は `reads` に（種類, カーソル, 変数）で残す。"""

    def __init__(self, pages: dict[str, Optional[dict]]) -> None:
        self.pages = pages
        self.reads: list[tuple[str, str, dict]] = []
        self.pin = {"headRefOid": HEAD, "baseRefName": "main", "updatedAt": UPDATED, "potentialMergeCommit": {"oid": TEST_MERGE}}
        self.tip = TIP

    def _owner_name(self) -> dict[str, str]:
        return {"owner": "o", "name": "r"}

    def _repository_of(self, data: Any) -> dict:
        return data["repository"]

    def too_many_pages(self, what: str, pages: int, name: str) -> Exception:
        return RuntimeError(f"{what} {pages} ページを超えた（{name}）")

    def graphql(self, query: str, variables: dict, every_error: bool = False) -> dict:
        assert every_error is True
        cursor = re.search(r'after: "([^"]*)"', query)
        assert cursor is not None
        key = cursor.group(1)
        got = self.pages[key]
        pull = dict(self.pin)
        repository: dict[str, Any] = {"pullRequest": pull, github_guard.PROTECTION: {"target": {"oid": self.tip}}}
        data: dict[str, Any] = {"repository": repository}
        if "node(id: $suite)" in query:
            kind = "runs"
            data["node"] = {"checkRuns": got}
        elif "object(oid:" in query:
            kind = "suites:" + re.search(r'object\(oid: "([^"]*)"', query).group(1)  # type: ignore[union-attr]
            repository["object"] = {"checkSuites": got}
        else:
            kind = "reviews"
            pull["latestOpinionatedReviews"] = got
        self.reads.append((kind, key, variables))
        return data


def _bound() -> Any:
    pull = SimpleNamespace(number=7)
    return github_guarded_merge._Bound(None, pull, None, HEAD, {"number": 7, "path": ".ndf/config.yml"}, ())


def _stopped(reader: Reader, repo: dict) -> Any:
    with pytest.raises(NotSent) as caught:
        github_guarded_merge._read_pages(_bound(), reader, repo)
    return caught.value.outcome


def test_i007_each_connection_is_read_to_the_end_and_found_suites_are_queued_at_the_end_in_order() -> None:
    """先頭のページの接続（テストマージの suite 一覧 → その suite の CheckRun → head の suite 一覧 → その suite の CheckRun →
    レビュー）を順に読み切り、suite 一覧の続きのページで見つけた suite は見つけた順で末尾に読む。"""
    repo = _repo(
        merge_suites=_conn([_suite("S1", [{"name": "a"}], "s1r1")], "m1"),
        head_suites=_conn([_suite("S2", [{"name": "b"}], "s2r1")]),
        reviews=_conn([{"state": "APPROVED"}], "rv1"),
    )
    reader = Reader(
        {
            "m1": _conn([_suite("S3", [], "s3r1")], "m2"),
            "m2": _conn([_suite("S4", [], "s4r1"), _suite("S5", [])]),
            "s1r1": _conn([{"name": "a2"}], "s1r2"),
            "s1r2": _conn([{"name": "a3"}]),
            "s2r1": _conn([{"name": "b2"}]),
            "rv1": _conn([{"state": "CHANGES_REQUESTED"}]),
            "s3r1": _conn([{"name": "c2"}]),
            "s4r1": _conn([{"name": "d2"}]),
        }
    )
    github_guarded_merge._read_pages(_bound(), reader, repo)
    assert [key for _, key, _ in reader.reads] == ["m1", "m2", "s1r1", "s1r2", "s2r1", "rv1", "s3r1", "s4r1"]
    assert [kind for kind, _, _ in reader.reads[:2]] == [f"suites:{TEST_MERGE}"] * 2
    suites = repo["pullRequest"]["potentialMergeCommit"]["checkSuites"]
    assert [s["id"] for s in suites["nodes"]] == ["S1", "S3", "S4", "S5"]
    assert suites["pageInfo"] == {"hasNextPage": False, "endCursor": None}
    assert [r["name"] for r in suites["nodes"][0]["checkRuns"]["nodes"]] == ["a", "a2", "a3"]
    assert [r["name"] for r in suites["nodes"][1]["checkRuns"]["nodes"]] == ["c2"]
    assert [r["name"] for r in suites["nodes"][2]["checkRuns"]["nodes"]] == ["d2"]
    head = repo["pullRequest"]["commits"]["nodes"][0]["commit"]["checkSuites"]
    assert [r["name"] for r in head["nodes"][0]["checkRuns"]["nodes"]] == ["b", "b2"]
    reviews = repo["pullRequest"]["latestOpinionatedReviews"]
    assert [r["state"] for r in reviews["nodes"]] == ["APPROVED", "CHANGES_REQUESTED"]


def test_i007_suite_pages_are_read_by_the_commit_and_run_pages_by_the_suite_without_the_config_path() -> None:
    repo = _repo(head_suites=_conn([_suite("S9", [], "r1")], "h1"))
    reader = Reader({"h1": _conn([]), "r1": _conn([])})
    github_guarded_merge._read_pages(_bound(), reader, repo)
    (k1, _, v1), (k2, _, v2) = reader.reads
    assert k1 == f"suites:{HEAD}" and k2 == "runs"
    assert v1 == {"owner": "o", "name": "r", "number": 7}
    assert v2 == {"owner": "o", "name": "r", "number": 7, "suite": "S9"}


def test_i007_nothing_is_read_when_no_connection_has_a_next_page() -> None:
    repo = _repo(merge_suites=_conn([_suite("S1", [])]), head_suites=_conn([]), reviews=_conn([]))
    reader = Reader({})
    github_guarded_merge._read_pages(_bound(), reader, repo)
    assert reader.reads == []


def test_i007_a_first_page_without_the_pin_values_is_unknown_before_reading() -> None:
    repo = _repo(head_suites=_conn([], "h1"))
    del repo["pullRequest"]["updatedAt"]
    reader = Reader({"h1": _conn([])})
    assert _stopped(reader, repo).kind == "unknown" and reader.reads == []


def test_i007_a_pull_that_moved_on_a_later_page_is_target_moved() -> None:
    repo = _repo(head_suites=_conn([], "h1"))
    reader = Reader({"h1": _conn([])})
    reader.tip = "d" * 40
    assert _stopped(reader, repo).kind == github_merge.TARGET_MOVED


def test_i007_a_later_page_whose_pin_cannot_be_read_is_unknown() -> None:
    repo = _repo(head_suites=_conn([], "h1"))
    reader = Reader({"h1": _conn([])})
    reader.pin = {**reader.pin, "headRefOid": None}
    assert _stopped(reader, repo).kind == "unknown"


@pytest.mark.parametrize(
    "page",
    [None, {"nodes": []}, {"pageInfo": {"hasNextPage": False}}, {"nodes": "x", "pageInfo": {}}],
    ids=["missing", "no_page_info", "no_nodes", "nodes_not_list"],
)
def test_i007_a_later_page_that_cannot_be_read_is_unknown(page) -> None:
    repo = _repo(head_suites=_conn([], "h1"))
    reader = Reader({"h1": page})
    out = _stopped(reader, repo)
    assert out.kind == "unknown" and "後続のページを読めない" in out.detail


def test_i007_a_next_page_without_a_cursor_is_unknown_without_reading() -> None:
    repo = _repo(head_suites={"pageInfo": {"hasNextPage": True, "endCursor": None}, "nodes": []})
    reader = Reader({})
    out = _stopped(reader, repo)
    assert out.kind == "unknown" and "後続のページを読めない" in out.detail and reader.reads == []


def test_i007_a_first_page_whose_nodes_are_not_a_list_is_unknown() -> None:
    repo = _repo(head_suites={"pageInfo": {"hasNextPage": True, "endCursor": "h1"}, "nodes": None})
    reader = Reader({"h1": _conn([])})
    assert _stopped(reader, repo).kind == "unknown"


def test_i007_a_connection_is_read_up_to_the_cap_minus_one_later_pages(monkeypatch) -> None:
    monkeypatch.setattr(github_guarded_merge, "_connection_cap", lambda: 3)
    repo = _repo(head_suites=_conn([], "h1"))
    reader = Reader({"h1": _conn([], "h2"), "h2": _conn([])})
    github_guarded_merge._read_pages(_bound(), reader, repo)
    assert [key for _, key, _ in reader.reads] == ["h1", "h2"]


def test_i007_a_connection_over_the_cap_is_unknown_after_reading_cap_minus_one_pages(monkeypatch) -> None:
    monkeypatch.setattr(github_guarded_merge, "_connection_cap", lambda: 3)
    repo = _repo(head_suites=_conn([], "h1"), reviews=_conn([], "rv1"))
    reader = Reader({"h1": _conn([], "h2"), "h2": _conn([], "h3"), "rv1": _conn([])})
    out = _stopped(reader, repo)
    assert out.kind == "unknown" and "3 ページを超えた" in out.detail
    assert [key for _, key, _ in reader.reads] == ["h1", "h2"]


def test_i007_the_cap_counts_pages_per_connection(monkeypatch) -> None:
    monkeypatch.setattr(github_guarded_merge, "_connection_cap", lambda: 2)
    repo = _repo(merge_suites=_conn([], "m1"), head_suites=_conn([], "h1"), reviews=_conn([], "rv1"))
    reader = Reader({"m1": _conn([]), "h1": _conn([]), "rv1": _conn([])})
    github_guarded_merge._read_pages(_bound(), reader, repo)
    assert [key for _, key, _ in reader.reads] == ["m1", "h1", "rv1"]
