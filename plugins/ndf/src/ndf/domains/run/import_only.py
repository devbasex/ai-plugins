"""import の文と空行・コメントだけの行の並びの見分け（#7312）。並びが一致しても共通化できないので、`codemetrics` は重複に数えない。

言語ごとの import の始まりの形とコメントの形は、表 `languages` の列 `imports` と `comment` が持つ。列の無い言語（shell など）には import の文が無いものとして扱う。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from enum import Enum
from typing import NamedTuple, Optional

from ndf.testing.related import code_language


class Line(Enum):
    IMPORT = "import"
    BLANK = "blank"  # 空行かコメント
    CODE = "code"


class _Syntax(NamedTuple):
    start: re.Pattern[str]  # import の文の始まりの行（字下げも見る）
    comment: re.Pattern[str]  # 行の終わりまでのコメントの始まり
    block_comments: bool  # `/* */` のコメントがあるか


def _syntax_of(path: str) -> Optional[_Syntax]:
    """`path` の言語の構文。import の形を持たない言語とコードでないファイルは None。"""
    language = code_language(path)
    if language is None or "imports" not in language:
        return None
    comment = re.compile(language["comment"])
    return _Syntax(re.compile(language["imports"]), comment, comment.match("//") is not None)


def line_kinds(path: str, lines: Sequence[str]) -> list[Line]:
    """`path` の行ごとの種類。複数行に分けた import は、閉じる行までのすべてを `IMPORT` にする。"""
    syntax = _syntax_of(path)
    if syntax is None:
        return [Line.CODE] * len(lines)
    kinds: list[Line] = []
    while len(kinds) < len(lines):
        kind, size = _statement(lines, len(kinds), syntax)
        kinds += [kind] * size
    return kinds


def _statement(lines: Sequence[str], at: int, syntax: _Syntax) -> tuple[Line, int]:
    """`at` の行から始まる並びの種類と行数。"""
    text = lines[at].strip()
    if not text or syntax.comment.match(text):
        return Line.BLANK, 1
    if syntax.block_comments and text.startswith("/*"):
        size = next((n for n, line in enumerate(lines[at:], 1) if "*/" in line), None)
        if size is not None and lines[at + size - 1].rstrip().endswith("*/"):
            return Line.BLANK, size
    elif syntax.start.match(lines[at]) and (size := _import_size(lines, at, syntax)) is not None:
        return Line.IMPORT, size
    return Line.CODE, 1


def _import_size(lines: Sequence[str], at: int, syntax: _Syntax) -> Optional[int]:
    """`at` の行から始まる import の行数。括弧が閉じないか、`;` の後に別の文が続けば None。"""
    depth = 0
    for size, line in enumerate(lines[at:], 1):
        text = syntax.comment.split(line, maxsplit=1)[0].rstrip()
        if re.search(r";\s*\S", text):
            return None
        depth += sum(text.count(c) for c in "([{") - sum(text.count(c) for c in ")]}")
        if depth <= 0 and not text.endswith("\\"):
            return size
    return None


def matched_lines(texts: Sequence[Sequence[str]]) -> slice:
    """重複の箇所ごとの行 `texts` のうち、一致した並びの範囲。

    jscpd は、途中まで一致した行も両端に含める（`def f` と `def g` など）。中身の違う両端の行は、一致した並びに数えない。
    """
    first = 1 if len({lines[0] for lines in texts if lines}) > 1 else 0
    last = -1 if len({lines[-1] for lines in texts if lines}) > 1 else None
    return slice(first, last)


def import_only(places: Iterable[tuple[str, int, int]], files: Mapping[str, Sequence[str]], kinds: Mapping[str, Sequence[Line]]) -> bool:
    """`places`（パス, 始まりの行, 終わりの行）のどれもが、import の文と空行・コメントだけか。import の文が無ければ偽。"""
    texts = [(kinds[p][start - 1 : end], [line.strip() for line in files[p][start - 1 : end]]) for p, start, end in places if p in kinds]
    span = matched_lines([lines for _, lines in texts])
    matched = [set(found[span]) for found, _ in texts]
    return bool(matched) and all(Line.IMPORT in m and Line.CODE not in m for m in matched)
