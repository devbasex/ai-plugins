"""Markdown の表の組み立ての包み。製品で tabulate を呼ぶのはこのモジュールだけである（#4330）。

書式は根の `scripts/lib/mdtable.py` と同じで、tabulate の表の形（`TableFormat`）を差し替えて吸収する。

- 列の幅をそろえる空白を入れない（`| a | b |`。差分を小さく保つ）
- 区切りの行は列ごとに同じセル（既定は `---`）
- セルは呼び手が書ける形（`|` の逃がしなど）にしてから渡す。数の字面は書き換えない

    table(["名前", "件数"], [["a", "3"]])
    # ["| 名前 | 件数 |", "| --- | --- |", "| a | 3 |"]
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from typing import Any

RULE = "---"


def _row(cells: Sequence[str]) -> str:
    return "| " + " | ".join(cells) + " |"


@lru_cache(maxsize=None)
def _format(rule: str) -> Any:
    """区切りの行のセルごとの表の形。tabulate は表を組むときだけ読む（起動を縮める）。"""
    from tabulate import TableFormat

    def line(cells: list[str], _widths: list[int], _aligns: list[str]) -> str:
        return _row([c.strip() for c in cells])

    return TableFormat(
        lineabove=None,
        linebelowheader=lambda widths, _aligns: _row([rule] * len(widths)),
        linebetweenrows=None,
        linebelow=None,
        headerrow=line,
        datarow=line,
        padding=0,
        with_header_hide=None,
    )


def table(headers: Sequence[str], rows: Sequence[Sequence[str]], rule: str = RULE) -> list[str]:
    """見出し・区切り・各行の Markdown の行（末尾の改行なし）。"""
    if not rows:  # 行が無いと tabulate は見出しだけを返さない
        return [_row(headers), _row([rule] * len(headers))]
    from tabulate import tabulate

    text = tabulate([list(r) for r in rows], headers=list(headers), tablefmt=_format(rule), disable_numparse=True)
    return text.split("\n")
