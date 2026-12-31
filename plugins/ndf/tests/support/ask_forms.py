"""`ndf ask` に渡す質問の、どのテストでも同じ項目と、GitHub の偽の応答（#7587）。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from githubkit import GitHub as Client
from ndf import contracts
from ndf.adapters import github
from ndf.domains.ask.summary import SUBJECT

URL_TARGET = {"kind": "url", "place": "https://docs.example.com/plan", "title": "移行の計画", "version": "2026-12-29"}
_COMMON: dict[str, Any] = {"asks_for": "choice", "target": URL_TARGET, "happens_next": "選んだとおりに作業を始める"}
# 質問に必ず書く、どのテストでも同じ項目。対象は通信しない URL にする
ASKED: dict[str, Any] = {
    **_COMMON,
    "premise": "確かめの場所を選ぶ話",
    "problem": "負荷の確かめを始められない",
    "to_decide": "確かめの場所。決まると確かめを始められる",
}
# 残っている前の形の質問が、3 つの欄の代わりに持つ項目
OLD_ASKED: dict[str, Any] = {**_COMMON, "background": "確かめの場所を選ぶ話", "blocked": "負荷の確かめを始められない"}
# 通信も push もしない根拠
OUTPUT = {"kind": "output", "ref": "a.py", "command": "cat a.py"}

# 依頼の 6 見出しの形の並び（`brief` の `name`）
HEADED_NAMES = ["頼んでいること", "対象", *SUBJECT.values(), "推す回答と理由", "選ぶとどうなるか", "分かったこと・資料"]


def assert_headed(rows: list[dict[str, str]], premise: str, problem: str, to_decide: str) -> None:
    """自分で組む質問か承認の行の見出しと順がそろい、始めの 3 つの欄に、渡した中身がそれぞれ入っている。"""
    assert [row["name"] for row in rows] == HEADED_NAMES
    assert contracts.schema_errors(rows, "schemas/approval-material.schema.json#/$defs/brief") == []
    texts = {row["key"]: row["text"] for row in rows}
    wanted = {"premise": premise, "problem": problem, "to_decide": to_decide}
    assert all(wanted.values()) and {k: v for k, v in wanted.items() if v not in texts[k]} == {}, texts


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
