"""行を始めるレーンの起動の前に、ディスクの空きを確かめる（#5008）。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from ndf.core import disk_space, durable_locks, places
from ndf.progress.lane import machine


def wait(spec: dict[str, Any], lane_name: str, log: Callable[[str], None]) -> dict[str, Any] | None:
    """下限を下回れば待たせた結果、設定の誤りなら止める結果、起動してよければ None。
    空きを読めないディレクトリは `log` で残し、確かめずに進める。"""
    cwd = Path(spec["cwd"])
    try:
        checked = disk_space.check([places.resolve("worktrees", cwd), _db_dir(spec["url"])], cwd)
    except disk_space.FloorInvalid as exc:
        return {"ok": False, "final": True, "detail": str(exc)}
    except places.PlaceError as exc:
        log(f"ndf lanes: ディスクの空きを確かめる保存先を求められない（{exc}）。確かめずにレーン {lane_name} を起動する\n")
        return None
    for path, why in checked.unreadable:
        log(f"ndf lanes: ディスクの空きを読めない（{path}: {why}）。確かめずにレーン {lane_name} を起動する\n")
    if checked.low:
        return machine.disk_waiting(checked.low, disk_space.low_summary(checked.low, f"レーン {lane_name} の起動を待つ"))
    return None


def _db_dir(url: str) -> Path | None:
    """計画が開く DB（記録済みの `spec["url"]`）の実ファイルの親。今の環境変数から選び直さない。
    SQLite でない URL と接続が断る URL は None（後者は DB に書く前に接続が止める）。"""
    try:
        found = durable_locks.sqlite_file(url)
    except durable_locks.UrlRefused:  # noqa: NDF401 利用者の入力: 接続が同じ URL を DB に書く前に断るので、空きを確かめる先が無い
        return None
    return None if found is None else found.parent
