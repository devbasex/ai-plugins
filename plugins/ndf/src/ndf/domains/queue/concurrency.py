"""計画が同時に流す `ndf run` の数の上限: マシンごとの値を `concurrency.json` に持ち、回っている計画を止めずに変える（#5997）。"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from ndf.core.plan.files import read_json, write_json

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

CONCURRENCY = "concurrency.json"
# 計画の、この周で使う上限の項目
LIMIT = "concurrency"


def saved_limit(folder: Path) -> Optional[int]:
    """`--concurrency` で決めた上限。決めていなければ None。"""
    found = read_json(folder / CONCURRENCY)
    return None if found is None else int(found[LIMIT])


def set_limit(folder: Path, limit: int) -> None:
    """上限を決める。回っている計画は次の読み直しで使う。"""
    write_json(folder / CONCURRENCY, {LIMIT: limit})


def effective_limit(state: Mapping[str, Any], world: World) -> int:
    """この周で使う上限。前の形の計画の途中の周には項目が無いので、起動したときの数を使う。"""
    found = state.get(LIMIT)
    return world.concurrency if found is None else int(found)
