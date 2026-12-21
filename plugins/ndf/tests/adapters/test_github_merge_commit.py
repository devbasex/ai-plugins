"""マージの応答からマージコミットを返すこと（#4369）。単位を流す処理は、この値までスプリントの作業場所を進める。"""

from __future__ import annotations

import httpx

from .test_github import REPO, Server, _hub, _pull


def test_merge_returns_the_merge_commit_from_the_response() -> None:
    landed = "c" * 40
    server = Server({
        ("GET", f"/repos/{REPO}/pulls/7"): [httpx.Response(200, json=_pull())],
        ("PUT", f"/repos/{REPO}/pulls/7/merge"): [httpx.Response(200, json={"merged": True, "sha": landed})],
    })  # fmt: skip
    assert _hub(server).merge(7).merge_sha == landed
