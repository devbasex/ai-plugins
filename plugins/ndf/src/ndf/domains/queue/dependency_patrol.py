"""依存の巡回（#7705）: 計画の周から、依存の種類ごとの更新の担当を決め直し、CI で落ちた外部サービスの PR を計画へ渡す。AI は呼ばない。

`limits/queue.dependency-owner` の間隔ごとに 1 回、次を行う。設定 `queue.dependencies` が偽のリポジトリと、サブリポジトリでは何もしない。

- 担当と理由を決め（`dependency_owner`）、ほかの計画と共有する記録（`dependency_record`）と、計画の項目 `KEY` に残す
- 担当が外部サービスの種類の開いている PR のうち、CI が失敗で終わったものだけを `planned_pulls` へ足す。直すのは `ndf run <番号> --pull` である。
  CI の途中・成功・下書き・フォークの PR と、ほかの人が担当している PR は足さない
- 人がわざと外した種類は、受け持ちが無いことを人へ 1 回だけ知らせる（`left_out_notices`）。知らせた種類は共有の記録が持つので、ほかの
  計画も知らせない

新しいバージョンの検索・判断・起票はまだ無い。担当が `ndf supervisor` の種類には、そのことを状態に出す（`NOT_LOOKING`）。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Optional

from ndf.contracts import limits
from ndf.domains.queue import elapsed
from ndf.domains.queue.dependency_kinds import KEY, kind_label
from ndf.domains.queue.dependency_owner import EXCLUDED, OVERDUE, OWNER, SERVICE, SUPERVISOR, UNCOVERED, UNKNOWN
from ndf.domains.queue.dependency_services import POLICY
from ndf.domains.queue.open_pulls import PLANNED, planned
from ndf.domains.run import record

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

NOT_LOOKING = "ndf supervisor は、新しいバージョンをまだ探していない"
_NAMES = {SUPERVISOR: "ndf supervisor", EXCLUDED: "なし（人が外した）", UNKNOWN: "未定"}


def observe_dependencies(world: World, main: str, entry: dict[str, Any], paused: bool = False) -> None:
    """間隔がたっていれば担当を決め直し、CI で落ちた PR を計画へ足す。読めなければ前の担当のまま、理由を残して次の間隔で見直す。"""
    if entry["leaving"] or paused or entry["auth"]:
        return
    kept = entry.get(KEY)  # 前のバージョンの計画は項目を持たない
    try:
        if not world.watches_dependencies(main):
            entry[KEY] = None
            return
        if kept is not None and elapsed.looked_lately(kept, limits.value(POLICY, "interval")):
            return
        got = world.look_dependencies(main)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git・GitHub のどの失敗でも、計画は止めずに次の間隔で見直す
        why = f"{type(exc).__name__}: {exc}"
        print(f"{main} の依存の更新の担当を決められない: {why}", file=sys.stderr, flush=True)
        before = kept if kept is not None else {"owners": {}, "tell": []}
        entry[KEY] = {**before, "at": record.now(), "error": why}
        return
    entry[KEY] = {"at": record.now(), "owners": got.owners, "tell": got.tell, "error": got.error}
    entry[PLANNED] = [*entry[PLANNED], *(row for row in got.failed if row["pr"] not in planned(entry))]


def left_out_notices(main: str, entry: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """人が外部サービスの対象から外した種類の知らせ（キー・種類・本文）。"""
    kept = entry.get(KEY)
    if kept is None:
        return []
    said = "外部サービスも ndf supervisor も上げないので、新しいバージョンは人が見る"
    return [
        (f"{main}|dependency|{kind}", kind, f"{kind_label(kind)} の依存の更新は、担当が無い。{kept['owners'][kind]['reason']}。{said}")
        for kind in kept["tell"]
    ]


def _status_row(kind: str, row: Mapping[str, Any]) -> dict[str, Any]:
    ours = row[OWNER] == SUPERVISOR or bool(row[UNCOVERED])
    return {"kind": kind, "label": kind_label(kind), **row, "note": NOT_LOOKING if ours or row[OVERDUE] else None}


def dependencies_status(entry: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """`--status` に出す、最後に見た時刻・読めない理由・種類ごとの担当と理由。まだ見ていないか、見ないリポジトリなら None。"""
    kept = entry.get(KEY)
    if kept is None:
        return None
    return {"at": kept["at"], "error": kept["error"], "kinds": [_status_row(kind, row) for kind, row in kept["owners"].items()]}


def _row_text(row: Mapping[str, Any]) -> str:
    owner = row["service"] if row[OWNER] == SERVICE else _NAMES[row[OWNER]]
    left = [f"{'・'.join(row[UNCOVERED])} は ndf supervisor"] if row[UNCOVERED] else []
    return f"{row['label']} は{owner}（{'。'.join([row['reason'], *left, *([row['note']] if row['note'] else [])])}）"


def dependencies_text(found: Mapping[str, Any]) -> str:
    """`dependencies_status` の値を、人が読む 1 文にする。"""
    said = "、".join(_row_text(row) for row in found["kinds"]) or "依存を書いたファイルが無い"
    return said if found["error"] is None else f"{said}。読めないか書けないものがある: {found['error']}"
