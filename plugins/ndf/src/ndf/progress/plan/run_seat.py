"""続きの起動の席と、席の無い続きの起動の再実行（`run` と `run_leave` が使う。#4575・#5151）。"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ndf.progress import lane
from ndf.progress.lane import launch, liveness, machine


def seat_of(view: lane.PlanView, lane_name: str, row: str) -> str:
    """行を始めた起動の席（`マシン ID:行`）。続きの起動はこの席を使う（`launch_lane` と `_relaunch`）。"""
    return f"{view.lanes[lane_name].machine_id}:{row}"


def continue_launch(
    go: Callable[..., dict[str, Any]],
    own: machine.PlanLanes,
    wrapper: str,
    where: Callable[[], machine.PlanPlace],
    recovery: bool,
    counted: tuple[tuple[str, ...], tuple[str, ...]] | None = None,
) -> dict[str, Any]:
    """動いているレーンの続きの起動（`launch_lane` の続きの分岐・`_relaunch`・`run_leave._launch_leave`）。行を始めた起動の席を使って
    `go(held, standby, seated=True)` を打ち、登録簿に席が無ければ（`no_seat`）`retry_without_seat` で席の指定を外して実行し直す。
    `counted` があればその（`held`, `standby`）で打ち、実行し直しも許可を呼び直さない。`where` は実行し直すときだけ読む。"""
    got = go(*(counted or ((), ())), seated=True)
    if not got.get("no_seat"):
        return got
    return retry_without_seat(own, wrapper, where(), recovery, go, counted)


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


def goal_launch(spec: dict[str, Any], lane_name: str, row: str, work: lane.LaneRow | None, first: str) -> tuple[str, Path]:
    """続きの起動の起動先（今の有効な導入の `bin/ndf`）を選び、`first` の前に `/goal` コマンドの行を付けた入力と起動先を返す
    （`launch_lane` の回答の後の分岐と `_relaunch`）。行が無い・入力を組めなければ `launch.Unsupported`。"""
    chosen = launch.installed_entry(Path(spec["cwd"]))
    if work is None:
        raise launch.Unsupported(f"レーン {lane_name} に行 {row} が無い")
    return launch.with_goal(lane_name, work, first, chosen), chosen
