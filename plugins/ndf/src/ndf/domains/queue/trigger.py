"""`ndf supervisor` が判断を回す起点（#5880）。

前に判断した時点のデフォルトブランチのコミットから、次のどれかを超えたら回す。値は `.ndf/release.json` の `queue`（既定は仮の値）。

| 起点 | 測り方 |
| --- | --- |
| 変更の量 | `git diff --numstat` の追加と削除の和（範囲は `debt` の `paths`・`exclude`。`domains.run.debt.changed_lines`） |
| マージした PR の数 | デフォルトブランチへ入った PR |
| 経過の時間 | 前に判断した時刻から |
| 出来事 | Issue が止まった・人の要望が来た・キューが空いた・キューが空のときに流してよい範囲に新しい Issue が入った（#6508）（値を待たずに、判断の最短の間隔の後） |

`ndf run` の 1 回の実行は揺らぎが大きいので、起点と基準はデフォルトブランチの変更の量で測る。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, NamedTuple, Optional


# キューが空いた出来事（流していた実行が終わり、待機中の Issue も無い）
QUEUE_FREED = "キューが空いた"


class Measured(NamedTuple):
    """前に判断した時点から測った値。`commit` は今のデフォルトブランチの先頭、`version` はそこから届く最も新しいバージョン（タグ）。"""

    commit: str
    lines: int
    merged: int
    version: Optional[str] = None


def event_reason(event: str) -> str:
    """出来事 `event` を、判断を回す理由の文にする。"""
    return f"出来事: {event}"


def judge_reasons(
    measured: Measured,
    last: Optional[Mapping[str, Any]],
    now: datetime,
    limits: Mapping[str, Any],
    events: Sequence[str] = (),
) -> list[str]:
    """判断を回す理由。回さなければ空。`last` は前に判断した時点（`commit`・`at`）で、無ければ初めての判断。"""
    if last is None:
        return ["初めての判断"]
    reasons = [event_reason(e) for e in events]
    if measured.lines >= limits["changed_lines"]:
        reasons.append(f"変更の量 {measured.lines} 行（起点 {limits['changed_lines']} 行）")
    if measured.merged >= limits["merged_pulls"]:
        reasons.append(f"マージした PR {measured.merged} 本（起点 {limits['merged_pulls']} 本）")
    hours = (now - datetime.fromisoformat(last["at"])).total_seconds() / 3600
    if hours >= limits["elapsed_hours"]:
        reasons.append(f"経過 {hours:.1f} 時間（起点 {limits['elapsed_hours']} 時間）")
    return reasons


def judge_due(last: Optional[Mapping[str, Any]], now: datetime, gap: float) -> bool:
    """前の判断から判断の最短の間隔 `gap`（秒）が経ったか。初めての判断なら真（#6185）。"""
    return last is None or (now - datetime.fromisoformat(last["at"])).total_seconds() >= gap
