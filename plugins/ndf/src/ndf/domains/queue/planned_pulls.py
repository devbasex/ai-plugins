"""`ndf supervisor` が計画で流す、人か bot が出した開いている PR（#7119）。

流すと決めた PR は、計画のリポジトリの項目 `planned_pulls` に `{"pr": 番号, "why": 理由}` の行で残る。行を足すのは棚卸し
だけである（`plan_settled`。#7121）。空なら何も読まず、計画を変えない。周ごとに次を行う。

- まだ流していない PR をキューへ行の順に足す。キューの中の順は、Issue と同じく判断と `ndf supervisor --order` で決まる
- マージされたか閉じられた PR を、項目・キュー・止まりから外す

キューの PR は Issue と同じスロットと順で `ndf run <PR の番号> --pull` として起動し、止まり・承認待ち・回答も Issue と同じ項目で扱う。
もう開いている PR なので、開いている PR の上限（`open_pulls`）では待たせない。流すと決めた後なので、流してよい範囲（`scope`）でも外さない。
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from ndf.domains.queue import filed, stocktake_pulls
from ndf.domains.queue.open_pulls import PLANNED, planned
from ndf.domains.queue.shape import ANSWERS, APPROVALS, drop_number, drop_row, escalated_rows, held_here, repeated_issues
from ndf.domains.queue.sub_patrols import STOCKTAKE

if TYPE_CHECKING:
    from ndf.domains.queue.world import World


def plan_settled(entry: dict[str, Any], rows: Iterable[Mapping[str, Any]]) -> None:
    """棚卸しが扱いを反映した PR の行 `rows` から、進める PR と、作った Issue を計画へ入れる。もう入っている PR は重ねない。

    PR は次に `observe_pulls` がキューへ足し、Issue は流してよい範囲へ入れて（`filed`）、キューへ入れるかを判断に任せる。"""
    for row in stocktake_pulls.handed(rows):
        if row["action"] == stocktake_pulls.FILE:
            filed.note_filed(entry, [row["issue"]], patrol=STOCKTAKE)
        elif row["pr"] not in planned(entry):
            entry[PLANNED] = [*entry[PLANNED], {"pr": row["pr"], "why": row["reason"]}]


def observe_pulls(world: World, main: str, entry: dict[str, Any]) -> None:
    """流すと決めた PR をキューへ足し、済んだ PR を計画から外す。PR を読めなければ、その PR は前の値のまま次の周で読み直す。"""
    if not planned(entry) or entry["leaving"]:
        return
    active = {*entry["running"], *(row["issue"] for key in (APPROVALS, ANSWERS) for row in entry[key])}
    for number in [row["pr"] for row in entry[PLANNED] if row["pr"] not in active]:
        try:
            is_open = world.pull_open(main, number)
        except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、計画は止めずに次の周で読み直す
            print(f"計画で流す PR #{number} の状態を読めない: {exc}", file=sys.stderr, flush=True)
            continue
        if not is_open:
            entry[PLANNED] = [row for row in entry[PLANNED] if row["pr"] != number]
            drop_number(entry, "queue", number)
            drop_row(entry, "stuck", number)
        elif number not in {*held_here(entry), *repeated_issues(entry), *(row["issue"] for row in escalated_rows(entry))}:
            entry["queue"].append(number)
