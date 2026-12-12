"""回答を載せるレーンの作業の選び方と確かめ（`ndf.progress.plan` が公開する名前の元。#4685）。

`plan/__init__.py` が 1,000 行の上限に近いので、回答を載せる作業の選び方に閉じた部分を置く。計画のステートマシンへは書かない。
"""

from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from ndf.progress import lane, model, store
from ndf.progress.lane import liveness
from ndf.progress.plan.run_decide import RELEASE_READY

# レーンのリリースのリクエストの中身で、スプリントのステートマシンの ID を持つ項目（回答を載せるレーンの作業を引く）
SPRINT_STATE = "sprint_state"


def answered_row(conn: sa.Connection, pid: str, rows: lane.Lanes, request: lane.Request) -> Optional[tuple[str, str, lane.LaneRow]]:
    """回答を載せるレーンの作業（計画の ID, レーン, 行）。特定できなければ None。

    リクエストの中身の `sprint_state`（レーンのリリースのリクエストが持つ）があればその作業、無ければそのレーンの実行中の作業。
    どちらも、記録された ID が行のスプリントを指す行だけを、この計画の中から選ぶ。`release_ready` は戻す先のレーンを持たない。
    """
    if request.body.get("kind") == RELEASE_READY:
        return None
    sprint_id = request.body.get(SPRINT_STATE)
    if sprint_id:
        found = lane.sprint_row(conn, sprint_id)
        return found if found is not None and found[0] == pid else None
    row = liveness.running_row(rows[request.lane]) if request.lane in rows else None
    if row is None:
        return None
    view, _ = lane.read_plan(conn, pid)
    own = lane.names_own_sprint(view, request.lane, row.key, store.read_machine(conn, str(row.sprint_id)))
    return (pid, request.lane, row) if own else None


def check_receiving_row(
    view: lane.PlanView,
    request: lane.Request,
    found: Optional[tuple[str, str, lane.LaneRow]],
    expected: Optional[tuple[str, str]],
) -> None:
    """回答を書く前の、載せる作業の確かめ。当たれば `model.Refused`。

    `expected`（承認ゲートの回答を書いた行のキーとスプリントの ID）があるのに選んだ行 `found` が違う場合と、戻す先のレーンを
    持つリクエストで行を選べない場合を断る。
    """
    if expected is not None and (found is None or expected != (found[2].key, found[2].sprint_id)):
        raise model.Refused(
            f"承認を書いた作業 {expected[0]}（{expected[1]}）に回答を載せられなくなった。承認はスプリントに記録済みで、"
            f"計画とレーンには書いていない。ndf lanes status {view.name} で確かめて、閉じるか回答し直す"
        )
    if found is None and request.lane is not None and request.body.get("kind") != RELEASE_READY:
        raise model.Refused(
            f"レーン {request.lane} に回答を載せる作業が無く、何も書かなかった。行の ID が誤っていれば復旧してから回答し直す"
        )
