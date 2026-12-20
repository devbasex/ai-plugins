"""会話の記録から、`ndf run --status <番号> --json` と `ndf supervisor --status --json` の `talks` を作る（#6564）。

SSOT は記録（`ndf run` は Issue の記録の `talk_calls`、`ndf supervisor` は計画の `judgments` の `talk`）で、ここは読んで会話ごとにまとめるだけにする。
会話を残さない形（`fresh`）の呼び出しは、会話の記録が残らないので `talks` に出さない。
会話の記録のファイル（`transcript`）・セクレタリーの中継の名前（`relay`）・A/B テストの群（`arm`）・終わった時刻と消す予定の時刻は、
それを持つ形（続ける会話・セクレタリー・A/B テスト）を作るまで null で出す。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from ndf.domains.run import talk_form_decide


def rows(calls: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """呼び出しの記録 `calls`（工程・会話のキー・形・会話の ID・替えた理由・時刻・額）を、会話（キーと会話の ID）ごとにまとめた一覧。"""
    found: dict[tuple[str, Any], dict[str, Any]] = {}
    for call in calls:
        if call["form"] == talk_form_decide.FRESH:
            continue
        row = found.setdefault((call["key"], call["session"]), _first_row(call))
        row["calls"].append({"step": call["step"], "at": call["at"], "usd": call["usd"], "fallback": call.get("fallback")})
    return list(found.values())


def _first_row(first: Mapping[str, Any]) -> dict[str, Any]:
    """会話の最初の呼び出し `first` から作る、会話 1 つの行（呼び出しの一覧は空）。"""
    return {
        "key": first["key"],
        "form": first["form"],
        "arm": None,
        "session": first["session"],
        "transcript": None,
        "relay": None,
        "started_at": first["at"],
        "ended_at": None,
        "keep_until": None,
        "calls": [],
    }


def judge_calls(judgments: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """計画の判断の記録 `judgments` のうち会話の記録を持つものを、`rows` が読む呼び出しの記録にする。"""
    return [{**j["talk"], "step": "judge", "at": j["at"], "usd": j["usd"]} for j in judgments if j.get("talk")]
