"""引継ぎの履歴の掃除（#7346）の判断: 履歴を項目に分け、消す・短くすると決めた項目だけを外した文を作る。ファイルも Issue も読まない。

決めた回答に無い項目は、そのまま残す。読んだ後に書き足された項目も同じ扱いになる。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

# 消す理由のうち、項目に書いた `#番号` がすべて閉じているときだけ通すもの
CLOSED_ONLY = "closed-only"

_HEADING = re.compile(r"(#{1,6})\s")
_ITEM = re.compile(r"(?:[-*+]|\d+[.)])\s")
# 見出しの深さの上限
_DEEPEST = 6
_FENCE = re.compile(r"\s*(```|~~~)")
# このリポジトリの Issue の番号（`owner/repo#12` は含めない）と、ほかのリポジトリの分も含めた番号
_OWN = re.compile(r"(?<![\w/.-])#(\d+)\b")
_ANY = re.compile(r"#[A-Za-z]?\d+\b")


class Block(NamedTuple):
    """履歴の 1 項目（箇条書きの 1 つ・段落・表・見出しの行）。`level` は見出しの深さ（見出しでなければ 0）、
    `key` は同じ文の項目を何番目かで見分けるキー、`heads` は項目を囲む見出しの文。"""

    text: str
    level: int
    key: tuple[str, int]
    heads: tuple[str, ...]


def _starts_block(line: str, last: str, level: int) -> bool:
    """行 `line` から新しい項目が始まるか。`last` は前の行、`level` は今の項目が見出しのときの深さ。"""
    if not line.strip():
        return False
    if level or _HEADING.match(line) or _ITEM.match(line):
        return True
    return not last.strip() and not line[0].isspace()


def _pieces(text: str) -> list[str]:
    """文を項目ごとに切る。つなぐと元の文に戻る。囲みのコードの中では切らない。"""
    out: list[str] = []
    fence, last, level = None, "", 0
    for line in text.splitlines(keepends=True):
        if fence is None and (not out or _starts_block(line, last, level)):
            out.append(line)
            level = len(head[1]) if (head := _HEADING.match(line)) else 0
        else:
            out[-1] += line
        mark = _FENCE.match(line)
        if mark and fence in (None, mark[1]):
            fence = mark[1] if fence is None else None
        last = line
    return out


def split_blocks(texts: Iterable[str]) -> list[Block]:
    """何本かの履歴を、順につないだ項目の並びにする。"""
    seen: Counter[str] = Counter()
    out = []
    for text in texts:
        heads: list[tuple[int, str]] = []
        for piece in _pieces(text.rstrip() + "\n\n"):
            body = piece.strip()
            if not body:
                continue
            found = _HEADING.match(piece)
            level = len(found[1]) if found else 0
            if level:
                heads = [h for h in heads if h[0] < level]
            out.append(Block(piece, level, (body, seen[body]), tuple(h[1] for h in heads)))
            seen[body] += 1
            if level:
                heads.append((level, body))
    return out


def mentioned_issues(blocks: Iterable[Block]) -> list[int]:
    """項目に書いた、このリポジトリの Issue と PR の番号。"""
    return sorted({int(n) for block in blocks for n in _OWN.findall(block.text)})


def _only_closed(block: Block, closed: Mapping[int, Optional[bool]]) -> bool:
    """項目（番号が無ければ、囲む見出し）に書いた番号が、すべて閉じていると確かめられたか。番号が無ければ偽。"""
    named = next((text for text in (block.text, *reversed(block.heads)) if _ANY.search(text)), None)
    if named is None:
        return False
    own = _OWN.findall(named)
    return len(own) == len(_ANY.findall(named)) and all(closed.get(int(n)) for n in own)


def edits_of(
    blocks: Sequence[Block], answer: Mapping[str, Any], closed: Mapping[int, Optional[bool]]
) -> dict[tuple[str, int], Optional[str]]:
    """AI の回答を、項目のキー → 置き換える文（消すなら None）にする。

    無い番号と見出しへの指定・長くなる書き換え・開いているか確かめられない番号のある項目を「閉じた」と言って消す指定は使わない。"""
    content = {i: block for i, block in enumerate(blocks) if not block.level}
    out: dict[tuple[str, int], Optional[str]] = {}
    for one in answer["shorten"]:
        block, text = content.get(one["id"]), one["text"].strip()
        if block is not None and text and len(text.encode()) < len(block.key[0].encode()):
            out[block.key] = text
    for one in answer["drop"]:
        block = content.get(one["id"])
        if block is not None and (one["reason"] != CLOSED_ONLY or _only_closed(block, closed)):
            out[block.key] = None
    return out


def cleaned(blocks: Sequence[Block], edits: Mapping[tuple[str, int], Optional[str]]) -> str:
    """決めた項目だけを外すか置き換えた文。項目が 1 つも残らない見出しも外す。"""
    kept: list[tuple[bool, str]] = []
    above = 0  # これより浅い見出しは、下に残した項目がある
    for block in reversed(blocks):
        if block.level:
            if block.level < above:
                kept.append((True, block.text))
                above = block.level
            continue
        text = edits[block.key] if block.key in edits else block.text
        if text is None:
            continue
        kept.append((False, text.rstrip() + block.text[len(block.text.rstrip()) :]))
        above = _DEEPEST + 1
    out = ""
    for heading, text in reversed(kept):
        out += ("\n" if heading and out and not out.endswith("\n\n") else "") + text
    return out
