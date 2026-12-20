"""会話の記録の末尾（JSONL）から、hook が要る値を読む（`ndf.domains.hooks.context` から分けた。#5059）。

最後の応答の本文と `uuid`・今の利用者の入力の後に `AskUserQuestion` で問うたか・最後の応答の文脈の量を返す。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Optional

from ndf.adapters.transcript import ASSISTANT
from ndf.domains.hooks import tables

# 人へ問う Tool の名前（会話の記録の `tool_use` の `name`）
_ASK_TOOL = "AskUserQuestion"
# ファイルを書く Tool（会話の記録の `tool_use` の `name`。どれも `input.file_path` に書く先を持つ）。引継ぎ文書を書いたかを読む側が使う
WRITE_TOOLS = ("Write", "Edit", "MultiEdit")


def asked_since_prompt(tail: str) -> bool:
    """会話の記録の末尾を後ろから読み、利用者の入力に当たる前に `AskUserQuestion` の呼び出しがあれば真。

    Tool の結果だけを持つ `user` の行と、Claude Code が書くメタの行（`isMeta` が真）は利用者の入力に数えない
    （`ndf.domains.relay.context_records._user_text` と同じ条件）。末尾に利用者の入力が無ければ、読めた範囲で探す。
    """
    return any(_has_ask(content) for content in _contents_since_prompt(tail, _ASK_TOOL))


def written_since_prompt(tail: str, tools: tuple[str, ...]) -> list[str]:
    """今の利用者の入力の後に、`tools` の呼び出し（Write・Edit など）が書いた先（`file_path`）。古い順。

    利用者の入力の数え方は `asked_since_prompt` と同じ。末尾に利用者の入力が無ければ、読めた範囲で探す。
    """
    found: list[str] = []
    for content in _contents_since_prompt(tail, '"tool_use"'):
        for item in reversed(_items(content, "tool_use")):
            given = item.get("input")
            path = given.get("file_path") if isinstance(given, dict) and item.get("name") in tools else None
            if isinstance(path, str):
                found.append(path)
    return found[::-1]


def last_tool_result(tail: str) -> Optional[tuple[str, str]]:
    """会話の記録の末尾を後ろから読み、最後の Tool の結果（`tool_result`）の `tool_use_id` と本文。無ければ None（#5350）。"""
    for line in reversed(tail.splitlines()):
        rec = tables.json_object(line) if '"tool_result"' in line else None
        found = _items(_content(rec), "tool_result") if rec else []
        if found:
            key = found[-1].get("tool_use_id")
            return (key, _tool_result_text(found[-1].get("content"))) if isinstance(key, str) else None
    return None


def _tool_result_text(content: Any) -> str:
    """Tool の結果の本文。文字列か text の要素の並び（ほかの形は空文字）。"""
    if isinstance(content, str):
        return content
    texts = [c.get("text") for c in _items(content, "text")]
    return "\n".join(t for t in texts if isinstance(t, str))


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


def _contents_since_prompt(tail: str, marker: str) -> Iterator[Any]:
    """会話の記録の末尾を後ろから読み、利用者の入力（`_is_user_input`）に当たるまでの行の `content`（新しい順）。

    `"user"` も `marker` も含まない行と、オブジェクトとして読めない行は飛ばす。
    """
    for line in reversed(tail.splitlines()):
        if '"user"' not in line and marker not in line:
            continue
        rec = tables.json_object(line)
        if rec is None:
            continue
        content = _content(rec)
        if _is_user_input(rec, content):
            return
        yield content


def _content(rec: dict[str, Any]) -> Any:
    """会話の記録の 1 レコードの content。`message` が無い・形が違えば None。"""
    message = rec.get("message")
    return message.get("content") if isinstance(message, dict) else None


def _items(content: Any, kind: str) -> list[dict[str, Any]]:
    """content の要素のうち type が `kind` の dict。content が list でなければ空。"""
    if not isinstance(content, list):
        return []
    return [c for c in content if isinstance(c, dict) and c.get("type") == kind]


def _is_prompt(content: Any) -> bool:
    """利用者の入力の content か（文字列か text の要素を持つ）。Tool の結果だけを持つ行は偽。"""
    if isinstance(content, str):
        return True
    return bool(_items(content, "text"))


def _is_user_input(rec: dict[str, Any], content: Any) -> bool:
    """利用者の入力のレコードか。`user` の行のうち、メタの行（`isMeta` が真）と Tool の結果だけを持つ行は偽。"""
    return rec.get("type") == "user" and not rec.get("isMeta") and _is_prompt(content)


def _has_ask(content: Any) -> bool:
    """`AskUserQuestion` の呼び出しを持つ content か。"""
    return any(c.get("name") == _ASK_TOOL for c in _items(content, "tool_use"))


def _record_text(rec: dict[str, Any]) -> Optional[str]:
    """会話の記録の 1 レコードの本文。text の要素が無ければ None（文字列でない text だけなら空文字）。"""
    texts = [c.get("text") for c in _items(_content(rec), "text")]
    if not texts:
        return None
    return "\n".join(t for t in texts if isinstance(t, str))
