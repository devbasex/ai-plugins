"""相手に接続できない失敗の見分け（#7640）: 名前を引けない・接続できない・途中で切れた場合だけで、断られた・誤りを返された場合は含めない。"""

from __future__ import annotations

import json
from typing import Any, Optional

import httpx
import pytest
from ndf.adapters import claude, http

LOST = [
    "fatal: unable to access 'https://github.com/o/r/': Could not resolve host: github.com",
    "fatal: unable to access 'https://github.com/o/r/': Failed to connect to github.com port 443 after 3 ms: Couldn't connect to server",
    "error: RPC failed; curl 56 Recv failure: Connection reset by peer\nfatal: early EOF",
    "ssh: connect to host github.com port 22: Network is unreachable",
    "ssh: Could not resolve hostname github.com: Temporary failure in name resolution",
    "Get https://redmine.example.com/issues.json: dial tcp: lookup redmine.example.com: no such host",
]
ANSWERED = [
    "fatal: unable to access 'https://github.com/o/r/': The requested URL returned error: 403",
    "error: RPC failed; HTTP 502 curl 22 The requested URL returned error: 502\nfatal: the remote end hung up unexpectedly",
    "git@github.com: Permission denied (publickey).\nConnection closed by remote host",
    "fatal: Authentication failed for 'https://github.com/o/r/'",
    "SSL certificate problem: self-signed certificate. Failed to connect",
    "error: cannot lock ref 'refs/heads/a': is at 1 but expected 2",
]


@pytest.mark.parametrize(("text", "lost"), [*((t, True) for t in LOST), *((t, False) for t in ANSWERED)])
def test_接続できない文だけを見分ける(text: str, lost: bool) -> None:
    assert http.connection_lost(text) is lost


@pytest.mark.parametrize(
    ("text", "status", "unreached"),
    [
        ("API Error: Can't reach the API server — check your internet or DNS (EAI_AGAIN)", None, True),
        ("API Error: Can't reach the API server — check your internet or DNS (ENOTFOUND)", None, True),
        ("API Error: Connection lost mid-response. The response above may be incomplete.", None, True),
        ("API Error: 500 Internal server error", 500, False),
        ("API Error: 529 overloaded (ECONNRESET)", 529, False),
        ("Failed to authenticate. API Error: 401 Invalid bearer token", 401, False),
        ("You've hit your limit", 429, False),
        ("Unable to connect to API: Self-signed certificate detected", None, False),
    ],
)
def test_claude_が_API_に接続できずに終えたかを回答に持つ(text: str, status: Optional[int], unreached: bool) -> None:
    payload: dict[str, Any] = {"type": "result", "is_error": True, "api_error_status": status, "result": text}
    assert claude.parse_reply(json.dumps(payload)).unreached is unreached


def test_断る応答でも_返れば届いている() -> None:
    assert http.responds("https://a.example/", 1, httpx.MockTransport(lambda request: httpx.Response(503)))


def test_応答が無ければ届いていない() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("[Errno -3] Temporary failure in name resolution")

    assert not http.responds("https://a.example/", 1, httpx.MockTransport(refuse))
