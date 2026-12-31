"""`ndf supervisor` が判断を回す起点（#5880）。

前に判断した時点のデフォルトブランチのコミットから、次のどれかを超えたら回す。値は NDF が内部で決める（`contracts/domains/release-bounds.json`。仮の値）。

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
# 前の判断のときに無かった Issue が、流してよい範囲に入った出来事の始め（#6508）
NEW_IN_SCOPE = "流してよい範囲に新しい Issue"
_ELAPSED = "経過"
# 前に判断した時点（`last`）に残す、AI を呼ばずに済ませた最後の判断の時刻と、そのときまでの変更の量・マージした PR の数（#7501）
CHECKED = "checked"


class Measured(NamedTuple):
    """前に判断した時点から測った値。`commit` は今のデフォルトブランチの先頭、`version` はそこから届く最も新しいバージョン（タグ）。"""

    commit: str
    lines: int
    merged: int
    version: Optional[str] = None


def event_reason(event: str) -> str:
    """出来事 `event` を、判断を回す理由の文にする。"""
    return f"出来事: {event}"


def only_queue(reasons: Sequence[str]) -> bool:
    """判断を回す理由が、キューが空いた・新しい Issue が入った・時間が経ったことだけか（変更・止まり・要望などが無いか）。"""
    return all(r.startswith((event_reason(QUEUE_FREED), event_reason(NEW_IN_SCOPE), _ELAPSED)) for r in reasons)


def judge_reasons(
    measured: Measured,
    last: Optional[Mapping[str, Any]],
    now: datetime,
    limits: Mapping[str, Any],
    events: Sequence[str] = (),
) -> list[str]:
    """判断を回す理由。回さなければ空。`last` は前に判断した時点（`commit`・`at`）で、無ければ初めての判断。

    前に判断した後に AI を呼ばずに済ませた判断（`CHECKED`）があれば、起点はそこから数える（同じ理由で周ごとに回さない。#7501）。"""
    if last is None:
        return ["初めての判断"]
    reasons = [event_reason(e) for e in events]
    done = last[CHECKED] if CHECKED in last else {"at": last["at"], "lines": 0, "merged": 0}
    if measured.lines - done["lines"] >= limits["changed_lines"]:
        reasons.append(f"変更の量 {measured.lines} 行（起点 {limits['changed_lines']} 行）")
    if measured.merged - done["merged"] >= limits["merged_pulls"]:
        reasons.append(f"マージした PR {measured.merged} 本（起点 {limits['merged_pulls']} 本）")
    hours = (now - datetime.fromisoformat(done["at"])).total_seconds() / 3600
    if hours >= limits["elapsed_hours"]:
        reasons.append(f"{_ELAPSED} {hours:.1f} 時間（起点 {limits['elapsed_hours']} 時間）")
    return reasons


def judge_due(last: Optional[Mapping[str, Any]], now: datetime, gap: float) -> bool:
    """前の判断から判断の最短の間隔 `gap`（秒）が経ったか。初めての判断なら真（#6185）。"""
    return last is None or (now - datetime.fromisoformat(last["at"])).total_seconds() >= gap
