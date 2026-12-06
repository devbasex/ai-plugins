"""ブランチの merge queue の読み取り（`ndf.adapters.merge_queue`）の通信の形。"""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from ndf.adapters import github, github_queue, merge_queue

from ._github_helpers import hub

REPO = "devbasex/ai-plugins"
HEAD = "2bb66a6c14a618cbac108b61737ad49cfb1ac48b"
OTHER = "0" * 40


def _hub(handler: Callable[[httpx.Request], httpx.Response]) -> github.GitHub:
    return hub(REPO, handler)


def test_heads_reads_every_page_then_stops_at_the_limit() -> None:
    """merge queue を `after` のカーソルで先頭から順に全ページ読み、番号と head の SHA をキューの並びで返す。
    キューが無ければ空で、`QUEUE_PAGES` ページで読み切れなければ GitHubError。"""
    seen: list[dict] = []

    def handler_of(pages: dict) -> Callable[[httpx.Request], httpx.Response]:
        def handler(request: httpx.Request) -> httpx.Response:
            variables = json.loads(request.content)["variables"]
            seen.append(variables)
            queue = pages[variables["after"]]
            return httpx.Response(200, json={"data": {"repository": {"mergeQueue": queue}}})

        return handler

    def page(nodes: list[tuple], cursor: str | None) -> dict:
        info = {"hasNextPage": cursor is not None, "endCursor": cursor}
        return {"entries": {"nodes": [{"pullRequest": {"number": n, "headRefOid": h}} for n, h in nodes], "pageInfo": info}}

    pages = {None: page([(8, HEAD)], "c1"), "c1": page([("9", OTHER)], None)}
    assert merge_queue.heads(_hub(handler_of(pages)), "main") == [(8, HEAD), (9, OTHER)]
    owner, name = REPO.split("/")
    assert seen == [
        {"owner": owner, "name": name, "branch": "main", "after": None},
        {"owner": owner, "name": name, "branch": "main", "after": "c1"},
    ]
    assert merge_queue.heads(_hub(handler_of({None: None})), "main") == []
    seen.clear()
    with pytest.raises(github.GitHubError, match=f"merge queue を {merge_queue.QUEUE_PAGES} ページで読み切れない"):
        merge_queue.heads(_hub(handler_of({None: page([], "c1"), "c1": page([], "c1")})), "main")
    assert len(seen) == merge_queue.QUEUE_PAGES


# ---- github_queue: 前に並ぶ項目の読み取り（#5099）----


def _entry(number: int, head: str, position: int, at: str = "2026-12-02T00:00:00Z") -> dict:
    return {"position": position, "enqueuedAt": at, "pullRequest": {"number": number, "headRefOid": head}}


def _queue_handler(pages: dict) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        after = json.loads(request.content)["variables"]["after"]
        return httpx.Response(200, json={"data": {"repository": {"mergeQueue": pages[after]}}})

    return handler


def _qpage(nodes: list[dict], cursor: str | None) -> dict:
    return {"entries": {"nodes": nodes, "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor}}}


def test_queue_items_reads_position_and_flags_incomplete() -> None:
    pages = {None: _qpage([_entry(8, HEAD, 1)], "c1"), "c1": _qpage([_entry(9, OTHER, 2)], None)}
    read = github_queue.queue_items(_hub(_queue_handler(pages)), "main", 10)
    assert read.complete and [(i.number, i.head, i.position) for i in read.items] == [(8, HEAD, 1), (9, OTHER, 2)]
    assert github_queue.queue_items(_hub(_queue_handler({None: None})), "main", 10) == github_queue.QueueRead((), True)
    loop = {None: _qpage([_entry(1, HEAD, 1)], "c1"), "c1": _qpage([_entry(2, HEAD, 2)], "c1")}
    cut = github_queue.queue_items(_hub(_queue_handler(loop)), "main", 2)
    assert not cut.complete and len(cut.items) == 2


def _files_hub(pr_reads: list[dict], file_pages: dict[int, list[dict]]) -> tuple[github.GitHub, list[str]]:
    reads = list(pr_reads)
    log: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/files"):
            page = int(request.url.params["page"])
            log.append(f"files{page}")
            return httpx.Response(200, json=file_pages.get(page, []))
        log.append("pr")
        body = reads.pop(0) if len(reads) > 1 else reads[0]
        return httpx.Response(200, json=body)

    return _hub(handler), log


def _pr(head: str = HEAD, base_sha: str | None = "b1", changed: int | None = 1) -> dict:
    return {"head": {"sha": head}, "base": {"ref": "main", "sha": base_sha}, "changed_files": changed}


def _f(name: str, status: str = "modified", previous: str | None = None) -> dict:
    row = {"filename": name, "status": status}
    if previous:
        row["previous_filename"] = previous
    return row


def test_pull_files_single_page_and_rename() -> None:
    hub_, log = _files_hub([_pr(changed=2)], {1: [_f("a.py"), _f(".ndf/project.json", "renamed", "old.json")]})
    got = github_queue.pull_files(hub_, 7, 3)
    assert got.complete and got.head == HEAD and got.base == "main@b1"
    assert got.paths == {"a.py", ".ndf/project.json", "old.json"} and not got.unknown_origin
    assert log == ["pr", "files1", "pr"]
    assert github_queue.may_change(got, "old.json") and not github_queue.may_change(got, "zzz")


def test_pull_files_unknown_origin_and_count_mismatch() -> None:
    hub_, _ = _files_hub([_pr(changed=1)], {1: [_f("n.json", "renamed")]})
    got = github_queue.pull_files(hub_, 7, 3)
    assert got.unknown_origin and github_queue.may_change(got, "other")
    hub_, _ = _files_hub([_pr(changed=5)], {1: [_f("a")]})
    assert not github_queue.pull_files(hub_, 7, 2).complete


def test_pull_files_rereads_when_head_changes_between_pages() -> None:
    full = [_f(f"f{i}") for i in range(100)]
    reads = [_pr(HEAD, "b1", 101), _pr(OTHER, "b1", 101), _pr(OTHER, "b1", 101), _pr(OTHER, "b1", 101)]
    hub_, log = _files_hub(reads, {1: full, 2: [_f("last")]})
    got = github_queue.pull_files(hub_, 7, 3)
    assert got.complete and got.head == OTHER and len(got.paths) == 101
    assert log.count("files1") == 2
    hub_, _ = _files_hub([_pr(HEAD, "b1", 101), _pr(HEAD, "b2", 101)] * 5, {1: full, 2: [_f("last")]})
    assert not github_queue.pull_files(hub_, 7, 1).complete


def test_pull_files_3000_limit_and_missing_base() -> None:
    pages = {p: [_f(f"f{p}-{i}") for i in range(100)] for p in range(1, 31)}
    hub_, _ = _files_hub([_pr(changed=3000)], pages)
    assert github_queue.pull_files(hub_, 7, 3).complete
    hub_, _ = _files_hub([_pr(changed=3001)], pages)
    assert not github_queue.pull_files(hub_, 7, 3).complete
    hub_, _ = _files_hub([_pr(base_sha=None, changed=1)], {1: [_f("a")]})
    assert not github_queue.pull_files(hub_, 7, 3).complete


def test_may_change_treats_incomplete_as_true() -> None:
    files = github_queue.PullFiles(HEAD, "main@b1", frozenset(), False, False)
    assert github_queue.may_change(files, ".ndf/project.json")


def test_queue_items_flags_overlapping_positions_and_raises_on_null_pull() -> None:
    pages = {None: _qpage([_entry(8, HEAD, 100)], "c1"), "c1": _qpage([_entry(9, OTHER, 100)], None)}
    assert not github_queue.queue_items(_hub(_queue_handler(pages)), "main", 10).complete
    nulled = {None: _qpage([{"position": 1, "enqueuedAt": "t", "pullRequest": None}], None)}
    with pytest.raises(github.GitHubError):
        github_queue.queue_items(_hub(_queue_handler(nulled)), "main", 10)


def test_pull_files_rejects_malformed_rows_and_skips_files_without_count() -> None:
    hub_, _ = _files_hub([_pr(changed=1)], {1: [{"status": "modified"}]})
    with pytest.raises(github.GitHubError):
        github_queue.pull_files(hub_, 7, 3)
    hub_, log = _files_hub([_pr(changed=None)], {1: [_f("a")]})
    assert not github_queue.pull_files(hub_, 7, 2).complete
    assert log == ["pr", "pr", "pr"]


def test_queue_items_flags_position_gap_and_null_entries() -> None:
    pages = {None: _qpage([_entry(8, HEAD, 100)], "c1"), "c1": _qpage([_entry(9, OTHER, 102)], None)}
    assert not github_queue.queue_items(_hub(_queue_handler(pages)), "main", 10).complete
    for bad in ({"entries": None}, {"entries": {"nodes": None, "pageInfo": {"hasNextPage": False, "endCursor": None}}}):
        with pytest.raises(github.GitHubError):
            github_queue.queue_items(_hub(_queue_handler({None: bad})), "main", 10)


def test_pull_files_rejects_missing_status_and_empty_previous_and_skips_recheck_on_mismatch() -> None:
    hub_, _ = _files_hub([_pr(changed=1)], {1: [{"filename": "a"}]})
    with pytest.raises(github.GitHubError):
        github_queue.pull_files(hub_, 7, 3)
    hub_, _ = _files_hub([_pr(changed=1)], {1: [{**_f("n.json", "renamed"), "previous_filename": ""}]})
    assert github_queue.pull_files(hub_, 7, 3).unknown_origin
    hub_, log = _files_hub([_pr(changed=5)], {1: [_f("a")]})
    assert not github_queue.pull_files(hub_, 7, 1).complete
    assert log == ["pr", "files1", "pr", "files1"]


def test_queue_items_flags_duplicate_pull_across_pages() -> None:
    pages = {None: _qpage([_entry(8, HEAD, 100)], "c1"), "c1": _qpage([_entry(8, HEAD, 101)], None)}
    assert not github_queue.queue_items(_hub(_queue_handler(pages)), "main", 10).complete


def test_pull_files_requires_count_match_at_limit_and_rejects_empty_status() -> None:
    pages = {p: [_f(f"f{p}-{i}") for i in range(100)] for p in range(1, 31)}
    hub_, _ = _files_hub([_pr(changed=2999)], pages)
    assert not github_queue.pull_files(hub_, 7, 1).complete
    hub_, _ = _files_hub([_pr(changed=1)], {1: [{"filename": "a", "status": ""}]})
    with pytest.raises(github.GitHubError):
        github_queue.pull_files(hub_, 7, 3)
