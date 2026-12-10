"""続きの起動の席と、席の無い続きの起動の再実行（`run` と `run_leave` が使う。#4575・#5151）。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ndf.progress import lane
from ndf.progress.lane import launch, liveness, machine


def seat_of(view: lane.PlanView, lane_name: str, row: str) -> str:
    """行を始めた起動の席（`マシン ID:行`）。続きの起動はこの席を使う（`launch_lane` と `_relaunch`）。"""
    return f"{view.lanes[lane_name].machine_id}:{row}"


def retry_without_seat(
    own: machine.PlanLanes,
    wrapper: str,
    where: machine.PlanPlace,
    recovery: bool,
    go: machine.Go,
    counted: tuple[tuple[str, ...], tuple[str, ...]] | None = None,
) -> dict[str, Any]:
    """登録簿に席が無い（手で起動したレーンなど）続きの起動の再実行。起動の許可（レーン数の上限の判定）を通して、席の指定を
    外して再実行する。導入先は選び直さない（#4575 の決定 6）。`counted`（呼んだ排他の中で数えた `held`・`standby`）があれば、許可を呼び直さず
    その値で打つ（待機を出る手は、すでに起動の排他の中にいる。#5151）。上限に当たれば起動の待ちで、失敗に数えない。起動し直し（`recovery`）
    は、許可が数えるために読んだ一覧でもう一度確かめてから打つ。結果には `no_seat` を付ける。"""
    if counted is not None:
        return {**go(*counted), "no_seat": True}
    seen: list[Mapping[str, Mapping[str, Any]] | None] = []

    def listed() -> Mapping[str, Mapping[str, Any]] | None:
        seen.append(launch.wrappers())
        return seen[-1]

    def again(held: tuple[str, ...], standby: tuple[str, ...]) -> dict[str, Any]:
        skipped = relaunch_check(seen[-1], wrapper) if recovery and seen else None
        return skipped if skipped is not None else go(held, standby)

    retried = machine.admitted(own, wrapper, listed, again, where, starts=False)
    return {**retried, "no_seat": True}


def relaunch_check(listing: Mapping[str, Mapping[str, Any]] | None, wrapper: str) -> dict[str, Any] | None:
    """再開の指示による起動し直しを打つ前の確かめ。一覧を読めなければ打たずに失敗、期待する名前のラッパーが動いていれば打たずに
    成功の結果を返す。打ってよければ None。"""
    if listing is None:
        return {"ok": False, "detail": f"ラッパーの一覧を読めないので、{wrapper} を起動し直さない"}
    if liveness.wrapper_running(listing.get(wrapper)):
        return {"ok": True, "detail": f"ラッパー {wrapper} が既に動いているので、起動し直さない"}
    return None
