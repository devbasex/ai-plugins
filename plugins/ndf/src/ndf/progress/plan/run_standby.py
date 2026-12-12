"""待機を出る手（#5151）の対象を、読んだ計画とレーンのステートマシンから選ぶ部品。`run.snapshot_of` が写しへ載せる。

DB も DBOS も読まない。ラッパーの一覧だけは生死の材料（`liveness.Probes`）から読む。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import Any

from ndf.progress import lane
from ndf.progress.lane import launch, liveness, waits
from ndf.progress.lane.types import APPROVAL_WAIT, PHASE_WAIT, Standby, Wait


def leave_targets(
    view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], found: liveness.Probes | None
) -> tuple[list[dict[str, Any]], list[str], list[tuple[str, str, str]]]:
    """待機を出る手の対象（`Snapshot.standby`）と、待ちが残る待機レーンのスプリント（`Snapshot.waiting`）と、そのうちラッパーが
    消えたレーンの（レーン, 行, スプリントの ID）（`Snapshot.lost`）（#5151）。

    レーンごとに `waits.standby_of` を 1 回呼ぶ。未完了の予約を持つレーンは待ちの一致を見ずに予約から復元し、予約が無く待ちのすべてが
    解けたレーンは待ちから作る。待ちが残り予約が無いレーンは `waiting` に載せ、ラッパーの一覧を読めてそのラッパーが動いていなければ
    `lost` にも載せる。画面へ返送した後に予約の `act` を持つ `row_resumed` が無いまま（`Standby.unresumed`）ラッパーが消えたレーンは、
    その予約を引き継ぐ手にし、耐久ステップが予約を戻す（`standby_returned`、事由 `vanished`。#5151 の r2-4・r2-5）。"""
    items: list[dict[str, Any]] = []
    waiting: list[str] = []
    lost: list[tuple[str, str, str]] = []
    table = found.wrappers() if found is not None else None
    for name in view.lanes:
        vanished = _vanished(view, name, table, found)
        row = next((r for r in rows[name] if r.state == lane.RUNNING and r.sprint_id), None)
        got = waits.standby_of(view, rows, name)
        if row is not None and got.reserved is None and got.unresumed is not None and vanished:
            got = dataclasses.replace(got, reserved=got.unresumed)
        if row is None or (not got.waits and got.reserved is None):
            continue
        if got.reserved is None and set(got.released) != set(got.waits):
            waiting.append(str(row.sprint_id))
            if vanished:
                lost.append((name, row.key, str(row.sprint_id)))
            continue
        items.append(_standby_item(view, name, row, got, vanished))
    return items, waiting, lost


def _vanished(view: lane.PlanView, name: str, table: Mapping[str, Mapping[str, Any]] | None, found: liveness.Probes | None) -> bool:
    """ラッパーの一覧を読めて、レーンのラッパーが動いていないか（読めなければ偽）。"""
    wrapper = found.wrapper_name(name) if found is not None else launch.view_wrapper(view, name)
    return table is not None and not liveness.wrapper_running(table.get(wrapper))


def covered_requests(view: lane.PlanView) -> list[str]:
    """待機を出る手の予約に覆われた開いた承認のリクエストのキー（`waits.covering`。#5151）。"""
    return [
        r.key
        for r in view.open_requests()
        if r.lane in view.lanes and waits.covering(view, str(r.lane), Wait(APPROVAL_WAIT, r.key)) is not None
    ]


def _standby_item(
    view: lane.PlanView,
    name: str,
    row: lane.LaneRow,
    got: Standby,
    vanished: bool,
) -> dict[str, Any]:
    """`Snapshot.standby` の 1 件。`got.reserved` があればその予約の手と覆いを、無ければ解けた待ちを覆いにする。"""
    covers = got.reserved.covers if got.reserved is not None else got.waits
    approvals = {w.key for w in covers if w.reason == APPROVAL_WAIT}
    requests = [k for k in view.requests if k in approvals]
    marks = [view.standby_marks.get((name, w.reason, w.key)) for w in covers]
    seqs = [row.held_seq if w.reason == PHASE_WAIT else row.answered_seq for w in covers]
    seqs += [m.seq for m in marks if m is not None and m.kind in ("returned-partial", "returned-vanished")]
    spent = [(w.key, m.act) for w, m in zip(covers, marks) if m is not None and m.kind == "returned-spent"]
    single = len(requests) == 1 and len(covers) == 1
    tool_use = view.requests[requests[0]].body.get("tool_use_id") if single else None
    # 渡した記録のある回答は、開いた質問がもう無いので続きの起動で渡す（ラッパーが消えて戻した予約の回復も同じ。#5151 の r2-4）
    deliver = bool(tool_use) and view.requests[requests[0]].delivered is None
    return dict(
        lane=name,
        row=row.key,
        sid=row.sprint_id,
        seq=max(seqs, default=0),
        covers=[[w.reason, w.key] for w in covers],
        requests=requests,
        reserved=got.reserved.act if got.reserved is not None else None,
        spent=[list(x) for x in spent],
        vanished=vanished,
        route="deliver" if deliver else "launch",
    )
