"""計画が流す中で起票した Issue（版上げのリファクタリング・課題発見・確かめ）を、計画の流してよい範囲へ入れる（#6683）。

周の読み取りの中で、起票を見つけた所が `note_filed` で番号を計画のリポジトリに残し、読み取りの終わりに `put_filed` がまとめて
範囲のマイルストーンかラベル（`queue.scope`）を付ける。範囲を決めていなければ付けず、計画の範囲の中にだけ足す。
付けられなければ、その Issue は範囲の外に残るので「範囲の外に起票した」を事象に残す（だれも流さないまま埋もれさせない）。

サブリポジトリでは、流した Issue の確かめが起票したもの（`note_filed` に元の Issue `origin` を渡す）と、流した Issue から分かれたもの（`put_derived`）
だけを、元の Issue の必要な理由を本文に写して入れる（`need_reason`）。オーナーの要望から出た起票（文書の巡回。`note_filed` の `wished`）は、
本文に必要な理由を持つので、そのまま入れる（#7224）。メインリポジトリの設定（`sub_patrols`）で選んだ種類の巡回の起票（`note_filed` の `patrol`）は、
選んだことを必要な理由として本文に書いて入れる（#7256）。ほかの起票は範囲へ入れず、`--status` の範囲の外の Issue に出す（#7104）。
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Optional, Union

from ndf.core import tracker
from ndf.domains.queue import events
from ndf.domains.queue.patrol_rules import patrol_rule
from ndf.domains.queue.scope import INSIDE, SCOPE

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 計画のリポジトリの、この周に起票してまだ範囲へ入れていない Issue の番号（周の中だけで使い、`put_filed` が外す）
JUST_FILED = "just_filed"
# そのうち、流した Issue の確かめが起票したものの、番号（文字列）→ 元の Issue の番号（同じく周の中だけで使う）
FILED_FROM = "just_filed_from"
# そのうち、オーナーの要望から出た起票の番号（同じく周の中だけで使う）
FILED_WISHED = "just_filed_wished"
# そのうち、計画の巡回が起票したものの、番号（文字列）→ 巡回の種類（`sub_patrols.KINDS`。同じく周の中だけで使う）
FILED_BY = "just_filed_by"


def filed_number(found: Union[int, str]) -> Optional[int]:
    """起票した Issue の番号か URL から番号を読む。読めなければ None。"""
    tail = str(found).rstrip("/").rsplit("/", 1)[-1]
    return int(tail) if tail.isdigit() else None


def _note_each(entry: dict[str, Any], key: str, numbers: Iterable[int], value: Union[int, str]) -> None:
    """`entry` の表 `key`（番号の文字列 → 値）に、起票した番号のそれぞれの値 `value` を足す。"""
    entry[key] = {**(entry[key] if key in entry else {}), **{str(n): value for n in numbers}}


def note_filed(
    entry: dict[str, Any],
    found: Iterable[Optional[Union[int, str]]],
    origin: Optional[int] = None,
    wished: bool = False,
    patrol: Optional[str] = None,
) -> None:
    """起票した Issue（番号か URL。None は起票しなかった）を、範囲へ入れる番号として残す。
    流した Issue の確かめが起票したものは、元の Issue の番号 `origin` を渡す。渡さない起票は、サブリポジトリでは範囲へ入れない。
    ただしオーナーの要望から出た起票（`wished`）は入れる。計画の巡回が起票したものは、巡回の種類
    `patrol` を渡すと、メインリポジトリの設定でその種類を選んだサブリポジトリでも入れる。"""
    numbers = [n for n in (filed_number(f) for f in found if f) if n is not None]
    if not numbers:
        return
    entry[JUST_FILED] = sorted({*(entry[JUST_FILED] if JUST_FILED in entry else []), *numbers})
    if origin is not None:
        _note_each(entry, FILED_FROM, numbers, origin)
    if wished:
        entry[FILED_WISHED] = [*(entry[FILED_WISHED] if FILED_WISHED in entry else []), *numbers]
    if patrol is not None:
        _note_each(entry, FILED_BY, numbers, patrol)


def put_number(world: World, main: str, entry: dict[str, Any], number: int) -> None:
    """Issue `number` に流してよい範囲のマイルストーンかラベルを付け（範囲を決めていれば）、計画の範囲の中に足す。"""
    if entry.get(SCOPE) is not None:
        world.put_in_scope(main, number, entry[SCOPE])
    entry[INSIDE] = sorted({*entry[INSIDE], number})


def put_derived(world: World, main: str, entry: dict[str, Any], numbers: Iterable[int], origin: int) -> None:
    """サブリポジトリで、流した Issue `origin` から分けて起票した Issue に必要な理由を写し、流してよい範囲へ入れる。サブリポジトリでなければ何もしない。"""
    if world.is_sub_repository(main):
        for number in numbers:
            world.give_reason(main, number, [origin])
            put_number(world, main, entry, number)


def _pop_noted(entry: dict[str, Any], key: str, empty: Any) -> Any:
    """周の中だけで使う `entry` の `key` を外して返す。無ければ `empty`。"""
    return entry.pop(key) if key in entry else empty


def put_filed(world: World, state: dict[str, Any], main: str, entry: dict[str, Any]) -> None:
    """残した番号の Issue を流してよい範囲へ入れる。入れられなければ「範囲の外に起票した」を事象に残す。"""
    scope = entry.get(SCOPE)
    origins, patrols = _pop_noted(entry, FILED_FROM, {}), _pop_noted(entry, FILED_BY, {})
    wished = _pop_noted(entry, FILED_WISHED, [])
    for number in _pop_noted(entry, JUST_FILED, []):
        try:
            kind = patrols[str(number)] if str(number) in patrols else None
            rule = None if kind is None else patrol_rule(world, state, main, entry, kind)
            if kind is not None and rule is not None and rule.chosen:  # 選んだことを必要な理由として書く
                world.give_patrol_reason(main, number, kind)
                put_number(world, main, entry, number)
                continue
            if str(number) in origins:
                put_derived(world, main, entry, [number], origins[str(number)])
            if number in wished or (rule is None and not world.is_sub_repository(main)):  # 選んでいない種類は入れない（#7270）
                put_number(world, main, entry, number)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 範囲へ入れられなくても、ほかの Issue と計画は続ける
            print(
                f"{main} の {tracker.shown_ref(main, number)} を流してよい範囲へ入れられない: {type(exc).__name__}: {exc}",
                file=sys.stderr,
                flush=True,
            )
            shown = "" if scope is None else f"（{scope['kind']}:{scope['name']}）"
            what = "範囲のマイルストーンかラベルを付けられないか、サブリポジトリの必要な理由を書けない"
            reason = f"流してよい範囲{shown}の外に起票した。{what}: {exc}"
            events.add_event(state, events.FILED_OUTSIDE, main, f"#{number}", reason)
