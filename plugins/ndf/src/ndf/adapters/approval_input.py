"""ランタイムの会話から NDF の承認待ちを受け取る。"""

from __future__ import annotations

from typing import Mapping

from ndf.adapters import markdown

_GATE_WAIT_LINES = frozenset({"承認待ち: ndf-gate:1", "承認待ち: ndf-gate:2"})


def is_text_gate_wait(runtime: str, reply: str, env: Mapping[str, str]) -> bool:
    """Codex の最終応答の本文が、利用者の回答待ちを明示したか。回答の判定には使わない。"""
    if runtime != "codex" or env.get("NDF_FACTORY_RUN"):
        return False
    text = reply.rstrip()
    last_line = text.replace("\r", "\n").rpartition("\n")[2]
    return last_line in _GATE_WAIT_LINES and markdown.block_kinds(text)[-1] == "other"
