"""文書の書き方・直し方の基準（`contracts/data/writing-criteria.md`）の本文を読む（#4285 の決定 2・6）。

AI への指示に入れる本文の出所はここだけで、cross-review・worker・読み手役の指示が使う。
"""

from __future__ import annotations

from ndf import contracts

CRITERIA = "data/writing-criteria.md"
# 通じない文の 4 つの型と 2 つの区分のセクションの見出し
TYPES_HEADING = "## 3. 読み手に通じない文の 4 つの型"
_SECTION = "## "
# 現状と改善の案の書き分けの小見出しを囲む行。外す範囲は見出しの文ではなくこの 2 行で決める（#4543 の決定 6）
DISTINCTION_BEGIN = "<!-- ndf-distinction-begin -->"
DISTINCTION_END = "<!-- ndf-distinction-end -->"


class CriteriaBroken(contracts.ContractError):
    """基準の本文が読めない・見出しが無い。"""


@contracts.cached_reader
def criteria() -> str:
    """基準の全文。読めなければ `CriteriaBroken`。"""
    with contracts.raised_as(CriteriaBroken):
        return contracts.load_text(CRITERIA)


def types_section() -> str:
    """通じない文の 4 つの型と 2 つの区分のセクション。見出しが無ければ `CriteriaBroken`。"""
    return _section(TYPES_HEADING, (_SECTION,))


def _section(heading: str, ends: tuple[str, ...]) -> str:
    """見出し `heading` から、`ends` のどれかで始まる次の行の前まで。見出しが無ければ `CriteriaBroken`。"""
    lines = criteria().splitlines()
    if heading not in lines:
        raise CriteriaBroken(f"文書の基準 {CRITERIA} に見出し「{heading}」が無い")
    start = lines.index(heading)
    rest = lines[start + 1 :]
    end = next((i for i, line in enumerate(rest) if line.startswith(ends)), len(rest))
    return "\n".join([heading, *rest[:end]]).strip()


def without_distinction(text: str) -> str:
    """目印の行で囲まれた範囲を、目印の行ごと除いた本文。目印が対にならなければ `CriteriaBroken`。"""
    kept: list[str] = []
    inside = False
    for line in text.splitlines(keepends=True):
        mark = line.strip()
        if mark in (DISTINCTION_BEGIN, DISTINCTION_END):
            opening = mark == DISTINCTION_BEGIN
            if opening == inside:
                raise CriteriaBroken(f"文書の基準 {CRITERIA} の目印 {mark} が対になっていない")
            inside = opening
        elif not inside:
            kept.append(line)
    if inside:
        raise CriteriaBroken(f"文書の基準 {CRITERIA} の目印 {DISTINCTION_BEGIN} が閉じていない")
    return "".join(kept)
