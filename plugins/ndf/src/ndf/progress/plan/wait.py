"""オーガナイザーが計画の知らせを待つ `ndf lanes wait`（#3097・SF9）。判断は `wait_decide` が持つ。

計画とレーンのステートマシンを `parallel-wait.poll` の間隔で読み直し、知らせ・計画の終わり・まだ知らせていない止まりの
どれかが出たら返す。上限の秒を過ぎたら、知らせが無いまま同じ番号で返す（結果の `next` で打ち直す）。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa

from ndf.contracts import limits
from ndf.progress import lane, model, store_defer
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
    read: Callable[[float], Seen],
    known: list[str],
    seconds: float,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    keeper_known: bool = False,
) -> Seen:
    """知らせが出るか上限の秒を過ぎるまで読み直す。読むたびに見守りプロセスの状態を通し、居ないことを知らせていなければ返る。

    `read` は読みの期限を受け取る。上限の秒の中で受けた混雑（`StoreBusy`）は、見守りの状態を通さずに次の読み直しへ回す（#5550）。"""
    interval = limits.value(POLL, "interval")
    deadline = clock() + seconds
    flag = keeper_known
    while True:
        seen = store_defer.read_or_defer(read, deadline, clock)
        if isinstance(seen, store_defer.Deferred):
            sleep(min(interval, max(0.0, deadline - clock())))
            continue
        warn, after = wait_decide.keeper_step(seen.keeper, flag)
        seen = replace(seen, keeper_warn=warn, keeper_known=after)
        if wait_decide.done(seen, known, flag) or clock() >= deadline:
            return seen
        flag = after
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
