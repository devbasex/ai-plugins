"""`ndf plan wait` の実行（保存先の開き方と、読み取りのたびの再読）。"""

from __future__ import annotations

import argparse
import os
from dataclasses import replace
from typing import Any

import sqlalchemy as sa

from ndf.contracts import limits, result
from ndf.core import durable
from ndf.progress import lane, store, store_migrating
from ndf.progress.plan import TOOL, keep, plan_id, run, wait


def _read_notices(a: argparse.Namespace, where: run.Where, conn: sa.Connection) -> wait.Seen:
    pid = plan_id(where.repo, a.plan)
    seen = wait.read_seen(conn, pid, a.after, wait.now())
    view, _ = lane.read_plan(conn, pid)
    state, _ = keep.ensure(where, a.plan, view, os.environ)
    return replace(seen, keeper="down" if state == "down" else "up")


def cmd_wait(a: argparse.Namespace, where: run.Where) -> dict[str, Any]:
    poll = limits.seconds(wait.POLL)
    if store.sqlite_path(where.url) is None:
        # PostgreSQL: これまでどおり、ループの全体で 1 回だけ開く
        with store.open_store(where.url, where.root) as st:

            def read() -> wait.Seen:
                with store.transaction(st) as conn:
                    return _read_notices(a, where, conn)

            seen = wait.wait(read, a.known_stalls, poll, keeper_known=a.keeper_down_known)
    else:
        # SQLite: 読み取りのたびに開いて閉じ、待機の間は共有のロックを持たない（バージョンの移行が排他を取れるようにする）
        last: list[wait.Seen] = []

        def read() -> wait.Seen:
            try:
                with store_migrating.reading(where.url, where.root) as conn:
                    seen = _read_notices(a, where, conn)
            except (durable.StoreInUse, store.StoreBusy):
                # 移行の排他に当たった回は読まず、最後に読んだ番号のまま待ちを続ける
                held = last[-1] if last else wait.Seen(state="", ended=False, notices=(), last_seq=a.after, stalls=())
                return replace(held, notices=(), ended=False)
            last.append(seen)
            return seen

        seen = wait.wait(read, a.known_stalls, poll, keeper_known=a.keeper_down_known)
    got = wait.report(a.plan, seen, a.known_stalls, seen.keeper_known)
    return result.result(
        TOOL, result.OK, got["summary"], items=got["items"], metrics=got["metrics"], next=got["next"], warnings=got["warnings"]
    )
