"""文書の断片の分け方・組み立て方・網羅の判定（純粋な関数。#6088）。

文書の一式を、リポジトリには細かい断片（`docs/<対象>/fragments/<文書のパス>/<順番>[-<名前>].md`）で置き、
組み立てた文書（`docs/<対象>/<文書のパス>.md`）は追跡しない。並行する Issue が同じセクションへ書き足すとき、
同じファイルに行を足さずに別名のファイルを足すので、マージで衝突しない。

断片は段落・見出し・コードブロック・表の 1 行・箇条書きの 1 項目のどれか 1 つである。組み立ては断片を順番の
昇順に並べ、空行を挟んでつなぐ。表の行と箇条書きの項目は、前の断片と同じ表・同じ箇条書きの続きなら空行を挟まない。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

# 分けるときの順番の間隔。間に断片を足せるように空ける
STEP = 100
# 順番の桁数の最小
WIDTH = 5
# 箇条書きの項目の始まり（記号の箇条書き・番号の箇条書き）
LIST_ITEM = re.compile(r"^(?:([-*+])|(\d+)\.) ")
# 断片のファイル名（順番・任意の名前）
NAME = re.compile(r"^(\d+)(?:-[^/]+)?\.md$")
FENCE = re.compile(r"^(```|~~~)")


class PartsError(ValueError):
    """断片の名前が決まりに合わない・網羅の設定が読めない。"""


def _fenced_blocks(lines: Sequence[str]) -> list[list[str]]:
    """空行で区切ったかたまり。コードブロックと先頭の frontmatter は中の空行で切らない。"""
    blocks: list[list[str]] = []
    cur: list[str] = []
    fence = ""
    i = 0
    if lines and lines[0] == "---" and "---" in lines[1:]:
        end = lines.index("---", 1)
        blocks.append(list(lines[: end + 1]))
        i = end + 1
    for line in lines[i:]:
        if fence:
            cur.append(line)
            if line.startswith(fence):
                fence = ""
            continue
        m = FENCE.match(line)
        if m:
            fence = m.group(1)
            cur.append(line)
            continue
        if line.strip():
            cur.append(line)
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    return blocks


def _block_parts(block: list[str]) -> list[list[str]]:
    """表は見出しの 2 行と各行に、箇条書きは項目ごとに分ける。ほかは 1 つ。"""
    if len(block) > 2 and all(line.startswith("|") for line in block):
        return [block[:2]] + [[row] for row in block[2:]]
    if LIST_ITEM.match(block[0]):
        items: list[list[str]] = []
        for line in block:
            if LIST_ITEM.match(line) or not items:
                items.append([line])
            else:
                items[-1].append(line)
        return items
    return [block]


def split_parts(text: str) -> list[str]:
    """文書を断片の並びに分ける。各断片は末尾に改行を 1 つ持つ。"""
    return ["\n".join(p) + "\n" for b in _fenced_blocks(text.splitlines()) for p in _block_parts(b)]


def _tight(prev: str, nxt: str) -> bool:
    """`nxt` が `prev` と同じ表・同じ箇条書きの続きか（空行を挟まない）。"""
    last = prev.rstrip("\n").splitlines()[-1] if prev.strip() else ""
    first = nxt.splitlines()[0] if nxt.strip() else ""
    if first.startswith("|") and last.startswith("|"):
        return True
    a, b = LIST_ITEM.match(prev.splitlines()[0] if prev.strip() else ""), LIST_ITEM.match(first)
    # 記号の箇条書きと番号の箇条書きは別の箇条書き
    return a is not None and b is not None and (a.group(1) is None) == (b.group(1) is None)


def join_parts(parts: Sequence[str]) -> str:
    """断片の並びを 1 つの文書にする。"""
    out: list[str] = []
    prev = ""
    for part in parts:
        body = part.strip("\n")
        if not body:
            continue
        if out and not _tight(prev, body):
            out.append("")
        out.append(body)
        prev = body
    return "\n".join(out) + "\n" if out else ""


def part_names(count: int) -> list[str]:
    """分けた断片のファイル名（`00100.md` から間隔 `STEP` で）。"""
    width = max(WIDTH, len(str(count * STEP)))
    return [f"{(i + 1) * STEP:0{width}d}.md" for i in range(count)]


def order_key(name: str) -> tuple[int, str]:
    """断片のファイル名の並べ順（順番の数・名前）。決まりに合わなければ `PartsError`。"""
    m = NAME.match(name)
    if m is None:
        raise PartsError(f"断片のファイル名が `<順番>[-<名前>].md` でない: {name}")
    return int(m.group(1)), name


def ordered(file_names: Iterable[str]) -> list[str]:
    return sorted(file_names, key=order_key)


@dataclass(frozen=True)
class Rule:
    """網羅の決まり。`document` の断片のどれかが、先頭の行に `names` の 1 つずつを持つこと。"""

    what: str
    chapter: str
    names: tuple[str, ...]


def _head_names(line: str, name: str) -> bool:
    return re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", line) is not None


def uncovered_names(rule: Rule, parts: Mapping[str, Sequence[str]]) -> list[str]:
    """断片の無い名前。`parts` は文書のパス → 断片の本文の並び。"""
    heads = [p.splitlines()[0] for p in (parts[rule.chapter] if rule.chapter in parts else ()) if p.strip()]
    return [n for n in rule.names if not any(_head_names(h, n) for h in heads)]
