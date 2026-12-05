"""導入を調べた結果（候補と、候補から外した導入の案内）の形（#5214）。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

# 管理の源を読めないときに、どの導入も候補にしない理由
UNREADABLE = "読めない管理設定"


@dataclass
class Survey:
    """候補（実体のパス）と、候補から外した導入の案内（その導入のパスのどれかが起動できるときだけ出す 1 行）。"""

    roots: list[Path] = field(default_factory=list)
    # 案内の 1 行と、その導入のパスを求める関数（候補が 0 件のときだけ呼ぶ）
    notes: list[tuple[Callable[[], list[Path]], str]] = field(default_factory=list)


def blocked_note(product: str, reason: str) -> str:
    return (
        f"ndf: 導入済みの NDF（{product}）は、{reason}のため、端末の ndf から管理者の許可を確かめられないので起動しない。管理者に確かめる"
    )
