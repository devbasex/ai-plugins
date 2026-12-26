"""`ndf supervisor` の巡回が負債を測る時期と結果（#6685）。バージョンを出さないリポジトリでも、版上げの測りと同じ物差しで負債を測る。

周ごとに次のすべてに当たるとき、測りの子プロセス（`ndf supervisor --debt`。`debt_run`）を 1 本起動する。AI を呼ばないので、同時に流す数には数えない。

| 条件 | 中身 | 設定のキー |
| --- | --- | --- |
| 契機 | 前に測ってから（測りの記録 `debt.RECORD`。版上げの測りも書く）ベースブランチへマージした PR が決めた本数に達したか、決めた日数がたった。記録が無ければ測る（起点を決める）。0 はその契機で測らない | `queue.debt_merged_pulls`・`queue.debt_days`。書かなければフェーズごとの既定（`queue.debt-patrol` の `phases`） |
| コードが変わった | 前に測ったコミットから今の先頭までに、測る範囲（`debt` の `paths`・`exclude`）の差分の行がある。無ければ測らず、記録の時刻だけを今にする | — |
| 重ねない | このリポジトリで測りを流していない | — |
| サブリポジトリでない | サブリポジトリでは自動で測らない（#7103）。メインリポジトリの設定で決まるサブリポジトリは、その設定に従う（下） | `queue.sub_repository`・`queue.sub_patrols` |

メインリポジトリの設定（`sub_patrols`）で決まるサブリポジトリでは、選んだものだけを、その設定の頻度で測る。前の測りの時刻とコミットはほかの計画と
共有し（`World.share_debt`）、始めるときに共有の記録を書けた計画だけが測る（#7270）。

同じ子プロセスで、リポジトリの全体も測る（`debt_audit`。#6153）。契機は `queue.debt_audit_days` の間隔（0 は測らない）か、待っていた負債の Issue が
閉じたことで、コードの差分とマージの数を見ない。増えの測りの契機と重なれば、全体の測りを先に流す。

終わった回が起票か追記した Issue は、課題発見が起票した Issue と同じく流してよい範囲へ入れ（`filed`）、差分の棚卸しに順位を付けさせ、判断へ出来事として渡す。
判断がその Issue を待機に入れ、待機では先頭の組で流す（`debt_first`。#7254）。
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from ndf.domains.queue import debt_run, events
from ndf.domains.queue.filed import filed_number, note_filed
from ndf.domains.queue.patrol_rules import finish_shared, patrol_rule
from ndf.domains.queue.shape import DISCOVER_RANKS
from ndf.domains.queue.sub_patrols import AUDIT_DAYS, DAYS, DEBT, MERGED
from ndf.domains.run import record

if TYPE_CHECKING:
    from ndf.domains.queue.patrol_record import Record
    from ndf.domains.queue.sub_patrols import Patrol
    from ndf.domains.queue.world import World
    from ndf.domains.run.debt_audit import Ledger

# 起動の種類（計画の履歴の処理の種類も同じ語）
KIND = debt_run.KEY
# 計画のリポジトリの、流している測り（起動した時刻と契機）と最後に終わった回の項目
DEBT_RUN, DEBT_LAST = "debt_run", "debt_last"
# 全体の測りの、最後に終わった回の項目と、流している測りの項目が全体の測りであることのキー
AUDIT_LAST, AUDIT = "debt_audit_last", debt_run.AUDIT
# 記録が無い（まだ測っていない）ときの契機の文
FIRST = "まだ測っていない"
FIRST_AUDIT = "全体をまだ測っていない"
DAY = 24 * 3600
# 全体の測りの、ほかの計画と共有する記録の名前（増えの測りの記録は `DEBT`）
SHARED_AUDIT = "debt-audit"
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


def audit_trigger(
    days: float,
    ledger: Optional[Ledger],
    last: Optional[Mapping[str, Any]],
    ended: Callable[[int], bool],
    now: datetime,
    shared: Optional[Record] = None,
) -> Optional[str]:
    """全体を測る契機の文。測らなければ None。`last` は最後の回、`ended` は待っている Issue が閉じたかを読む口、`shared` はほかの計画と共有する記録。"""
    if days <= 0:
        return None
    since = _counted_from(None if ledger is None else {"at": ledger.at}, last, shared)
    if since is None:
        return FIRST_AUDIT
    if (now - datetime.fromisoformat(since)).total_seconds() >= days * DAY:
        return f"全体を前に測ってから {days:g} 日"
    if ledger is None or ledger.issue is None or since != ledger.at:  # 落ちた回の後は、周ごとに起動し直さず次の間隔まで待つ
        return None
    return "負債の Issue が終わった" if ended(ledger.issue) else None


def _counted_from(
    measured: Optional[Mapping[str, Any]], last: Optional[Mapping[str, Any]], shared: Optional[Record] = None
) -> Optional[str]:
    """契機を数え始める時刻: 前に測った時刻と、最後の回が失敗ならその時刻と、ほかの計画と共有する記録 `shared` の時刻の新しいほう。失敗した測りを周ごとに起動し直さず、次の契機まで待つ。"""
    stamps = [str(measured["at"])] if measured is not None else []
    if last is not None and last["error"] is not None:
        stamps.append(str(last["at"]))
    if shared is not None:
        stamps.append(shared.at)
    return max(stamps, key=datetime.fromisoformat, default=None)


def observe_debt(world: World, state: dict[str, Any], main: str, entry: dict[str, Any], paused: bool = False) -> list[str]:
    """終わった測りの結果を読み、起票か追記した Issue を範囲へ入れる番号に残す。流していなければ、契機に当たれば起動する（中断の間 `paused` は起動しない）。判断へ渡す出来事を返す。"""
    if entry.get(DEBT_RUN) is not None:
        return [] if world.debt_running(main) else _settle_ended(world, state, main, entry)
    if entry["leaving"]:
        return []
    try:
        rule = patrol_rule(world, state, main, entry, DEBT)
        world.note_debt_rule(main, None if rule is None else rule.runs)  # 版上げの後の測定も同じ決まりに従う（#7270）
        if not paused:
            _launch_if_due(world, main, entry, rule)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git・GitHub のどの失敗でも、計画は止めずに次の周で決め直す
        print(f"{main} の負債を測るかを決められない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    return []


def _settle_ended(world: World, state: dict[str, Any], main: str, entry: dict[str, Any]) -> list[str]:
    got = world.debt_result(main)
    finish_shared(world, main, SHARED_AUDIT if AUDIT in entry[DEBT_RUN] else DEBT, got["head"])
    audited = AUDIT in entry[DEBT_RUN]
    entry[DEBT_RUN] = None
    entry[AUDIT_LAST if audited else DEBT_LAST] = {"at": record.now(), **got}
    if got["error"] is not None:
        events.add_event(state, events.STUCK, main, KIND, str(got["error"]))
        return []
    note_filed(entry, got["filed"], patrol=DEBT)  # 周の終わりに流してよい範囲へ入れる（#6683）
    numbers = [n for n in map(filed_number, got["filed"]) if n is not None]
    entry[DISCOVER_RANKS] = sorted({*entry[DISCOVER_RANKS], *numbers})  # 課題発見と同じ差分の棚卸しに順位を付けさせる
    if not got["filed"]:
        return []
    return [
        f"負債の{'全体' if audited else '巡回'}の測りが上限を超え、{'・'.join(got['filed'])} に載せた（待機に入れる。並びは ndf supervisor が先頭の組にする）"
    ]


def _launch_if_due(world: World, main: str, entry: dict[str, Any], rule: Optional[Patrol]) -> None:
    """契機に当たれば測りを起動する。`rule` はメインリポジトリの設定で決まる決まりで、あればほかの計画と時期を共有する（#7270）。"""
    if world.is_sub_repository(main) if rule is None else not rule.runs:  # サブリポジトリでは自動で測らない（#7103）
        return
    timing = world.debt_timing(main) if rule is None else _timing_from(rule.frequency)
    if not _launch_audit(world, main, entry, timing.audit_days, rule is not None):
        _launch_growth(world, main, entry, timing, rule is not None)


def _timing_from(frequency: Mapping[str, float]) -> Timing:
    return Timing(int(frequency[MERGED]), frequency[DAYS], frequency[AUDIT_DAYS])


def _launch_audit(world: World, main: str, entry: dict[str, Any], days: float, sharing: bool) -> bool:
    """契機に当たれば全体の測りを起動する。当たったか（ほかの計画が先に始めたときも真）。"""
    if days <= 0:
        return False
    shared = world.patrol_record(main, SHARED_AUDIT) if sharing else None
    ledger, now = world.debt_audit_record(main), datetime.now(timezone.utc)
    why = audit_trigger(days, ledger, entry.get(AUDIT_LAST), lambda n: world.debt_issue_ended(main, n), now, shared)
    if why is None:
        return False
    if not sharing or world.begin_patrol(main, SHARED_AUDIT, shared):
        world.debt_audit(main, why)
        entry[DEBT_RUN] = {"at": record.now(), "trigger": why, AUDIT: True}
    return True


def _launch_growth(world: World, main: str, entry: dict[str, Any], timing: Timing, sharing: bool) -> None:
    """契機に当たれば増えの測りを起動する。"""
    shared = world.share_debt(main, DEBT) if sharing else None
    measured = world.debt_record(main)
    since = _counted_from(measured, entry.get(DEBT_LAST), shared)
    trigger = due_trigger(timing, since, lambda at: world.debt_merged(main, at), datetime.now(timezone.utc))
    if trigger is None:
        return
    if measured is not None and world.debt_lines(main, str(measured["commit"])) == 0:
        world.touch_debt_record(main)  # コードが変わらない間は測らず、次の契機を今から数える
        return
    if not sharing or world.begin_patrol(main, DEBT, shared):
        world.debt_patrol(main, trigger)
        entry[DEBT_RUN] = {"at": record.now(), "trigger": trigger}
