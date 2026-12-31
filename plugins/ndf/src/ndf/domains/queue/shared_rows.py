"""ほかの計画が人へ聞いている `decide:` の行を、この計画から外し、その回答が Issue に写ったら会話へ知らせる（#7853）。

聞いている計画の記録の読み書きは `shared_asks` が持ち、ここは計画の項目と質問を直すだけである。
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from typing import Any

from ndf.domains.ask import files
from ndf.domains.queue import decisions, earlier_asks, replies, start_waits
from ndf.domains.queue.decisions import CONDITION, Key
from ndf.domains.queue.shape import WAITS, issue_name
from ndf.domains.queue.shared_asks import SharedAskOps

# 計画の項目: ほかの計画が人へ聞いている行（`issue`・`condition`・`machine`）
KEY = "asked_elsewhere"
Keeping = Callable[[str], AbstractContextManager[None]]


def machines(entry: Mapping[str, Any]) -> dict[Key, str]:
    """計画に残した、ほかの計画が人へ聞いている行 → マシンの名前。前の形の計画には項目が無い。"""
    return {(row["issue"], row[CONDITION]): row["machine"] for row in (entry[KEY] if KEY in entry else ())}


def claimed_rows(
    world: SharedAskOps, main: str, entry: dict[str, Any], new: Sequence[Key], covered: Collection[Key], keeping: Keeping
) -> list[Key]:
    """これから質問にする行 `new` のうち、この計画が聞いてよいもの。質問が出ている行と先の質問で決まる行 `covered` も、聞いていることを延ばす。
    ほかの計画が聞いている行の質問は取り下げる。`keeping` は、1 件の失敗を理由と一緒に出して続けるもの。"""
    asking = decisions.unsettled_rows(entry[WAITS], main)
    keys = {*new, *asking, *covered}
    held = world.claim_asks(main, keys) if keys else {}
    left = {**held, **_unread_rows(world, main, entry, keeping)}
    if left or KEY in entry:
        entry[KEY] = [{"issue": key[0], CONDITION: key[1], "machine": left[key]} for key in sorted(left)]
    for key, machine in held.items():
        if key in asking and asking[key]["state"] == files.WAITING:
            decisions.drop_decision(main, asking[key]["id"], f"{machine} の計画が同じ行を人へ聞いている。その回答を待つ")
        if decisions.is_gate(key[1]):
            earlier_asks.drop_unanswered(entry, key[0])
    return [key for key in new if key not in held]


def _unread_rows(world: SharedAskOps, main: str, entry: dict[str, Any], keeping: Keeping) -> dict[Key, str]:
    """ほかの計画の回答を待っていた行のうち、決まって条件待ちから消えたものの回答を知らせに載せる。Issue を読めず、次のサイクルで読み直す行を返す。"""
    rows = {(w["issue"], c["text"]) for w in entry[WAITS] for c in start_waits.decisions_of(w)}
    unread = {key: machine for key, machine in machines(entry).items() if key not in rows}
    for key in list(unread):
        with keeping(f"{issue_name(entry, key[0])} に写った回答を読めない"):
            keep_written(world, main, entry, key)
            del unread[key]
    return unread


def keep_written(world: SharedAskOps, main: str, entry: dict[str, Any], key: Key) -> None:
    """行 `key` への回答が Issue に写っていれば、待っていた会話への知らせに載せる。"""
    if (answer := world.written_answer(main, *key)) is not None:
        replies.keep_elsewhere(entry, *key, answer)
