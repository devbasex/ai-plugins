"""`ndf supervisor` の巡回が負債を測る時期と結果（#6685）。バージョンを出さないリポジトリでも、版上げの測りと同じ物差しで負債を測る。

周ごとに次のすべてに当たるとき、測りの子プロセス（`ndf supervisor --debt`。`debt_run`）を 1 本起動する。AI を呼ばないので、同時に流す数には数えない。

| 条件 | 中身 | 設定のキー |
| --- | --- | --- |
| 契機 | 前に測ってから（測りの記録 `debt.RECORD`。版上げの測りも書く）ベースブランチへマージした PR が決めた本数に達したか、決めた日数がたった。記録が無ければ測る（起点を決める）。0 はその契機で測らない | `queue.debt_merged_pulls`・`queue.debt_days`。書かなければフェーズごとの既定（`queue.debt-patrol` の `phases`） |
| コードが変わった | 前に測ったコミットから今の先頭までに、測る範囲（`debt` の `paths`・`exclude`）の差分の行がある。無ければ測らず、記録の時刻だけを今にする | — |
| 重ねない | このリポジトリで測りを流していない | — |
| サブリポジトリでない | サブリポジトリでは自動で測らない（#7103） | `queue.sub_repository` |

終わった回が起票か追記した Issue は、課題発見が起票した Issue と同じく流してよい範囲へ入れ（`filed`）、差分の棚卸しに順位を付けさせ、判断へ出来事として渡す。
判断はほかの Issue と同じく、その Issue を待機へ入れるかを決める。
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from ndf.domains.queue import debt_run, events
from ndf.domains.queue.filed import filed_number, note_filed
from ndf.domains.queue.shape import DISCOVER_RANKS
from ndf.domains.run import record

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 起動の種類（計画の履歴の処理の種類も同じ語）
KIND = debt_run.KEY
# 計画のリポジトリの、流している測り（起動した時刻と契機）と最後に終わった回の項目
DEBT_RUN, DEBT_LAST = "debt_run", "debt_last"
# 記録が無い（まだ測っていない）ときの契機の文
FIRST = "まだ測っていない"
DAY = 24 * 3600
# 契機の設定（`ndf supervisor --debt` の側が持つ。計画の外の口からも読む）
Timing, timing_of = debt_run.Timing, debt_run.patrol_timing


def due_trigger(timing: Timing, since: Optional[str], merged: Callable[[str], int], now: datetime) -> Optional[str]:
    """測る契機の文。測らなければ None。`since` は契機を数え始める時刻（`_counted_from`）、`merged` は時刻の後にベースブランチへマージした PR の数を読む口
    （本数の契機を見るときだけ呼ぶ）。"""
    if timing.merged_pulls <= 0 and timing.days <= 0:
        return None
    if since is None:
        return FIRST
    passed = (now - datetime.fromisoformat(since)).total_seconds()
    if timing.days > 0 and passed >= timing.days * DAY:
        return f"前に測ってから {timing.days:g} 日"
    if timing.merged_pulls > 0 and (count := merged(since)) >= timing.merged_pulls:
        return f"マージ {count} 本"
    return None


def _counted_from(measured: Optional[Mapping[str, Any]], last: Optional[Mapping[str, Any]]) -> Optional[str]:
    """契機を数え始める時刻: 前に測った時刻と、最後の回が失敗ならその時刻の新しいほう。失敗した測りを周ごとに起動し直さず、次の契機まで待つ。"""
    stamps = [str(measured["at"])] if measured is not None else []
    if last is not None and last["error"] is not None:
        stamps.append(str(last["at"]))
    return max(stamps, key=datetime.fromisoformat, default=None)


def observe_debt(world: World, state: dict[str, Any], main: str, entry: dict[str, Any], paused: bool = False) -> list[str]:
    """終わった測りの結果を読み、起票か追記した Issue を範囲へ入れる番号に残す。流していなければ、契機に当たれば起動する（中断の間 `paused` は起動しない）。判断へ渡す出来事を返す。"""
    if entry.get(DEBT_RUN) is not None:
        return [] if world.debt_running(main) else _settle_ended(world, state, main, entry)
    if entry["leaving"] or paused:
        return []
    try:
        _launch_if_due(world, main, entry)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git・GitHub のどの失敗でも、計画は止めずに次の周で決め直す
        print(f"{main} の負債を測るかを決められない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    return []


def _settle_ended(world: World, state: dict[str, Any], main: str, entry: dict[str, Any]) -> list[str]:
    got = world.debt_result(main)
    entry[DEBT_RUN] = None
    entry[DEBT_LAST] = {"at": record.now(), **got}
    if got["error"] is not None:
        events.add_event(state, events.STUCK, main, KIND, str(got["error"]))
        return []
    note_filed(entry, got["filed"])  # 周の終わりに流してよい範囲へ入れる（#6683）
    numbers = [n for n in map(filed_number, got["filed"]) if n is not None]
    entry[DISCOVER_RANKS] = sorted({*entry[DISCOVER_RANKS], *numbers})  # 課題発見と同じ差分の棚卸しに順位を付けさせる
    if not got["filed"]:
        return []
    return [f"負債の巡回の測りが上限を超え、{'・'.join(got['filed'])} に載せた（ほかの Issue と同じく、待機へ入れるかを決める）"]


def _launch_if_due(world: World, main: str, entry: dict[str, Any]) -> None:
    if world.is_sub_repository(main):  # サブリポジトリでは自動で測らない（#7103）
        return
    measured = world.debt_record(main)
    since = _counted_from(measured, entry.get(DEBT_LAST))
    trigger = due_trigger(world.debt_timing(main), since, lambda at: world.debt_merged(main, at), datetime.now(timezone.utc))
    if trigger is None:
        return
    if measured is not None and world.debt_lines(main, str(measured["commit"])) == 0:
        world.touch_debt_record(main)  # コードが変わらない間は測らず、次の契機を今から数える
        return
    world.debt_patrol(main, trigger)
    entry[DEBT_RUN] = {"at": record.now(), "trigger": trigger}
