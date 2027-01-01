"""計画の周が使う、サブリポジトリの巡回の決まりと、ほかの計画と共有する記録の後始末（#7270・#7271）。

決まりは `World.sub_patrol`（メインリポジトリの設定。`sub_patrols`）、前回の時期と排他は `World.patrol_record`・`begin_patrol`・
`finish_patrol`（`patrol_record`）が持つ。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Optional

from ndf.domains.queue.sub_patrols import DEBT

if TYPE_CHECKING:
    from ndf.domains.queue.sub_patrols import Patrol
    from ndf.domains.queue.world import World


def patrol_rule(world: World, state: Mapping[str, Any], main: str, entry: Mapping[str, Any], kind: str) -> Optional[Patrol]:
    """計画のほかのリポジトリの設定で決まる、`main` の巡回 `kind` の決まり。その設定で決めないなら None（サブリポジトリとして扱わない）。"""
    others = [other for other, row in state["repos"].items() if other != main and not row["leaving"]]
    return world.sub_patrol(others, main, entry["name"], kind)


def note_sub_rule(world: World, state: Mapping[str, Any], main: str, entry: Mapping[str, Any]) -> None:
    """`main` がメインリポジトリの設定で決まるサブリポジトリかと、その負債を測るかを残す（`core/sub_repository`）。この周と、版上げ・分割・棚卸しなどの
    別のプロセスが同じ記録で判定する。決められなければ前の記録のまま続け、次の周で決め直す。"""
    try:
        rule = patrol_rule(world, state, main, entry, DEBT)
        world.note_sub_rule(main, None if rule is None else rule.runs)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git のどの失敗でも、計画は止めずに次の周で決め直す
        print(f"{main} をサブリポジトリとして扱うかを決められない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def begin_shared(world: World, main: str, kind: str, commit: str) -> bool:
    """共有する記録が、時期を決めるのに読んだコミット `commit`（まだ無ければ空）のままなら、巡回を始めると書く。ほかの計画が先なら偽。"""
    seen = world.patrol_record(main, kind)
    return ("" if seen is None else seen.sha) == commit and world.begin_patrol(main, kind, seen)


def finish_shared(world: World, main: str, kind: str, commit: Optional[str] = None) -> None:
    """終わった巡回を、共有する記録に書く。書けなくても計画は続ける（期限が過ぎれば、流していないとみなされる）。"""
    try:
        world.finish_patrol(main, kind, commit)
    except Exception as exc:  # noqa: BLE001 外部コマンド: git のどの失敗でも、終わった巡回の結果は計画に残す
        print(f"{main} の巡回 {kind} の終わりを記録できない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
