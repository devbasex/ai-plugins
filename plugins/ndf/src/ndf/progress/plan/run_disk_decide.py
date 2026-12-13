"""計画を進める耐久ワークフローの、ディスクの空きの待ちの判断（#5008）。DB も DBOS も読まない純粋な関数である。

行を始める起動が、ディスクの空きが下限を下回って待たされた（結果の `waiting.reason` が `disk`）ときは、起動の失敗に数えず、
`disk_low` のリクエストを 1 件だけ開いてオーガナイザーへ知らせる。開いている間は足さない。オーガナイザーが閉じても待ちが続けば
開き直す。動いている計画で、読み直しの行を始める起動をすべて打ち終え、どれも空きで待たされなかった（か、起動する行が無い）なら
閉じる。人が手で直さなくても、空きが戻れば起動して知らせが閉じる。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any, Optional

from ndf.progress.plan.run_acts import DISK_LOW, CloseDisk, Launch, Leave, Report
from ndf.progress.plan.run_state import WATCHED_STATES, RunState, _snap


def disk_notice(state: RunState, act: Launch, value: dict[str, Any]) -> RunState:
    """空きで待たせた起動を `disk_waits` に足し、`disk_low` が開いておらず並べてもいなければ知らせを `unreported` に並べる。"""
    state = replace(state, disk_waits=(*state.disk_waits, act.key))
    if DISK_LOW in _snap(state).reported or DISK_LOW in state.reported or any(u.key == DISK_LOW for u in state.unreported):
        return state
    facts = (("disks", list(value["waiting"].get("disks") or [])),)
    return replace(state, unreported=(*state.unreported, Report("", DISK_LOW, str(value.get("detail")), DISK_LOW, facts)))


def disk_clear(state: RunState, found: Sequence[Launch | Leave]) -> Optional[CloseDisk]:
    """`disk_low` を閉じるときなら手を返す。計画が動いていて、`disk_low` が開いていて、この読み直しで空きの待ちが無く、
    行を始める起動の候補が残っていないときだけである。計画が止まっていれば閉じても書けないので出さない（読み直しと繰り返さない）。"""
    snap = _snap(state)
    if snap.state not in WATCHED_STATES or DISK_LOW not in snap.reported or state.disk_waits:
        return None
    starting = [a for a in found if isinstance(a, Launch) and not a.halt and not a.continues]
    return None if starting else CloseDisk()


def closed(state: RunState) -> RunState:
    """閉じた `disk_low` を写しと知らせた記録から外す（同じ読み直しで 2 回閉じない）。"""
    snap = _snap(state)
    return replace(
        state,
        snapshot=replace(snap, reported=[k for k in snap.reported if k != DISK_LOW]),
        reported=tuple(k for k in state.reported if k != DISK_LOW),
    )
