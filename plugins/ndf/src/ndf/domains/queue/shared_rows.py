"""ほかの計画が受け持つ Issue の `decide:` の行に人の回答が写ったら、この計画の会話へ知らせる（#7853）。

人へ聞くのは受け持つ計画だけ（`owned`。#7902）なので、ここは行を覚え、条件待ちから消えたときに本文の回答を読むだけである。
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from typing import Any, Optional, Protocol

from ndf.domains.queue import ask_overlap, decisions, replies, start_waits
from ndf.domains.queue.decisions import CONDITION, Key
from ndf.domains.queue.shape import WAITS, issue_name

# 計画の項目: ほかの計画が受け持つ Issue の、決まっていない行（`issue`・`condition`）
KEY = "asked_elsewhere"
Keeping = Callable[[str], AbstractContextManager[None]]


class Reader(Protocol):
    """本文に写った回答を読む外の口（`AnswerOps`）。"""

    def written_answer(self, main: str, number: int, condition: str) -> Optional[dict[str, Any]]: ...


class AnswerOps:
    """外の口（`world.World`）のうち、本文に写った回答を読む口。`World` が継ぐ。"""

    def written_answer(self: Any, main: str, number: int, condition: str) -> Optional[dict[str, Any]]:
        """Issue `number` の本文に写った、行 `condition` への人の回答（`ask_overlap.answer_in`）。"""
        return ask_overlap.answer_in(self._issues(main).body(number), condition)


def _known_asks(entry: Mapping[str, Any]) -> set[Key]:
    return {(row["issue"], row[CONDITION]) for row in (entry[KEY] if KEY in entry else ())}


def _undecided_rows(waits: Iterable[Mapping[str, Any]]) -> set[Key]:
    return {(w["issue"], c["text"]) for w in waits for c in start_waits.decisions_of(w)}


def _keep_asks(main: str, entry: dict[str, Any], keys: Collection[Key]) -> None:
    """行 `keys` を覚える。この計画に届いた回答をこれから写す行は、ほかの計画の回答ではないので除く。"""
    answered_here = {decisions.row_of(q) for q in decisions.unapplied_decisions(main)} if keys else set()
    entry[KEY] = [{"issue": number, CONDITION: text} for number, text in sorted(set(keys) - answered_here)]


def remember_rows(main: str, entry: dict[str, Any], others: Collection[int]) -> None:
    """条件待ちから外す直前に、ほかの計画が受け持つ Issue `others` の決まっていない行を覚える。"""
    _keep_asks(main, entry, _known_asks(entry) | _undecided_rows(w for w in entry[WAITS] if w["issue"] in others))


def follow_rows(world: Reader, main: str, entry: dict[str, Any], rows: Sequence[Mapping[str, Any]], keeping: Keeping) -> None:
    """条件待ちの Issue の一覧のうち、ほかの計画が受け持つ分 `rows` から、決まっていない行を覚え直す。覚えた行が決まって消えていれば、
    写った回答を知らせに載せる。Issue を読めなければ、その行を残して次の周で読み直す。この計画が引き継いだ行は忘れる。"""
    still = _undecided_rows(start_waits.refreshed_waits(rows, []))
    unread = _known_asks(entry) - still - _undecided_rows(entry[WAITS])
    for key in sorted(unread):
        with keeping(f"{issue_name(entry, key[0])} に写った回答を読めない"):
            keep_written(world, main, entry, key)
            unread.discard(key)
    if still or unread or KEY in entry:
        _keep_asks(main, entry, still | unread)


def keep_written(world: Reader, main: str, entry: dict[str, Any], key: Key) -> None:
    """行 `key` への回答が Issue に写っていれば、待っていた会話への知らせに載せる。"""
    if (answer := world.written_answer(main, *key)) is not None:
        replies.keep_elsewhere(entry, *key, answer)
