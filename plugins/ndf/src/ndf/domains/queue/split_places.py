"""`ndf supervisor` の、`ndf run` が分けた先の Issue の待機中の位置（#7623）。計画の値だけから決まり、Issue・AI に触れない。

分けた先は新しい Issue なので、判断の AI とテーマの並びだけに任せると待機の末尾の近くに入り、人が元の Issue に決めた優先が失われる。
そこで、`ndf run` を始めた Issue ごとに、始めたときキューで前にいた Issue（`ahead`）を計画に残し、並べ直すたびに、分けた先を `ahead` の
Issue のすぐ後ろへ入れる。分けた先を抜いてからほかの Issue を並べるので、ほかの Issue どうしの並びは変わらない。

- 分けた先が複数あれば、分けた順（番号の順）に並べる。着手の条件を待つ分けた先は、条件が揃ってキューへ入ったときに同じ位置へ入れる
- デフォルトブランチを直す・急ぎの・リリースか動作を止めている Issue は、分けた先より先に流す。リファクタリングの Issue も、人が元の Issue の
  順を決めていなければ先に流す（`debt_first`）
- 並び順（`order`）の Issue が待っている間は、流し直しで待機に戻った Issue も、始めたときの位置へ入れる（#7696）
- 人が並び順か要望で挙げた分けた先（`moved`）は、この決まりで動かさない。人が分けた先より前へ動かした Issue は `ahead` に足す
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from itertools import takewhile
from typing import Any

from ndf.domains.queue.shape import ORDER, PERSON_PLACED, SPLIT_PLACES, replace_row


def _extended(numbers: list[int], more: Iterable[int]) -> list[int]:
    """`numbers` の後ろに、まだ無い `more` を足した並び。"""
    return list(dict.fromkeys([*numbers, *more]))


def keep_place(entry: dict[str, Any], number: int) -> None:
    """キューの Issue `number` を始める前に、その位置を残す。始め直した Issue は、新しい位置に変える。"""
    rows = entry.setdefault(SPLIT_PLACES, [])  # 前の形の計画の途中の周には項目が無い
    for row in rows:
        if number in row["parts"]:  # 先に始まった分けた先がさらに分かれても、残りの分けた先より前に並べる
            row["ahead"] = _extended(row["ahead"], [number])
    place = {
        "issue": number,
        "ahead": list(takewhile(lambda n: n != number, entry["queue"])),
        "ordered": any(r["issue"] == number and r["first"] for r in entry.setdefault(PERSON_PLACED, [])),
        "parts": [],
        "moved": [n for row in rows if row["issue"] == number for n in row["moved"] if n != number],
    }
    replace_row(entry, SPLIT_PLACES, place)


def put_parts(entry: dict[str, Any], issues: Iterable[Mapping[str, Any]]) -> None:
    """Issue の行（`themes.theme_row`）から、始めた Issue ごとの開いている分けた先を計画へ写す。閉じて、分けた先も残っていない Issue は忘れる。"""
    opened = {row["number"]: row["split_from"] for row in issues if row["open"]}
    rows = entry.setdefault(SPLIT_PLACES, [])  # 前の形の計画の途中の周には項目が無い
    for row in rows:
        row["parts"] = sorted(n for n, origins in opened.items() if row["issue"] in origins)
    for row in rows:  # 前にいた Issue が分かれたら、その分けた先も前にいたとみなす
        row["ahead"] = _extended(row["ahead"], (n for other in rows if other["issue"] in row["ahead"] for n in other["parts"]))
    entry[SPLIT_PLACES] = [r for r in rows if r["parts"] or r["issue"] in opened or r["issue"] in entry["running"]]


def _placed_issues(row: Mapping[str, Any]) -> list[int]:
    """始めたときの位置へ入れる Issue: 流し直しで戻った元の Issue と、その分けた先。"""
    return [row["issue"], *row["parts"]]


def follow_order(entry: dict[str, Any], given: Collection[int]) -> None:
    """人が並び順 `given` をキューへ当てはめた後に、挙げた分けた先を動かさないものとし、挙げていない分けた先より前に来た Issue を残す。"""
    for row in entry.setdefault(SPLIT_PLACES, []):  # 前の形の計画の途中の周には項目が無い
        row["moved"] = _extended(
            row["moved"], (n for n in _placed_issues(row) if n in given and (n in row["parts"] or n in entry["queue"]))
        )
        left = {n for n in _placed_issues(row) if n not in row["moved"]}
        if left.intersection(entry["queue"]):
            row["ahead"] = _extended(row["ahead"], (n for n in takewhile(lambda n: n not in left, entry["queue"]) if n in given))


def follow_wishes(entry: dict[str, Any], named: Collection[int], ordered: Collection[int]) -> None:
    """人の要望が挙げた Issue `named` の位置は、後から頼んだ方に従う。流し直しで戻った Issue は、順を頼まれた（`ordered`）ときだけ始めたときの位置を離れる。"""
    for row in entry.setdefault(SPLIT_PLACES, []):  # 前の形の計画の途中の周には項目が無い
        row["moved"] = _extended(row["moved"], (n for n in row["parts"] if n in named))
        if row["issue"] in ordered and row["issue"] not in entry["running"]:
            row["moved"] = _extended(row["moved"], [row["issue"]])
        row["ahead"] = _extended(row["ahead"], (n for n in named if n not in _placed_issues(row)))


def take_parts(entry: dict[str, Any], stay: Collection[int]) -> set[int]:
    """元の Issue の位置へ入れる分けた先と、流し直しで戻った Issue をキューから抜いて返す。人が動かしたものと、ほかの決まりで並べる `stay` は抜かない。"""
    rows = entry.setdefault(SPLIT_PLACES, [])  # 前の形の計画の途中の周には項目が無い
    moved = {n for row in rows for n in row["moved"]}
    waiting = any(n in entry["queue"] for n in entry[ORDER])
    back = {
        row["issue"] for row in rows if waiting and row["issue"] not in row["moved"]
    }  # 始め直すと位置も新しくなるので、自分の行だけを見る
    taken = {n for n in entry["queue"] if n in back or (n not in moved and any(n in row["parts"] for row in rows))} - set(stay)
    entry["queue"] = [n for n in entry["queue"] if n not in taken]
    return taken


def place_parts(
    entry: Mapping[str, Any], queue: Sequence[int], taken: Collection[int], first: Collection[int], debts: Collection[int]
) -> list[int]:
    """抜いた分けた先 `taken` を、元の Issue の位置へ入れたキュー。`first` は分けた先より先に流す Issue、`debts` はリファクタリングの Issue。"""
    out, left = list(queue), set(taken)
    for row in reversed(entry[SPLIT_PLACES]):  # 後に始めた方から入れ、先に始めた Issue の分けた先を前にする
        before = {row["issue"], *row["ahead"], *first, *(() if row["ordered"] else debts)}
        at = len(list(takewhile(before.__contains__, out)))
        out[at:at] = [n for n in _placed_issues(row) if n in left]
        left.difference_update(_placed_issues(row))
    return out
