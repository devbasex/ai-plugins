"""設計書か画面モックを先に作るかの判定（#7261）を、Issue の本文の章 `HEADING` に書く形と読む形。文を読んで返すだけの純粋な関数。

起票する人か AI が書いても、`ndf run` が書いても、人が書き換えても、同じ 1 行を読む:

    - 先に作る（画面モック・設計書）: <当たった行と理由>
    - 先に作らない: <当たった行と理由>

括弧の作るものと、`:` の後の理由は、人が書くときは省いてよい。判定する工程は `design_judge` が持つ。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, NamedTuple, Optional

from ndf.core import issue_body
from ndf.domains.run import criteria_edits, start_conditions

HEADING = issue_body.DESIGN_FIRST_HEADING
# 従う判定を残す記録の項目: `first`・`makes`・`why`（`Verdict`）
KEY = "design_first"
MOCK, DOCUMENT = "画面モック", "設計書"
# AI の回答（`design_first.schema.json`）の真偽の項目から、本文に書く名前へ
MAKES = {"screen_mock": MOCK, "design_document": DOCUMENT}
_ROW = re.compile(r"^[-*]\s+先に作(?P<how>る|らない)(?:\s*[（(](?P<note>[^（）()]*)[）)])?\s*(?:[:：]\s*(?P<why>.*?)\s*)?$", re.MULTILINE)


class Verdict(NamedTuple):
    """設計書か画面モックを先に作るかの判定。`makes` は先に作るもの（`MOCK`・`DOCUMENT`）。人が書き分けなければ、先に作る判定でも空。"""

    first: bool
    makes: tuple[str, ...]
    why: str


class UnreadableVerdict(ValueError):
    """本文の判定の章に文があるが、判定が 1 つに決まらない。"""


def from_answer(answer: Mapping[str, Any]) -> Verdict:
    """AI の回答（`design_first.schema.json`）の判定。"""
    row, reason = (criteria_edits.one_line(answer[k]) for k in ("row", "reason"))
    makes = tuple(name for key, name in MAKES.items() if answer[key])
    return Verdict(bool(makes), makes, f"{row}（理由: {reason}）")


def verdict_line(verdict: Verdict) -> str:
    """判定の章に書く 1 行。"""
    made = f"（{'・'.join(verdict.makes)}）" if verdict.makes else ""
    why = f": {verdict.why}" if verdict.why else ""
    return f"- 先に作{'る' if verdict.first else 'らない'}{made}{why}"


def first_in(body: Optional[str]) -> Optional[bool]:
    """本文の判定が先に作るか。判定が無いか、1 つに決まらなければ None。"""
    text = start_conditions.section_text(body, HEADING)
    rows = [] if text is None else [row["how"] for row in _ROW.finditer(text)]
    return rows == ["る"] if len(rows) == 1 else None


def verdict_of(body: Optional[str]) -> Optional[Verdict]:
    """本文の判定。章が無いか空なら None。文があるのに判定が 1 つに決まらなければ `UnreadableVerdict`。"""
    text = start_conditions.section_text(body, HEADING)
    if not text:
        return None
    rows = [row.groupdict("") for row in _ROW.finditer(text)]
    if len(rows) != 1:
        raise UnreadableVerdict(f"判定の行が 1 つに決まらない（{len(rows)} 行）")
    how, note, why = rows[0].values()
    if how == "らない":
        return Verdict(False, (), why if why else note)
    named = [name for name in re.split(r"[・、,\s]+", note) if name]
    if unknown := [name for name in named if name not in MAKES.values()]:
        raise UnreadableVerdict(f"先に作るものが {MOCK}・{DOCUMENT} のどれでもない: {'・'.join(unknown)}")
    return Verdict(True, tuple(name for name in MAKES.values() if name in named), why)
