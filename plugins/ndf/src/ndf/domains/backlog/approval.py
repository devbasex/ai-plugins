"""棚卸しが使う、Issue の承認の検証の口（#7596）。

検証の中身は `domains/run`（`issue_approval`）が持つ。`run` は `backlog` を読むので、ここには口の形だけを置き、実体は `ndf issues` のエントリポイント
（`domains/run/issues_cli`）が引数で渡す。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple, Optional, Protocol


class Content(NamedTuple):
    """AI へ渡してよい題と本文（基準の内容）。"""

    title: str
    body: str


class Seen(NamedTuple):
    """Issue 1 件の検証の回答。

    `is_settled` は承認の済んでいない内容が無いか（棚卸しが書き込んでよいか）、`author` は作成した人の名前（読めなければ None）、
    `content` は渡してよい題と本文（伏せるなら None）、`fault` は検証できなかった理由（できれば空）。"""

    is_settled: bool
    author: Optional[str]
    content: Optional[Content]
    fault: str = ""


class Gate(Protocol):
    """Issue の承認の検証と、渡せるコメントの読み取り。"""

    def look(self, number: int) -> Seen: ...

    def comments(self, number: int) -> str: ...


def waiting_faults(gate: Gate, numbers: Iterable[int]) -> dict[int, str]:
    """`numbers` のうち、承認の済んでいない内容がある（棚卸しが書き込まない）Issue と、検証できなかった理由（できれば空）。番号の順。"""
    seen = {n: gate.look(n) for n in sorted(set(numbers))}
    return {n: answer.fault for n, answer in seen.items() if not answer.is_settled}
