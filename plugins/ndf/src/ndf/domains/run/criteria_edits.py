"""Issue の受け入れ条件の見直し（`criteria_review`）が、直した所を本文へ書く（#7034）。本文を読んで新しい本文を返すだけの純粋な関数。

直すのは、受け入れ条件の章（`HEADINGS`）の箇条書きの行の文だけで、字下げして続く行・行の順・ほかの章は変えない。
チェックの付いた行と、条件の形（`decide:` など）の行は、確かめか判断が済んだか人へ問う行なので直さない。
直す前の文・直した後の文・理由を本文の章 `NOTE_HEADING` に足すので、人が前の文へ戻せる。前の見直しの記録は消さない。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import NamedTuple, Optional

from ndf.core import issue_sections
from ndf.domains.run import start_conditions

# 受け入れ条件を書く章。分けた Issue（`split`）は 2 つめに書く。条件を足すのは、本文にある始めの章（無ければ 1 つめを作る）
HEADINGS = (issue_sections.HEADING, "## 期待する結果")
# 直した所を残す章。`## ndf run` で始め、人の書き換えと見分ける（`leftover.NDF_HEADINGS`）
NOTE_HEADING = "## ndf run が見直した受け入れ条件"
_ROW = re.compile(r"^(?P<head>(?:[-*]|\d+\.)\s+(?:\[[ xX]\]\s+)?)(?P<text>\S.*?)\s*$")


class Edit(NamedTuple):
    """意味を変えない直し 1 件。`old` は直す行の今の文で、None なら漏れていた条件を足す。"""

    old: Optional[str]
    new: str
    why: str


def one_line(text: str) -> str:
    """箇条書きの 1 行に入れる文。改行をまとめ、行頭の箇条書きとチェックボックスを除く。"""
    joined = " ".join(text.split())
    found = _ROW.match(joined)
    return found["text"] if found else joined


def _rows(section: Optional[str]) -> list[tuple[int, str, str]]:
    """章の中身 `section` の箇条書きの (行の添字, 行頭, 文)。コードブロックとコメントの中と、字下げした行は除く。"""
    lines = [] if section is None else section.splitlines()
    found = ((i, _ROW.match(line)) for i, line in issue_sections.outside_fences(lines))
    return [(i, row["head"], row["text"]) for i, row in found if row is not None]


def _editable(head: str, text: str) -> bool:
    return "[x]" not in head.lower() and not start_conditions.typed(text)


def outnumbered(authored: str) -> bool:
    """本文のうち人が書いた所 `authored`（`leftover.authored_text`）で、受け入れ条件（チェックの有無によらない）が無いか、ほかの章の箇条書きの数以下か。

    直すことや守ることを条件より多く並べた Issue では、対応する条件の無い決めごとが残りやすい（#7199）。"""
    criteria = sum(len(_rows(start_conditions.section_text(authored, h))) for h in HEADINGS)
    return len(_rows(authored)) - criteria >= criteria


def editable_rows(body: str) -> list[str]:
    """見直して直せる受け入れ条件の文（上から）。"""
    return [text for h in HEADINGS for _, head, text in _rows(start_conditions.section_text(body, h)) if _editable(head, text)]


def revised(body: str, edits: Sequence[Edit]) -> tuple[str, list[Edit]]:
    """本文の受け入れ条件に `edits` を当てた本文と、当てたもの。見直しの間に人が書き換えて、直す行が無くなった直しは当てない。"""
    swaps = {e.old: e for e in edits if e.old is not None}
    done: list[Edit] = []
    for heading in HEADINGS:
        body, swapped = _swapped(body, heading, swaps)
        done += swapped
    added = [e for e in edits if e.old is None]
    if added:
        heading = next((h for h in HEADINGS if start_conditions.section_text(body, h) is not None), HEADINGS[0])
        body = with_lines(body, heading, [f"- [ ] {e.new}" for e in added])
    return body, [*done, *added]


def _swapped(body: str, heading: str, swaps: Mapping[str, Edit]) -> tuple[str, list[Edit]]:
    """章 `heading` の直せる条件の文を `swaps`（今の文 → 直し）で置き換えた本文と、当てた直し。当てる行が無ければ本文を変えない。"""
    section = start_conditions.section_text(body, heading)
    hits = [(i, head, swaps[text]) for i, head, text in _rows(section) if text in swaps and _editable(head, text)]
    if section is None or not hits:
        return body, []
    lines = section.splitlines()
    for i, head, edit in hits:
        lines[i] = f"{head}{edit.new}"
    return start_conditions.put_section(body, _section(heading, lines), heading), [edit for _, _, edit in hits]


def with_notes(body: str, edits: Sequence[Edit]) -> str:
    """直した所 `edits` を `NOTE_HEADING` の章に足した本文。"""
    return with_lines(body, NOTE_HEADING, [_note(e) for e in edits])


def with_questions(body: str, questions: Sequence[str]) -> str:
    """人へ問う `decide:` の行 `questions` を `## 着手の条件` に足した本文。前からある行（回答の済んだ行も）は変えない。"""
    return with_lines(body, start_conditions.HEADING, [f"- {q}" for q in questions])


def with_material(body: str, material: str) -> str:
    """要求の承認の材料の章 `material`（1 行目が見出し）を、同じ見出しの章と入れ替えた本文。空なら変えない（#7075）。"""
    return start_conditions.put_section(body, material, material.split("\n", 1)[0]) if material else body


def _note(edit: Edit) -> str:
    changed = f"足した: 「{edit.new}」" if edit.old is None else f"直した: 「{edit.old}」→「{edit.new}」"
    return f"- {changed}（理由: {edit.why}）"


def with_lines(body: str, heading: str, lines: Sequence[str]) -> str:
    """本文の見出し `heading` の章の末尾に、まだ無い行 `lines` を足した本文。章が無ければ作る。"""
    section = start_conditions.section_text(body, heading)
    kept = section.splitlines() if section else []
    fresh = [line for line in dict.fromkeys(lines) if line not in kept]
    return start_conditions.put_section(body, _section(heading, [*kept, *fresh]), heading) if fresh else body


def _section(heading: str, lines: Sequence[str]) -> str:
    return f"{heading}\n\n" + "\n".join(lines) + "\n"
