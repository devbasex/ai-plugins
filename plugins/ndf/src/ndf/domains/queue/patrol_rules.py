"""計画の周が使う、サブリポジトリの巡回の決まりと、ほかの計画と共有する記録の後始末（#7270）。課題発見と負債の測りが使う。

決まりは `World.sub_patrol`（メインリポジトリの設定。`sub_patrols`）、前回の時期と排他は `World.patrol_record`・`begin_patrol`・
`finish_patrol`（`patrol_record`）が持つ。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from ndf.domains.queue.sub_patrols import Patrol
    from ndf.domains.queue.world import World


def patrol_rule(world: World, state: Mapping[str, Any], main: str, entry: Mapping[str, Any], kind: str) -> Optional[Patrol]:
    """計画のほかのリポジトリの設定で決まる、`main` の巡回 `kind` の決まり。その設定で決めないなら None（今の `queue.sub_repository` で決める）。"""
    others = [other for other, row in state["repos"].items() if other != main and not row["leaving"]]
    return world.sub_patrol(others, main, entry["name"], kind)


def finish_shared(world: World, main: str, kind: str, commit: Optional[str] = None) -> None:
    """終わった巡回を、共有する記録に書く。書けなくても計画は続ける（期限が過ぎれば、流していないとみなされる）。"""
    try:
        world.finish_patrol(main, kind, commit)
    except Exception as exc:  # noqa: BLE001 外部コマンド: git のどの失敗でも、終わった巡回の結果は計画に残す
        print(f"{main} の巡回 {kind} の終わりを記録できない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
