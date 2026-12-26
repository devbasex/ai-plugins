"""健全さの見張りの `token-use`（#7275）の材料のうち、会話の記録から読むもの: 会話を利用者の入力ごとのやり取りに分け、使ったトークンと実例を取り出す。

計画の履歴にも `ndf run` の記録にも残らない会話のうち、次の 2 つを見分ける。どちらでもないやり取り（人との会話など）は数えない。

| 使った先 | 見分け方 |
| --- | --- |
| バトラー | 会話の始めに、バトラーの hook（`hooks.guards.butler`）が入れた文がある |
| 見張りの知らせで起きたオーガナイザーの応答 | 入力に、計画の見張りの hook（`hooks.queue_watch`）の起床の文がある |
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import transcript
from ndf.domains.hooks import queue_watch
from ndf.domains.hooks.guards import butler
from ndf.domains.records import jsonl
from ndf.domains.records.usage_decide import Usage, parse_time, usage_of

BUTLER, WAKE = "butler", "wake"
_WAKE_HEAD = queue_watch.WAKE_TEXT.partition("\n")[0]
_HOOK_TEXT = "hook_additional_context"
_QUEUED = "queued_command"


@dataclass
class Turn:
    """利用者の入力 1 つと、それへの応答。`used` は応答の ID → 使用量（同じ ID の行は最後のものを採る）。"""

    source: Optional[str]
    asked: str
    at: Optional[datetime] = None
    used: dict[str, Usage] = field(default_factory=dict)
    answered: str = ""

    def total(self) -> Usage:
        out = Usage()
        for one in self.used.values():
            out = out.plus(one)
        return out

    def take_reply(self, entry: Mapping[str, Any]) -> None:
        """応答の行 1 つの使用量と回答を足す。"""
        message = entry["message"]
        got = usage_of(message.get("usage"))
        if got is not None:
            self.used[transcript.message_id(entry) or str(entry.get("uuid"))] = got
            self.at = parse_time(entry.get(transcript.TIMESTAMP)) or self.at
        self.answered = _spoken(message.get("content")) or self.answered


def _spoken(content: Any) -> str:
    """入力の中身の文。文が無ければ（Tool の結果だけなど）空。"""
    if isinstance(content, str):
        return content
    blocks = content if isinstance(content, list) else []
    return "\n".join(b["text"] for b in blocks if isinstance(b, dict) and b.get("type") == "text")


def _attached(entry: Mapping[str, Any], kind: str) -> Mapping[str, Any]:
    found = entry.get("attachment")
    return found if isinstance(found, Mapping) and found.get("type") == kind else {}


def _input_of(entry: Mapping[str, Any]) -> str:
    """利用者の入力の文。入力の行でなければ空（Tool の結果・hook の注記・圧縮の要約は、前の入力の続き）。"""
    if entry.get("type") == "user" and not entry.get("isMeta") and not entry.get("isCompactSummary"):
        message = entry.get("message")
        return _spoken(message.get("content")) if isinstance(message, Mapping) else ""
    return _spoken(_attached(entry, _QUEUED).get("prompt"))


def turns(path: Path) -> Iterator[Turn]:
    """会話の記録の、利用者の入力ごとのやり取り。サブエージェントの応答は数えない。"""
    entries, _broken = jsonl.parse_lines(path.read_text(encoding="utf-8", errors="replace").splitlines())
    role, now = None, None
    for entry in entries:
        if butler.HEAD in json.dumps(_attached(entry, _HOOK_TEXT).get("content"), ensure_ascii=False):
            role = BUTLER
        asked = _input_of(entry)
        if asked:
            if now is not None:
                yield now
            now = Turn(role or (WAKE if _WAKE_HEAD in asked else None), asked)
        elif now is not None and transcript.is_reply_line(entry):
            now.take_reply(entry)
    if now is not None:
        yield now


def recent_talks(folder: Path, since: datetime) -> list[Path]:
    """`since` から後に書かれた会話の記録（新しい順）。"""
    found = [(path.stat().st_mtime, path) for path in folder.glob("*.jsonl")]
    return [path for at, path in sorted(found, reverse=True) if at >= since.timestamp()]
