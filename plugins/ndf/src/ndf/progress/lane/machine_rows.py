"""ステートマシンを、全体の状態つきでまとめて読む（`ndf.progress.lane` が公開する）。行のスプリントの判定と行の復旧が使う。"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any, NamedTuple, Optional

import sqlalchemy as sa

from ndf.progress import model
from ndf.progress.store import EVENTS, MACHINES


class MachineRow(NamedTuple):
    """ステートマシンの記録と、全体の状態（最後の全体の状態の事象。無ければ階層の初期値で、状態を持たない階層は None）。"""

    id: str
    level: str
    repo: str
    name: str
    parent_id: Optional[str]
    state: Optional[str]


def _machines(conn: sa.Connection, *where: Any) -> list[MachineRow]:
    """条件に当たるステートマシンを、全体の状態の事象を外部結合して 1 回の SQL で読む。"""
    state_events = sa.and_(EVENTS.c.machine_id == MACHINES.c.id, EVENTS.c.row_key.is_(None), EVENTS.c.state.is_not(None))
    columns = (MACHINES.c.id, MACHINES.c.level, MACHINES.c.repo, MACHINES.c.name, MACHINES.c.parent_id, EVENTS.c.state)
    q = sa.select(*columns).select_from(MACHINES.outerjoin(EVENTS, state_events)).where(*where)
    found: dict[str, MachineRow] = {}
    for r in conn.execute(q.order_by(MACHINES.c.id, EVENTS.c.seq)):
        state = r.state if r.state is not None else model.table_state(r.level, ())
        found[r.id] = MachineRow(r.id, r.level, r.repo, r.name, r.parent_id, state)
    return list(found.values())


def machines_by_id(conn: sa.Connection, ids: Collection[str]) -> dict[str, MachineRow]:
    """ID の集まりのステートマシンを 1 回の SQL で読む。無い ID は返りに含めない。"""
    if not ids:
        return {}
    return {m.id: m for m in _machines(conn, MACHINES.c.id.in_(list(ids)))}


def machines_by_name(conn: sa.Connection, pairs: Collection[tuple[str, str]]) -> dict[tuple[str, str], list[MachineRow]]:
    """（親の ID, 名前）の組の集まりに当たるスプリントのステートマシンを 1 回の SQL で読む。当たらない組は返りに含めない。"""
    found: dict[tuple[str, str], list[MachineRow]] = {}
    if not pairs:
        return found
    pair = sa.tuple_(MACHINES.c.parent_id, MACHINES.c.name)
    for m in _machines(conn, MACHINES.c.level == "sprint", pair.in_(list(pairs))):
        found.setdefault((m.parent_id, m.name), []).append(m)
    return found
