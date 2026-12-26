"""`ndf supervisor` の待機中の並び順: 人が渡した並び順の当てはめと、通常の Issue と確かめの Issue のかたよりの測り方（#6624）。

計画の値だけから決まる関数で、Issue・AI・時計に触れない。

- 人が渡した並び順（`ndf supervisor --order`）は、判断の AI を通さずにキューへ当てはめる。渡した Issue が今のキューで占める位置に、
  渡した順で入れ直す。渡した後に始まった・外れた Issue は無視し、渡した後に足された Issue は今の位置に残すので、消えも二重にも入りもしない
- 人が並べた Issue どうしの前後は、判断の AI が返したキューにも同じく当てはめ直す。AI は間に新しい Issue を入れてよい
  （キューの先頭に並んだものの前と間に入った Issue は、`theme_order` が後ろへ下げる。#7323）
- 通常の Issue と確かめの Issue の目安は 3 : 2。キューの先頭の 5 件を、目安どおりに並べたときの確かめの数と比べ、2 件以上ずれたら
  かたよりとする。かたよったら、人が並べていない Issue だけを目安の順に並べ直す。どちらかが足りなければ、ある方で埋める
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from itertools import dropwhile, takewhile
from typing import Any

from ndf.domains.queue.shape import ORDER, ORDER_HEAD, debt_issues, fix_of, urgent_issues

# 目安の並び（先頭の 5 件の中で通常の Issue が 3、確かめの Issue が 2）と、かたよりとみなす先頭の 5 件の中のずれの数
PATTERN = (False, True, False, False, True)
SKEW = 2


def apply_order(queue: Sequence[int], given: Iterable[int]) -> list[int]:
    """キュー `queue` のうち `given` にある Issue を、それらが占める位置へ `given` の順で入れ直したキュー。ほかの Issue は位置を変えない。"""
    wanted = [n for n in dict.fromkeys(given) if n in queue]
    placed, order = set(wanted), iter(wanted)
    return [next(order) if n in placed else n for n in queue]


def order_head(entry: Mapping[str, Any], queue: Sequence[int]) -> list[int]:
    """`queue` の先頭に続けて並ぶ、人が並べた Issue。先に来ると決まっている、デフォルトブランチを直す・急ぎの・リファクタリングの Issue は飛ばして数える。"""
    ordered = set(entry[ORDER])
    first = {fix_of(entry), *urgent_issues(entry), *debt_issues(entry)} - ordered
    return list(takewhile(ordered.__contains__, dropwhile(first.__contains__, queue)))


def set_order(entry: dict[str, Any], given: Sequence[int]) -> list[int]:
    """人が渡した並び順 `given` をキューへ当てはめ、人が決めた順として残す。当てはめた後のキューを返す。"""
    entry["queue"] = apply_order(entry["queue"], given)
    entry[ORDER] = [n for n in dict.fromkeys(given) if n in entry["queue"]]
    entry[ORDER_HEAD] = order_head(entry, entry["queue"])
    return entry["queue"]


def interleave(normal: Sequence[int], verify: Sequence[int]) -> list[int]:
    """通常の Issue と確かめの Issue を、それぞれの順を保って目安（3 : 2）の並びに混ぜる。片方が尽きたら、もう片方で埋める。"""
    rest = [list(normal), list(verify)]
    out: list[int] = []
    step = 0
    while rest[0] or rest[1]:
        side = int(PATTERN[step % len(PATTERN)])
        side = side if rest[side] else 1 - side
        out.append(rest[side].pop(0))
        step += 1
    return out


def mix(queue: Sequence[int], verify: Collection[int]) -> dict[str, Any]:
    """キューの通常の Issue と確かめの Issue の数と、先頭の 5 件のかたより（判断の材料にも渡す）。"""
    normal = [n for n in queue if n not in verify]
    checks = [n for n in queue if n in verify]
    size = min(len(PATTERN), len(queue))
    head = sum(1 for n in queue[:size] if n in verify)
    want = sum(1 for n in interleave(normal, checks)[:size] if n in verify)
    counts = {"normal": len(normal), "verify": len(checks), "head": size, "head_verify": head, "want_verify": want}
    return {**counts, "skewed": abs(head - want) >= SKEW}


def balance(queue: Sequence[int], verify: Collection[int], pinned: Collection[int]) -> list[int]:
    """かたよったキューの、人が並べていない（`pinned` に無い）Issue を目安の並びに並べ直す。かたよっていなければ変えない。"""
    if not mix(queue, verify)["skewed"]:
        return list(queue)
    spots = [i for i, n in enumerate(queue) if n not in pinned]
    loose = [queue[i] for i in spots]
    out = list(queue)
    for i, n in zip(spots, interleave([n for n in loose if n not in verify], [n for n in loose if n in verify])):
        out[i] = n
    return out
