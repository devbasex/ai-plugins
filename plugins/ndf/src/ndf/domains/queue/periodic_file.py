"""`ndf supervisor` が計画のリポジトリを決まった間隔で見て、必要なら Issue を 1 件起票する見回りの、共通の進め方。

衝突しやすい文書の切り替え（`doc_split`。#6837）と、NDF の新しいバージョンへの対応（`upgrade_issue`。#6855）が使う。どちらも計画のリポジトリの
項目に、最後に見た時刻（`at`）・見た結果の文（`said`）・載せたものごとの Issue の番号（`issues`）を残す。
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import Any, NamedTuple, Optional

from ndf.domains.queue.filed import note_filed
from ndf.domains.queue.shape import DISCOVER_RANKS
from ndf.domains.run import record


class Patrol(NamedTuple):
    """見回り 1 種類。`key` は計画のリポジトリの項目、`what` は失敗の文に書く、見るもの。"""

    key: str
    what: str


def _looked_lately(kept: Mapping[str, Any], every: float) -> bool:
    if kept["at"] is None:
        return False
    return (datetime.now(timezone.utc) - datetime.fromisoformat(kept["at"])).total_seconds() < every


def observe_and_file(
    patrol: Patrol,
    main: str,
    every: float,
    entry: dict[str, Any],
    paused: bool,
    file_if_needed: Callable[[dict[str, int]], tuple[str, Optional[int]]],
) -> Optional[int]:
    """前に見てから `every` 秒がたっていれば見て、起票した Issue の番号を返す（中断の間 `paused` と、計画から外す途中は見ない）。

    `file_if_needed` は、載せたものごとの Issue の番号を受け取って足し、見た結果の文と、作った Issue の番号（作らなければ None）を返す。"""
    kept = entry.get(patrol.key)  # 前のバージョンの計画は項目を持たない
    if kept is None:
        kept = {"at": None, "said": None, "issues": {}}
    if entry["leaving"] or paused or _looked_lately(kept, every):
        return None
    issues, number = dict(kept["issues"]), None
    try:
        said, number = file_if_needed(issues)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git・GitHub のどの失敗でも、計画は止めずに次の間隔で見直す
        said = f"{patrol.what}を見られない: {type(exc).__name__}: {exc}"
        print(f"{main} の{said}", file=sys.stderr, flush=True)
    entry[patrol.key] = {"at": record.now(), "said": said, "issues": issues}
    if number is not None:
        note_filed(entry, [number])  # 周の終わりに流してよい範囲へ入れる（#6683）
        entry[DISCOVER_RANKS] = sorted({*entry[DISCOVER_RANKS], number})  # 課題発見と同じ差分の棚卸しに順位を付けさせる
    return number
