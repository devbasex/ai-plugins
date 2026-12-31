"""初見の AI（#7825・#7827）の作り物: 回答の形と、起動の代わり。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.adapters import claude
from ndf.domains.run import account

UNKNOWN, PLAIN = "説明が無く分からない", "ふつうの言葉の組み合わせで分かる"


def reading(*unclear: str, words: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """`unclear` の項目だけ回答できず、`words`（言葉 → 読み方）を挙げた回答。"""
    names = ("topic", "problem", "to_decide", "effects")
    rows = {n: {"answer": f"{n} の回答", "understood": n not in unclear, "missing": f"{n} を足す" if n in unclear else ""} for n in names}
    return {**rows, "unexplained": [{"word": w, "reading": r} for w, r in (words or {}).items()]}


class Reader:
    """起動しようとした初見の AI の代わり。`answer` を返し（None なら決まった形で返らない）、受け取ったものを残す。
    初見の AI でない起動（承認の資料を書く AI）には `drafts` を順に返し（最後の 1 つは繰り返す）、指示を `draft_prompts` に残す。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.answer: Optional[dict[str, Any]] = reading()
        self.calls: list[tuple[list[str], str, list[Path]]] = []
        self.drafts: list[dict[str, Any]] = []
        self.draft_prompts: list[str] = []

        def call(argv: list[str], prompt: str, _timeout: float, cwd: Path, _options: claude.LaunchOptions) -> claude.ClaudeReply:
            answer = self.answer
            if "haiku" in argv:
                self.calls.append((list(argv), prompt, list(cwd.iterdir())))
            else:
                self.draft_prompts.append(prompt)
                answer = self.drafts[min(len(self.draft_prompts), len(self.drafts)) - 1]
            usage = {"input_tokens": 900, "output_tokens": 100}
            body = {"type": "result", "structured_output": answer, "result": "回答の末尾", "usage": usage, "total_cost_usd": 0.001}
            return claude.parse_reply(json.dumps(body))

        monkeypatch.setattr(claude, "call_claude", call)
        monkeypatch.setattr(account, "pick_account", lambda *_: None)
