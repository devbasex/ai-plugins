"""`ndf ask` に渡す質問の、どのテストでも同じ項目と、GitHub の偽の応答（#7587）。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from githubkit import GitHub as Client
from ndf.adapters import github

URL_TARGET = {"kind": "url", "place": "https://docs.example.com/plan", "title": "移行の計画", "version": "2026-12-29"}
# 依頼の 4 項目。対象は通信しない URL にする
FOUR: dict[str, Any] = {
    "asks_for": "choice",
    "target": URL_TARGET,
    "background": "確かめの場所を選ぶ話",
    "happens_next": "選んだとおりに作業を始める",
}
# 通信も push もしない根拠
OUTPUT = {"kind": "output", "ref": "a.py", "command": "cat a.py"}


def serve_github(monkeypatch: pytest.MonkeyPatch, answers: dict[str, Any]) -> None:
    """要求のパス（`ref` があれば `<パス>@<ref>`）→ 応答の本文か状態か例外で、GitHub を差し替える。無いパスは 404。"""

    def handler(request: httpx.Request) -> httpx.Response:
        ref = request.url.params.get("ref")
        answer = answers.get(request.url.path + (f"@{ref}" if ref else ""), 404)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer, json={"message": "x"}) if isinstance(answer, int) else httpx.Response(200, json=answer)

    api = Client("t", transport=httpx.MockTransport(handler), http_cache=False, auto_retry=False)
    monkeypatch.setattr(github, "client", lambda: api)


def issue_answer(number: int, *, pull: bool = False, title: str = "題", body: str = "本文") -> dict[str, Any]:
    """Issue の API の応答。"""
    url = f"https://github.com/o/r/{'pull' if pull else 'issues'}/{number}"
    return {"html_url": url, "updated_at": "2026-12-29T00:00:00Z", "title": title, "body": body}
