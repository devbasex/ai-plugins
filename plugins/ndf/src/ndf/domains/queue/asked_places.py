"""`ndf supervisor --ask` のうち、オーガナイザーの判断（人の指示のフラグの無い要望）が頼んだ待機中の順の当てはめ（#7696）。
計画の値だけから決まり、Issue・AI に触れない。

- 決まった形（`plain_wishes`）で読める文は、判断の AI が返した並びによらず頼んだ位置へ動かし、並び順（`order`）に入れて後の並べ直しで動かさない。
  並び順の Issue より前に入らない頼みは、位置を固定せず、これまでどおり要望の時刻で並べる（`instructions.keep_asked`）
- 人が決めた順（人の要望と、人が決めた `--order`。`instructions.person_placed`）を崩す頼みは、理由を残して断る
- 「#1 を流す」だけの文は順を決めていないので、並び順の Issue は今の位置に残す
- 決まった形で読めない文の Issue は、判断の AI が並べ替えていても元の位置へ戻す。急ぎの指定（`wish_runs.urgent_numbers`）は形によらず読む
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any, NamedTuple

from ndf.domains.queue import plain_wishes, wish_runs
from ndf.domains.queue.instructions import PERSON, SAID_BY, person_placed
from ndf.domains.queue.shape import PERSON_PLACED, issue_name, replace_row

# 待機中の順を頼む語。「#1 の後に」は、終わるまで待たせる頼み（`hold`・`blocked_by`）に使うので入れない
_PLACE = re.compile(r"先に|先頭|最初|優先|前に|順で|順に|\d\s*の次|より(?:も)?(?:前|先|後|あと)|後回し|後ろ|最後[にへ]|末尾")
_READABLE = "読める書き方: 「#1 を先頭で流す」「#1 を #2 より先に流す」「#1 を #2 の次に流す」"


class Placed(NamedTuple):
    """当てはめた後のキュー・頼んだ位置へ動かした Issue・並び順に入れる Issue（目印も含む）・挙げられても順を変えない Issue。"""

    queue: list[int]
    moved: set[int]
    pinned: set[int]
    unmoved: set[int]


def unread_places(text: str) -> list[str]:
    """要望の文 `text` のうち、待機中の順を頼む語があるのに、決まった形で読めない文。マージの順の頼みと急ぎの指定は除く。"""
    unread = [s for s in plain_wishes.said_sentences(text) if plain_wishes.read_sentence(s) is None]
    return [s for s in unread if wish_runs.issue_numbers(s) and not wish_runs.urgent_numbers(s) and wish_runs.says(s, _PLACE)]


def unread_note(sentence: str) -> str:
    """順の頼みを読めなかった文の知らせ。受け付けた時と、判断の記録の `errors` に出す。"""
    return f"「{sentence}」は順の頼みとして読めないので、待機中の順は変えない。{_READABLE}"


def _placement(sentence: str) -> plain_wishes.Placement:
    """要望の 1 文が頼んだ置き方。決まった形で読めなければ、急ぎと指定した Issue を先頭に置く頼みとみなす（無ければ何も挙げない）。"""
    read = plain_wishes.read_sentence(sentence)
    urgent = wish_runs.urgent_numbers(sentence)
    return read or plain_wishes.Placement(urgent, plain_wishes.FRONT, None, True, bool(urgent))


def ordered_numbers(wishes: Iterable[Mapping[str, Any]]) -> set[int]:
    """要望 `wishes` が順を頼んだ Issue。「#1 を流す」だけの文の Issue は入らない。"""
    found: set[int] = set()
    for sentence in (s for w in wishes for s in plain_wishes.said_sentences(str(w["text"]))):
        asked = _placement(sentence)
        found.update(asked.numbers if asked.ordered else wish_runs.issue_numbers(sentence) if wish_runs.says(sentence, _PLACE) else ())
    return found


def broken_by(entry: Mapping[str, Any], before: Sequence[int], after: Sequence[int], told: Collection[int] = ()) -> list[int]:
    """キューを `before` から `after` へ変えると崩れる、人が決めた順の Issue: 先に流すと決めたもの（`told` は同じ時に届いた人の頼みの分）を
    ほかの Issue が追い越すか、後に回すと決めたものがほかの Issue を追い越す。"""
    was, now = ({n: i for i, n in enumerate(queue)} for queue in (before, after))
    later = [n for n in after if n in person_placed(entry, False) and n in was]
    first = [n for n in after if n in {*person_placed(entry, True), *told}.difference(later) and n in was]

    def passes(a: int, b: int) -> bool:
        """`b` より後ろだったか、キューに無かった `a` が、`b` の前へ来たか。"""
        return now[a] < now[b] and (a not in was or was[a] > was[b])

    passed = [n for n in first if any(passes(a, n) for a in after)]
    return [*passed, *(n for n in later if any(passes(n, b) for b in after if b in was))]


def _at_old_places(queue: Sequence[int], old: Sequence[int], numbers: Collection[int]) -> list[int]:
    """`queue` のうち、前のキュー `old` にもあった `numbers` を、`old` で前にいた Issue のすぐ後ろへ戻したキュー。"""
    back = [n for n in old if n in numbers and n in queue]
    out = [n for n in queue if n not in back]
    for number in back:
        ahead = set(old[: old.index(number)])
        out.insert(max((i + 1 for i, n in enumerate(out) if n in ahead), default=0), number)
    return out


def _missing(entry: Mapping[str, Any], queue: Sequence[int], asked: plain_wishes.Placement) -> list[int]:
    """頼んだ位置を決められない理由になる、待機中に無い Issue。流すと頼んだ Issue がキューに入らない理由は、要望の結果が別に出す。"""
    wanted = [] if asked.runs else [n for n in asked.numbers if n not in entry["running"]]
    beside = asked.place == plain_wishes.AFTER and asked.anchor in entry["running"]
    anchors = [] if asked.anchor is None or beside else [asked.anchor]
    return [n for n in (*wanted, *anchors) if n not in queue]


def place_asked(
    entry: dict[str, Any], queue: Sequence[int], wishes: Sequence[Mapping[str, Any]], pinned: Collection[int], errors: list[str]
) -> Placed:
    """オーガナイザーの要望が頼んだ順を、判断のキュー `queue` へ当てはめる。`pinned` は並び順の Issue。置けない理由と読めない文は `errors` へ足す。"""
    people = [w for w in wishes if w.get(SAID_BY) == PERSON]
    sentences = [s for w in wishes if w not in people for s in plain_wishes.said_sentences(str(w["text"]))]
    if not sentences:
        return Placed(list(queue), set(), set(), set())
    told = ordered_numbers(people)
    unread = [s for s in sentences if unread_places(s)]
    errors += [unread_note(s) for s in unread]
    asks = [(s, _placement(s)) for s in sentences]
    ordered = {n for _s, asked in asks if asked.ordered for n in asked.numbers}
    unmoved = {n for s in unread for n in wish_runs.issue_numbers(s)}
    asked_for = {*unmoved, *(n for _s, asked in asks for n in asked.numbers)} - told
    late = [n for n in queue if n in ordered - told and n not in entry["queue"]]  # 新しく入る Issue は、位置を決める前は末尾にいるとみなす
    out = _at_old_places([*(n for n in queue if n not in late), *late], entry["queue"], asked_for)
    moved: set[int] = set()
    fixed: set[int] = set()
    for sentence, asked in asks:
        numbers = [n for n in asked.numbers if n in out]
        if absent := _missing(entry, out, asked):
            names = " ".join(issue_name(entry, n) for n in absent)
            errors.append(wish_runs.unplaced(sentence, f"{names} は待機中に無い"))
            unmoved.update(numbers)
            continue
        after = plain_wishes.moved_queue(out, numbers, asked.place, asked.anchor, entry["running"]) if numbers else None
        if after is None:
            continue
        broken = broken_by(entry, out, after, told)
        if not asked.ordered and (broken or not set(pinned).isdisjoint(numbers)):
            unmoved.update(numbers)
        elif broken:
            names = " ".join(issue_name(entry, n) for n in broken)
            errors.append(wish_runs.unplaced(sentence, f"人が決めた {names} の順を崩す。人が頼んだ順なら、人の指示として送り直す"))
            unmoved.update(numbers)
        else:
            out = after
            moved.update(numbers if asked.ordered else ())
            unmoved.difference_update(numbers)
            fixed |= _fixed_with(entry, out, asked, numbers, pinned)
    return Placed(out, moved, fixed, unmoved)


def _fixed_with(
    entry: dict[str, Any], queue: Sequence[int], asked: plain_wishes.Placement, numbers: Sequence[int], pinned: Collection[int]
) -> set[int]:
    """動かした Issue のうち、並び順に入れて位置を固定するもの（目印も含む）。
    前か後ろが先頭の組（`debt_first`）に入る並び順の Issue なら、動かした Issue も同じ組に入れる。"""
    behind = queue[queue.index(numbers[-1]) + 1 :]
    if not asked.ordered or (asked.place == plain_wishes.FRONT and set(pinned).isdisjoint(behind)):
        return set()
    firsts = {row["issue"] for row in entry.setdefault(PERSON_PLACED, []) if row["first"]}  # 前の形の計画の途中の周には項目が無い
    if asked.anchor in firsts or not firsts.isdisjoint(behind):
        for number in (n for n in numbers if n not in firsts):  # 人が決めた行は書き換えない
            replace_row(entry, PERSON_PLACED, {"issue": number, "first": True})
    return {*numbers, *([asked.anchor] if asked.anchor in queue else [])}
