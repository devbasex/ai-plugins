"""負債の全体の測り（`debt_audit`。#6153）が数える所: 今の値が上限を超えた関数・重複・使われないコードと、直す効果。

上限と 1 回に直す量は `.ndf/release.json` の `debt`（既定はスキーマの `default`）が持つ。

| 所 | 同じ所と数えるもの（`key`） | 今の値と上限 |
| --- | --- | --- |
| 関数 | ファイルと関数の名前 | 複雑度（`max_complexity`）か行数（`max_function_lines`） |
| 重複 | 空白を除いた断片の中身 | 2 か所目からの行数の和（`max_duplicate_lines`） |
| 使われないコード | ファイル | 候補の件数（`max_unused`） |

効果は、今の値が上限の何倍か（値が 2 つあれば大きいほう）で数える。種類の違う所を 1 つの順に並べるためである。
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import replace
from typing import Any, NamedTuple

from ndf.domains.run.codemetrics import Clone, Function, Named, Snapshot
from ndf.domains.run.refactoring import MAX_COMPLEXITY

# 重複 1 件で並べる場所の数の上限
SHOWN_PLACES = 5


class Place(NamedTuple):
    """上限を超えた所 1 つ。"""

    key: str
    effect: float
    lines: int  # 直すときに読んで変える行数。使われないコードは消すだけなので 0
    text: str  # 本文と記録に載せる、場所と今の値
    former: frozenset[str] = frozenset()  # 前の形の `key`（重複を、現れるファイルの組で見分けていた。#7946）


def _function_key(found: Function) -> str:
    return f"function:{found.path}#{found.name}"


def _duplicate_key(found: Clone) -> str:
    """断片の中身で見分ける。中身を読めなければ、現れるファイルの組で見分ける。"""
    return f"duplicate:{hashlib.sha256(found.fragment.encode()).hexdigest()[:16]}" if found.fragment else _former_key(found)


def _former_key(found: Clone) -> str:
    return f"duplicate:{'|'.join(sorted({p for p, _, _ in found.places}))}"


def _unused_key(found: Named) -> str:
    return f"unused:{found.paths[0]}"


def clone_text(found: Clone) -> str:
    """重複 1 件の行数と場所。"""
    shown = "・".join(f"`{p}:{start}-{end}`" for p, start, end in found.places[:SHOWN_PLACES])
    more = len(found.places) - SHOWN_PLACES
    return f"{found.lines} 行: {shown}{f' ほか {more} か所' if more > 0 else ''}"


def copy_text(found: Named) -> str:
    """copy-dup 1 件の説明と場所。"""
    shown = "・".join(f"`{p}`" for p in found.paths[:SHOWN_PLACES])
    return f"{found.text}: {shown}{' ほか' if len(found.paths) > SHOWN_PLACES else ''}"


def exceeding(found: Snapshot, debt: Mapping[str, Any]) -> list[Place]:
    """`found` のうち今の値が上限を超えた所。効果の大きい順。"""
    places = [*_heavy_functions(found.functions, debt), *_duplicate_places(found, debt), *_unused_files(found.unused, debt)]
    return sorted(places, key=lambda p: (-p.effect, p.key))


def _heavy_functions(functions: Iterable[Function], debt: Mapping[str, Any]) -> list[Place]:
    grouped: dict[str, list[Function]] = defaultdict(list)
    for f in functions:
        if f.complexity > debt[MAX_COMPLEXITY] or f.lines > debt["max_function_lines"]:
            grouped[_function_key(f)].append(f)
    return [
        Place(
            key,
            max(max(f.complexity / debt[MAX_COMPLEXITY], f.lines / debt["max_function_lines"]) for f in same),
            sum(f.lines for f in same),
            "／".join(
                f"`{f.path}:{f.line}` の `{f.name}`: 複雑度 {f.complexity}（上限 {debt['max_complexity']}）・"
                f"{f.lines} 行（上限 {debt['max_function_lines']} 行）"
                for f in same
            ),
        )
        for key, same in grouped.items()
    ]


def _repeated_lines(found: Clone) -> int:
    """1 か所にまとめると減る行数。"""
    return found.lines * (len(found.places) - 1)


def _share_lines(one: Clone, other: Clone) -> bool:
    return any(p == q and start <= last and first <= end for p, start, end in one.places for q, first, last in other.places)


def _duplicate_places(found: Snapshot, debt: Mapping[str, Any]) -> list[Place]:
    """重複の所。同じ行を塊（自前）と jscpd の両方が見つけたら、減る行数の多いほうだけを数える。"""
    limit, taken = debt["max_duplicate_lines"], list[Clone]()
    for clone in sorted((*found.block_places, *found.clones), key=_repeated_lines, reverse=True):
        if _repeated_lines(clone) > limit and not any(_share_lines(clone, t) for t in taken):
            taken.append(clone)
    grouped: dict[str, list[Clone]] = defaultdict(list)
    for clone in taken:
        grouped[_duplicate_key(clone)].append(clone)
    return [
        Place(
            key,
            sum(map(_repeated_lines, same)) / limit,
            sum(c.lines * len(c.places) for c in same),
            f"重複で {sum(map(_repeated_lines, same))} 行多い（上限 {limit} 行）: {'／'.join(map(clone_text, same))}",
            frozenset(map(_former_key, same)),
        )
        for key, same in grouped.items()
    ]


def _unused_files(unused: Iterable[Named], debt: Mapping[str, Any]) -> list[Place]:
    grouped: dict[str, list[Named]] = defaultdict(list)
    for u in unused:
        grouped[_unused_key(u)].append(u)
    limit = debt["max_unused"]
    return [
        Place(key, len(same) / limit, 0, f"使われないコードの候補が {len(same)} 件（上限 {limit} 件）: {'・'.join(u.text for u in same)}")
        for key, same in grouped.items()
        if len(same) > limit
    ]


def pick(places: Iterable[Place], debt: Mapping[str, Any]) -> list[Place]:
    """効果の大きい順の `places` の先頭から、1 本の PR で直す量（`max_places` か所・合わせて `max_place_lines` 行）まで。1 か所だけで行数を超えるなら、その 1 か所。"""
    chosen, lines = list[Place](), 0
    for place in places:
        lines += place.lines
        if len(chosen) == debt["max_places"] or (chosen and lines > debt["max_place_lines"]):
            break
        chosen.append(place)
    return chosen


def without_places(found: Snapshot, keys: Collection[str]) -> Snapshot:
    """`found` から所 `keys` の関数・重複・使われないコードを除いたもの（直すものとして名指ししない）。重複は前の形の `key` でも除く。"""

    def left(clones: Iterable[Clone]) -> tuple[Clone, ...]:
        return tuple(c for c in clones if _duplicate_key(c) not in keys and _former_key(c) not in keys)

    return replace(
        found,
        functions=tuple(f for f in found.functions if _function_key(f) not in keys),
        block_places=left(found.block_places),
        clones=left(found.clones),
        unused=tuple(u for u in found.unused if _unused_key(u) not in keys),
    )
