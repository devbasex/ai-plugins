"""計画が流す中で起票した Issue（版上げのリファクタリング・課題発見・確かめ）を、計画の流してよい範囲へ入れる（#6683）。

周の読み取りの中で、起票を見つけた所が `note_filed` で番号を計画のリポジトリに残し、読み取りの終わりに `put_filed` がまとめて
範囲のマイルストーンかラベル（`queue.scope`）を付ける。範囲を決めていなければ付けず、計画の範囲の中にだけ足す。
付けられなければ、その Issue は範囲の外に残るので「範囲の外に起票した」を事象に残す（だれも流さないまま埋もれさせない）。
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Optional, Union

from ndf.domains.queue import events
from ndf.domains.queue.scope import INSIDE, SCOPE

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 計画のリポジトリの、この周に起票してまだ範囲へ入れていない Issue の番号（周の中だけで使い、`put_filed` が外す）
JUST_FILED = "just_filed"


def filed_number(found: Union[int, str]) -> Optional[int]:
    """起票した Issue の番号か URL から番号を読む。読めなければ None。"""
    tail = str(found).rstrip("/").rsplit("/", 1)[-1]
    return int(tail) if tail.isdigit() else None


def note_filed(entry: dict[str, Any], found: Iterable[Optional[Union[int, str]]]) -> None:
    """起票した Issue（番号か URL。None は起票しなかった）を、範囲へ入れる番号として残す。"""
    numbers = [n for n in (filed_number(f) for f in found if f) if n is not None]
    if numbers:
        entry[JUST_FILED] = sorted({*(entry[JUST_FILED] if JUST_FILED in entry else []), *numbers})


def put_filed(world: World, state: dict[str, Any], main: str, entry: dict[str, Any]) -> None:
    """残した番号の Issue を流してよい範囲へ入れる。入れられなければ「範囲の外に起票した」を事象に残す。"""
    scope = entry.get(SCOPE)
    for number in entry.pop(JUST_FILED) if JUST_FILED in entry else []:
        try:
            if scope is not None:
                world.put_in_scope(main, number, scope)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 範囲へ入れられなくても、ほかの Issue と計画は続ける
            print(f"{main} の #{number} を流してよい範囲へ入れられない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            reason = f"流してよい範囲（{scope['kind']}:{scope['name']}）の外に起票した。範囲のマイルストーンかラベルを付けられない: {exc}"
            events.add_event(state, events.FILED_OUTSIDE, main, f"#{number}", reason)
            continue
        entry[INSIDE] = sorted({*entry[INSIDE], number})
