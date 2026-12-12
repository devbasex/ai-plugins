"""オーガナイザーが計画の知らせを待つ `ndf lanes wait`（#3097・SF9）。判断は `wait_decide` が持つ。

計画とレーンのステートマシンを `parallel-wait.poll` の間隔で読み直し、知らせ・計画の終わり・まだ知らせていない止まりの
どれかが出たら返す。上限の秒を過ぎたら、知らせが無いまま同じ番号で返す（結果の `next` で打ち直す）。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Optional

import sqlalchemy as sa

from ndf.contracts import limits
from ndf.progress import lane, model
from ndf.progress import plan as table
from ndf.progress.plan import wait_decide
from ndf.progress.plan.wait_decide import Seen

POLL = "parallel-wait.poll"


def read_seen(conn: sa.Connection, plan_id: str, after: int, now: datetime) -> Seen:
    """計画のステートマシンの番号より後の知らせと、止まりのキーを読む。"""
    view, events = lane.read_plan(conn, plan_id)
    found = wait_decide.notices([e.as_dict() for e in events], after)
    rows = lane.folded(lane.read_lanes(conn, view))
    stalls = [f"{name}/{r.key}" for name in view.lanes for r in rows[name] if r.stalled(now, table.answer_next_grace())]
    last = max([after, *(e["seq"] for e in found)])
    return Seen(state=view.state, ended=model.is_terminal(view.state), notices=tuple(found), last_seq=last, stalls=tuple(stalls))


def wait(
    read: Callable[[], Seen],
    known: list[str],
    seconds: float,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    keeper_known: bool = False,
) -> Seen:
    """知らせが出るか上限の秒を過ぎるまで読み直す。読むたびに見守りプロセスの状態を通し、居ないことを知らせていなければ返る。

    読まなかった回（`Seen.skipped`）は、番号・止まり・見守りの通知済みのフラグを変えずに待ちを続ける。上限まで 1 回も
    読めなければ、渡された止まりとフラグのまま返す。"""
    interval = limits.value(POLL, "interval")
    deadline = clock() + seconds
    flag = keeper_known
    seen: Optional[Seen] = None
    while True:
        got = read()
        ended = False
        if not got.skipped:
            warn, after = wait_decide.keeper_step(got.keeper, flag)
            seen = replace(got, keeper_warn=warn, keeper_known=after)
            ended = wait_decide.done(seen, known, flag)
            flag = after
        elif seen is None:
            seen = replace(got, stalls=tuple(known), keeper_known=flag)
        if ended or clock() >= deadline:
            return seen
        sleep(interval)


KEEPER_DOWN = "見守りプロセスが居ない。利用者の環境で ndf lanes start --resume {plan} を打ち直す"


def report(plan: str, seen: Seen, known: list[str], keeper_known: bool = False) -> dict[str, Any]:
    """結果の中身（要約・知らせ・次に打つ wait）。"""
    new_stalls = sorted(set(seen.stalls) - set(known))
    ended = seen.ended
    summary = f"計画 {plan}: 知らせ {len(seen.notices)}・新しい止まり {len(new_stalls)}" + ("・計画は終わった" if ended else "")
    return {
        "summary": summary,
        "items": list(seen.notices),
        "metrics": {"state": seen.state, "last_seq": seen.last_seq, "stalls": list(seen.stalls), "new_stalls": new_stalls},
        "next": None if ended else wait_decide.next_wait(plan, seen, keeper_known),
        "warnings": [KEEPER_DOWN.format(plan=plan)] if seen.keeper_warn else [],
    }


def now() -> datetime:
    return datetime.now(UTC)
