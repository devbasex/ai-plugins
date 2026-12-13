"""計画を進める耐久ワークフローの、ディスクの空きの確認と `disk_low` のリクエストの閉じ（#5008）。

行を始めるレーンの起動の前に、worktree の保存先とステートマシンの DB の保存先の空きを確かめる。下回れば起動せずに待たせ
（`machine.disk_waiting`。判断が `disk_low` で知らせる）、下限の設定が正しくなければ打ち直しても同じ失敗（`final`）にする。
読めなければ `run.log` に残して起動する。続きの起動と止める手は確かめない（走っている作業を止めない）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ndf.core import disk_space, places
from ndf.progress import lane
from ndf.progress import plan as table
from ndf.progress.lane import machine
from ndf.progress.plan.run_acts import DISK_LOW
from ndf.progress.plan.run_state import WATCHED_STATES

CLOSE_REASON = "ディスクの空きが下限以上に戻った"


def disk_wait(spec: dict[str, Any], lane_name: str) -> tuple[Optional[dict[str, Any]], list[str]]:
    """行を始める起動の前に空きを確かめる。待たせるか止めるならその結果、起動してよければ None と、`run.log` に残す行の並び。"""
    cwd = Path(spec["cwd"])
    try:
        dirs = [places.resolve("worktrees", cwd), disk_space.store_dir(cwd, {disk_space.DB_ENV: spec["url"]})]
        checked = disk_space.check(dirs, cwd)
    except disk_space.FloorInvalid as exc:
        return {
            "ok": False,
            "final": True,
            "detail": f"ディスクの空きの下限の設定が正しくないので、レーン {lane_name} を起動しない: {exc}",
        }, []
    except places.PlaceError as exc:
        return None, [f"ndf lanes: ディスクの空きを確かめる場所を求められない（{exc}）。確かめずにレーン {lane_name} を起動する"]
    logs = [f"ndf lanes: {line}（レーン {lane_name}）" for line in disk_space.unreadable_lines(checked)]
    if checked.low:
        return machine.disk_waiting(checked.low, disk_space.summary(checked.low, f"レーン {lane_name} の起動を待つ")), logs
    return None, logs


def write_close_disk(conn: Any, plan_id: str, actor: str) -> Optional[bool]:
    """開いている `disk_low` のリクエストをすべて閉じる。計画が動いていない（区切りで止めた計画を除く）・開いていなければ None。"""
    view, _ = lane.read_plan(conn, plan_id)
    if view.state not in WATCHED_STATES:
        return None
    found = [r.key for r in view.open_requests() if r.body.get("kind") == DISK_LOW]
    for key in found:
        table.close_request(conn, plan_id, key, CLOSE_REASON, actor)
    return True if found else None
