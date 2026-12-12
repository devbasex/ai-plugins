"""会話の記録の末尾（JSONL）から、hook が要る値を読む（`ndf.domains.hooks.context` から分けた。#5059）。

最後の応答の本文と `uuid`・最後の応答の文脈の量を返す。
"""

from __future__ import annotations

from typing import Any, Optional

from ndf.adapters.transcript import ASSISTANT
from ndf.domains.hooks import tables


def context_tokens(tail: str) -> Optional[int]:
    """会話の記録の末尾から、最後の応答の文脈の量（入力の token と cache の token の和）。無ければ None。"""
    for line in reversed(tail.splitlines()):
        if '"usage"' not in line:
            continue
        rec = tables.json_object(line)
        usage = ((rec or {}).get("message") or {}).get("usage") if rec else None  # noqa: NDF501 ファイル: 応答でない行は usage を持たない
        if isinstance(usage, dict):
            keys = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
            return sum(int(usage.get(k) or 0) for k in keys)  # noqa: NDF501 ファイル: 無い項目は 0 token
    return None


def last_assistant_text(tail: str) -> str:
    """会話の記録の末尾の、最後の `assistant` の記録の本文。無ければ空文字。"""
    for line in reversed(tail.splitlines()):
        rec = tables.json_object(line) if '"assistant"' in line else None
        text = _record_text(rec) if rec else None
        if text is not None:
            return text
    return ""


def last_assistant_uuid(tail: str) -> Optional[str]:
    """会話の記録の末尾の、最後の `assistant` の記録の `uuid`。読めなければ None。"""
    for line in reversed(tail.splitlines()):
        rec = tables.json_object(line) if '"assistant"' in line else None
        if rec and rec.get("type") == ASSISTANT:
            uuid = rec.get("uuid")
            return uuid if isinstance(uuid, str) else None
    return None


def _content(rec: dict[str, Any]) -> Any:
    """会話の記録の 1 レコードの content。`message` が無い・形が違えば None。"""
    message = rec.get("message")
    return message.get("content") if isinstance(message, dict) else None


def _items(content: Any, kind: str) -> list[dict[str, Any]]:
    """content の要素のうち type が `kind` の dict。content が list でなければ空。"""
    if not isinstance(content, list):
        return []
    return [c for c in content if isinstance(c, dict) and c.get("type") == kind]


def _record_text(rec: dict[str, Any]) -> Optional[str]:
    """会話の記録の 1 レコードの本文。text の要素が無ければ None（文字列でない text だけなら空文字）。"""
    texts = [c.get("text") for c in _items(_content(rec), "text")]
    if not texts:
        return None
    return "\n".join(t for t in texts if isinstance(t, str))
