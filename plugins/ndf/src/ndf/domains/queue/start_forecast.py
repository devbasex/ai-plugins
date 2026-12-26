"""`ndf supervisor --status` の始まる見込みの順（#7228）: キューの Issue が、計画の全体（リポジトリをまたぐ）で何番目に始まりそうか。

選ぶ決まりは持たない。計画の写しに `starts.plan_starts` を当て、始まったものを周と同じ口（`starts.settle_start`・`operations.settle_hand`）で写し、
流しているものを 1 つ終わらせてまた選ぶことを、キューが空になるか流しているものが尽きるまで繰り返す。何度選んでも始まらない Issue（流してよい範囲の外・
認証切れなど）は番号を持たず、理由は `--status` の `waits` に出る。

終わる順は分からないので、PR が開いているもの・マージを待つもの、残りは始めた順とみなす。課題発見と版上げは始まらないとみなす
（課題発見は残った空きだけを使い、版上げはスロットを使わない）。順は見込みで、始める側はこれを読まない。
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, NamedTuple, cast

from ndf.domains.queue import discover, open_pulls, operations, priority, starts, stocktake, verify_cycle
from ndf.domains.queue.account_usage import LIMITED
from ndf.domains.queue.shape import (
    AGAIN,
    CI_WAITING,
    DISCOVER_RUN,
    HANDED,
    SLOT_WANTED,
    STOCKTAKE_RUN,
    VERIFY,
    discovering,
    drop_number,
    drop_row,
    handed_issues,
    stocktaking,
)

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 結果の項目のキー
KEY = "start_position"


class _Still(NamedTuple):
    """外を読まない `World`（`plan_starts` が見る所だけ）。`concurrency` は計画に上限が無いときに使う数。"""

    concurrency: int

    def releasing(self, _main: str) -> bool:
        return True

    def stocktaking(self, _main: str) -> bool:
        return False

    def discovering(self, _main: str) -> bool:
        return True


class _Flowing(NamedTuple):
    """流しているもの 1 つ。`kind` は `plan_starts` の種類。"""

    main: str
    number: int
    kind: str


def start_positions(state: Mapping[str, Any], resting: bool) -> dict[tuple[str, int], int]:
    """（リポジトリ・キューの Issue）→ 計画の全体で始まる見込みの順（1 から）。始まらないものは入らない。

    `state` は項目を補った計画、`resting` は中断しているか（再開は人の手なので、中断の間は空）。すべてのアカウントが上限の間は、
    待てばリセットされるので、リセットの後の順を出す。"""
    if resting:
        return {}
    state = copy.deepcopy(dict(state))
    usage = state.get("usage")
    if usage is not None and usage["state"] == LIMITED:
        state["usage"] = None
    world = cast("World", _Still(1))
    waiting = {(main, number) for main, entry in state["repos"].items() for number in entry["queue"]}
    flowing = _flowing_now(state)
    order: list[tuple[str, int]] = []
    while len(order) < len(waiting):
        begun = starts.plan_starts(state, world, False)
        for main, number, kind in begun:
            _begin(state, main, number, kind)
            order += [(main, number)] if (main, number) in waiting and kind in (starts.START, verify_cycle.KIND, operations.HAND) else []
            flowing += [_Flowing(main, number, kind)] if kind != starts.GIVE_SLOT else []
        if not begun:
            if not flowing:
                break
            _finish(state["repos"], flowing.pop(0))
    return {key: place for place, key in enumerate(order, 1)}


def _flowing_now(state: Mapping[str, Any]) -> list[_Flowing]:
    """今流しているもの。PR が開いているもの（ほかのマシンのものを含む）とマージを待つものを先に、その中は優先の高いリポジトリから。"""
    near: list[_Flowing] = []
    rest: list[_Flowing] = []
    for main, entry in priority.by_priority(state["repos"]):
        pulls = [p["issue"] for p in (entry[open_pulls.KEY] or {"pulls": []})["pulls"]]
        resting = {*entry[AGAIN], *entry["queue"]}  # PR が開いていても、まだ流していない
        merging = [n for n in dict.fromkeys([*pulls, *entry[CI_WAITING]]) if n not in resting]
        near += [_Flowing(main, n, starts.START) for n in merging]
        rest += [_Flowing(main, n, starts.START) for n in entry["running"] if n not in merging and n not in resting]
        rest += [_Flowing(main, n, verify_cycle.KIND) for n in verify_cycle.running_verifies(entry)]
        rest += [_Flowing(main, n, operations.HAND) for n in handed_issues(entry)]
        rest += [_Flowing(main, 0, stocktake.KIND)] if stocktaking(entry) else []
        rest += [_Flowing(main, 0, discover.KIND)] if discovering(entry) else []
    return near + rest


def _begin(state: dict[str, Any], main: str, number: int, kind: str) -> None:
    """選んだものを、起動できたとして計画の写しへ写す。"""
    if kind == operations.HAND:
        operations.settle_hand(state, main, number, operations.TAKEN)
    else:
        starts.settle_start(state, main, number, kind, None)


def _finish(repos: Mapping[str, dict[str, Any]], done: _Flowing) -> None:
    """流しているもの 1 つが終わった（`ndf run` ならマージされた）として、スロット・開いている PR・環境・渡す数を空ける。"""
    entry, number = repos[done.main], done.number
    if done.kind == operations.HAND:
        drop_row(entry, HANDED, number)
    elif done.kind == verify_cycle.KIND:
        entry[VERIFY]["runs"] = [r for r in entry[VERIFY]["runs"] if r["issue"] != number]
    elif done.kind == stocktake.KIND:
        entry[STOCKTAKE_RUN] = None
    elif done.kind == discover.KIND:
        entry[DISCOVER_RUN] = None
    else:
        for key in ("running", CI_WAITING, SLOT_WANTED):
            drop_number(entry, key, number)
        if (found := entry[open_pulls.KEY]) is not None:
            entry[open_pulls.KEY] = {**found, "pulls": [p for p in found["pulls"] if p["issue"] != number]}
