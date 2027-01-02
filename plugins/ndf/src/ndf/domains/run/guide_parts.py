"""`read_guides` が読ませる範囲: 文書を見出しごとの所に分け、直した後に読ませ直す所だけを選ぶ（#8130）。"""

from __future__ import annotations

import re
from collections.abc import Collection
from typing import NamedTuple

from ndf.adapters import markdown

TOP = "（最初の見出しより前）"


class Part(NamedTuple):
    """見出しから次の見出しまで。`heading` は上の見出しから ` > ` でつないだ名前（手順ごとに同じ見出しが並んでも見分けるため）。"""

    heading: str
    text: str


def split(text: str) -> list[Part]:
    """文書を、出てくる順の所に分ける。中身が空の所は返さない。"""
    lines = re.findall(r"[^\n]*\n|[^\n]+", text)  # 行の数え方を markdown-it にそろえる（splitlines は \u2028 などでも切る）
    found = markdown.atx_headings(text)
    ends = [*(h.line for h in found), len(lines)]
    parts = [Part(TOP, "".join(lines[: ends[0]]))]
    above: list[markdown.Heading] = []
    for heading, end in zip(found, ends[1:]):
        above = [*(h for h in above if h.level < heading.level), heading]
        parts.append(Part(" > ".join(h.title for h in above), "".join(lines[heading.line : end])))
    return [p for p in parts if p.text.strip()]


def to_reread(before: str, after: str, headings: Collection[str]) -> list[Part]:
    """`before` の見出し `headings` の所が伝わらず、`after` へ直した文書の、読ませ直す所。

    直して見出しが変わるか増えた所も入れる。`headings` がどの見出しとも合わなければ、中身の変わった所にする。"""
    old, new = split(before), split(after)
    had = {p.heading for p in old}
    return [p for p in new if p.heading in headings or p.heading not in had] or [p for p in new if p not in old]
