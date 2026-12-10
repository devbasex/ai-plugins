"""触る場所の観測（`ndf.progress.plan.touches`）が、ほかの計画（相手の行）を読んで比べる材料にする読み口（#4295）。

`touches` から切り出した。ほかの計画の開き先を探して読む（`_peer_sources`・`_read_peers`）・読んだ計画のうち比べ直す行と
全部の行（`_dirty`・`_all_rows`）・自分の計画の最後の観測（`_final_tried`）・読めなかった計画の持ち越し（`_owed`）を持つ。
`touches` を読むと import の輪になるので、観測の 1 周の文脈は必要な項目だけを引数か `PeerCycle` で受け取る。
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from ndf.progress import lane, store
from ndf.progress.lane import launch, machine


def _tell(text: str) -> None:
    print(f"ndf lanes: 触る場所の観測: {text}", file=sys.stderr)


class PeerCycle(Protocol):
    """ほかの計画を読むために使う、観測の 1 周の文脈（`touches.Cycle`）の項目。締め切りは `time.monotonic()` の値。"""

    deadline: float
    own_budget: float
    peer_wait: float

    @property
    def pid(self) -> str: ...

    view: Any


def _peer_sources(pid: str, recorded: Sequence[Mapping[str, str]]) -> list[machine.PeerSource]:
    """マシンの索引・中継の登録簿・記録した所在の、ほかの計画の開き先。"""
    listed = launch.wrappers()
    if listed is None:
        listed = dict()
    places = [(str(cwd), name) for cwd, name in machine.discover(listed)]
    places += [(p.cwd, p.plan) for p in machine.indexed()]
    places += [(p["cwd"], p["plan"]) for p in recorded]
    return machine.peer_sources(pid, places)


@dataclass
class _Peers:
    sides: list[lane.PlanSide] = field(default_factory=list)
    places: dict[str, dict[str, str]] = field(default_factory=dict)
    unreadable: dict[str, str] = field(default_factory=dict)
    skipped: set[str] = field(default_factory=set)


def _read_peers(ctx: PeerCycle, name_side: Callable[[lane.PlanSide, str], lane.PlanSide]) -> _Peers:
    """ほかの計画を、開かなかった周が続いた順に読む。相手ごとの締め切りで区切り、自分の追記の予算を残す。"""
    got = _Peers()
    owed = ctx.view.owed
    sources = _peer_sources(ctx.pid, ctx.view.places)
    for source in sorted(sources, key=lambda s: (-(owed[s.place.plan_id]["skipped"] if s.place.plan_id in owed else 0), s.place.plan_id)):
        pid, place = source.place.plan_id, source.place
        got.places[pid] = {"plan_id": pid, "cwd": place.cwd, "plan": place.plan}
        budget = store.budget(source.url, ctx.peer_wait)
        now = time.monotonic()
        last = ctx.deadline - ctx.own_budget
        if last - now < budget:
            got.skipped.add(pid)
            continue
        try:
            side = machine.read_peer(source, min(now + budget, last))
        except machine.UNREADABLE as exc:
            _tell(f"計画 {place.plan}（{place.cwd}）を読めない: {type(exc).__name__}")
            got.unreadable[pid] = type(exc).__name__
            continue
        got.sides.append(name_side(side, place.cwd))
    return got


def _dirty(side: lane.PlanSide, seen: Mapping[str, int]) -> set[lane.RowRef]:
    """比較済みの事象番号より後に、比べ直す事象のある行（I7）。"""
    view = side.view
    plan_base = lane.seq_of(seen, view.machine_id)
    changed = {c.lane for c in view.scope_log if c.row is None and c.seq > plan_base}
    out: set[lane.RowRef] = set()
    for name, spec in view.lanes.items():
        base = lane.seq_of(seen, spec.machine_id)
        for row in side.lanes[name]:
            got = view.touches.get((name, row.key))
            found = got is not None and got.seq > plan_base
            # 比較から外した・戻した行は比べ直す（外した行の前の重なりを消し、戻した行を知らせ直せるようにする）
            found = found or ((name, row.key) in view.release_seqs and view.release_seqs[(name, row.key)] > plan_base)
            if name in changed or found or row.added_seq > base or row.started_seq > base:
                out.add(lane.RowRef(view.machine_id, name, row.key))
    return out


def _all_rows(side: lane.PlanSide) -> set[lane.RowRef]:
    return {lane.RowRef(side.view.machine_id, name, r.key) for name in side.view.lanes for r in side.lanes[name]}


def _final_tried(view: Any, rows: Mapping[str, list[lane.LaneRow]]) -> bool:
    """自分の計画の始まったスプリントの行すべてに最後の観測があるか。"""
    return all(
        lane.final_seq(view, name, r.key) is not None
        for name in view.lanes
        for r in rows[name]
        if r.input.get("kind") == "sprint" and r.started_seq > 0
    )


def _owed(failed_peers: set[str], view: Any, rows: Mapping[str, list[lane.LaneRow]], peers: _Peers) -> dict[str, dict[str, Any]]:
    """読めなかった・開かなかった計画の持ち越し。読めた計画は外す。失敗の回数は周に 1 回だけ増やす。"""
    out = {k: dict(v) for k, v in view.owed.items()}
    mine = {view.machine_id, *(spec.machine_id for spec in view.lanes.values())}
    boundary = {k: v for k, v in view.seen.items() if k in mine}

    def entry(pid: str) -> dict[str, Any]:
        return out.setdefault(pid, {"plan_id": pid, "since": boundary, lane.FAILURES: 0, "reason": "", "skipped": 0})

    for side in peers.sides:
        out.pop(side.view.machine_id, None)
    for pid, reason in peers.unreadable.items():
        item = entry(pid)
        if pid not in failed_peers:
            item[lane.FAILURES] += 1
            failed_peers.add(pid)
        item.update(reason=reason, skipped=0)
        if _final_tried(view, rows):
            item["final_tried"] = True
    for pid in peers.skipped:
        entry(pid)["skipped"] += 1
    return out
