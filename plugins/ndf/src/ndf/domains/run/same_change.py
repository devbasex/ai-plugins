"""マージ先が進んでも、自分の変更の中身が前と同じかを見分ける（#8129）。

前の分岐元・前の自分のコード・今の分岐元を語ごとに 3-way マージし、今のコードと一致すれば、自分の変更はそのまま載っている。
同じ所へ両方が足しただけの衝突は、どちらを先に並べても同じとみなす。同じ語を両方が書き換えた衝突は見分けられないので、同じとみなさない。
"""

from __future__ import annotations

import re
import tempfile
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from typing import NamedTuple, Optional

from ndf.adapters.git import Git
from ndf.adapters.git_parse import SURROGATE

_WORD = re.compile(r"\w+|\s|[^\w\s]")
# `git merge-file` の終了コードは衝突の数（127 まで）で、失敗は 255
_MERGED = range(128)
_OURS, _BASE, _THEIRS, _END = "<<<<<<<", "|||||||", "=======", ">>>>>>>"


class Point(NamedTuple):
    """変更の前後。`base` は分岐元のコミット、`mine` は自分の変更が入った tree。"""

    base: str
    mine: str


def same_change(git: Git, old: Point, new: Point, paths: Sequence[str]) -> bool:
    """`paths` のどのファイルでも、`old` の変更の中身が `new` にそのまま載っているか。見分けられなければ偽。"""
    blobs = git.blobs(*(f"{tree}:{path}" for path in paths for tree in (*old, *new)))
    return all(_carried_over(git, *blobs[i : i + 4]) for i in range(0, len(blobs), 4))


def _carried_over(git: Git, base: Optional[bytes], mine: Optional[bytes], new_base: Optional[bytes], new_mine: Optional[bytes]) -> bool:
    if base is None or mine is None or new_base is None or new_mine is None:  # 足したか消したファイル。すべて無ければ、読めないもの
        return (None, None) != (base, mine) == (new_base, new_mine)
    if (base, mine) == (new_base, new_mine):
        return True
    return _built_from(_word_rows(new_mine), _merged_parts(git, _word_rows(mine), _word_rows(base), _word_rows(new_base)))


def _word_rows(text: bytes) -> list[str]:
    """語・空白・記号の 1 つずつ。改行と、マージのマーカーに見える記号も 1 行に収まるよう `repr` で表す。読めないバイトもそのまま比べる。"""
    return [repr(word) for word in _WORD.findall(text.decode("utf-8", SURROGATE))]


def _merged_parts(git: Git, ours: Iterable[str], base: Iterable[str], theirs: Iterable[str]) -> Iterator[list[list[str]]]:
    """3-way マージの結果を前から順に、そこに入ってよい語の並びの候補で返す。見分けられない衝突は候補が無い。"""
    with tempfile.TemporaryDirectory() as made:
        files = [Path(made, name) for name in ("ours", "base", "theirs")]
        for file, words in zip(files, (ours, base, theirs)):
            file.write_text("".join(f"{w}\n" for w in words), encoding="utf-8")
        merged = git.run_bytes("merge-file", "-p", "--diff3", *map(str, files), codes=_MERGED).decode("utf-8")
    sides: dict[str, list[str]] = {_END: []}
    side = _END
    for line in merged.split("\n")[:-1]:
        mark = line[:7]
        if mark not in (_OURS, _BASE, _THEIRS, _END):
            sides[side].append(line)
            continue
        if mark == _OURS:
            yield [sides[_END]]
        elif mark == _END:
            mine, other = sides[_OURS], sides[_THEIRS]
            yield [] if sides[_BASE] else [mine + other, other + mine]
        side = mark
        sides[side] = []
    yield [sides[_END]]


def _built_from(result: list[str], parts: Iterable[list[list[str]]]) -> bool:
    """`result` が、`parts` の候補を 1 つずつ順に並べたものか。"""
    ends = {0}
    for choices in parts:
        ends = {end + len(words) for end in ends for words in choices if result[end : end + len(words)] == words}
    return len(result) in ends
