"""計画の状態（`ndf supervisor --status`）に出す、サブリポジトリごとの巡回の種類・頻度・次の時期（#7272）。

メインリポジトリの設定（`sub_patrols`）で決まるサブリポジトリだけを、周の終わりに計画の項目 `KEY` へ写す。設定で決めないリポジトリは
None で、一覧を出さない。前回の時期は、ほかの計画と共有する記録（`patrol_record`）と手元の記録から、巡回を始める側（`discover`・`debt_patrol`・`watch_health`・`stocktake`・`doc_patrol`・`dependency_patrol`）と
同じ数え方で読む。

`KEY` の値は `patrols`（動かす種類ごとの行）と `error`（決まりか共有の記録を読めない理由。読めれば None）で、行は次の項目を持つ。

| 項目 | 中身 |
| --- | --- |
| `kind`・`label` | 巡回の種類（設定に書く語）と、人が読む名前 |
| `triggers` | 巡回を始める契機ごとの頻度と次の時期。どれか 1 つに当たれば始まる |
| `note` | 契機のほかに時期を左右すること、または時期を読めない理由。無ければ None |

契機 1 つは、`trigger`（設定の頻度の項目。リリースなら `on_release`、自分の間隔を持つ見るものなら ID）・`every`（頻度の値。数え方は設定と同じ）・
`at`（時間で決まる次の日時。UTC）・`left`（量で決まる次の巡回までの残り）・`text`（人が読む文）を持ち、`at` と `left` は片方だけが値を持つ。
"""

from __future__ import annotations

import math
import sys
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from ndf.domains.queue import debt_patrol, doc_patrol, stocktake, watch_health
from ndf.domains.queue.health import KEY as HEALTH_KEY
from ndf.domains.queue.health import LOOKED
from ndf.domains.queue.patrol_rules import patrol_rule
from ndf.domains.queue.shape import STOCKTAKE_SINCE
from ndf.domains.queue.sub_patrols import (
    AUDIT_DAYS,
    BELOW,
    DAYS,
    DEBT,
    DEPENDENCIES,
    DISCOVER,
    DOCS,
    HEALTH,
    INTERVAL,
    KINDS,
    LABELS,
    LINES,
    MERGED,
    PROPOSALS,
    STOCKTAKE,
)

if TYPE_CHECKING:
    from ndf.domains.queue.patrol_record import Record
    from ndf.domains.queue.world import World

# 計画のリポジトリの項目（`--status` の metrics の repos の項目も同じ名前）
KEY = "sub_patrols"
# バージョンが出るたびに始める契機
RELEASE = "on_release"
DAY = 24 * 3600
# 秒を人が読む数え方（大きい順）
_UNITS = ((DAY, "日"), (3600, "時間"), (60, "分"), (1, "秒"))


class _Asked(NamedTuple):
    """時期を求めるリポジトリ 1 つ。`frequency` は種類の頻度、`records` はほかの計画と共有する記録（名前 → 記録）。"""

    world: World
    main: str
    entry: Mapping[str, Any]
    frequency: Mapping[str, float]
    records: Mapping[str, Record]
    now: datetime

    def shared_at(self, kind: str) -> Optional[str]:
        return self.records[kind].at if kind in self.records else None


# 契機の並びと、行の `note`
_Times = tuple[list[dict[str, Any]], Optional[str]]


def _newest(*stamps: Optional[str]) -> Optional[datetime]:
    return max((datetime.fromisoformat(s) for s in stamps if s), default=None)


def _minute_text(at: datetime) -> str:
    return at.astimezone().isoformat(timespec="minutes")


def _by_time(asked: _Asked, trigger: str, seconds: float, last: Optional[datetime], what: str = "") -> dict[str, Any]:
    """時間で決まる契機。`last` は数え始める時刻で、まだ巡回していなければ None（次の時期は今）。"""
    at = asked.now if last is None else last + timedelta(seconds=seconds)
    size, unit = next((u for u in _UNITS if seconds >= u[0]), _UNITS[-1])
    when = "時期が来ている" if at <= asked.now else f"次は {_minute_text(at)}"
    every = seconds / DAY if trigger in (DAYS, AUDIT_DAYS) else seconds
    stamp = at.astimezone(timezone.utc).isoformat(timespec="seconds")
    return {"trigger": trigger, "every": every, "at": stamp, "left": None, "text": f"{what}{seconds / size:g} {unit}ごと（{when}）"}


def _by_amount(trigger: str, every: float, done: float, what: str, unit: str) -> dict[str, Any]:
    """量で決まる契機。`done` は前回の巡回からの量。"""
    left = max(math.ceil(every - done), 0)
    when = f"あと {left} {unit}" if left else "時期が来ている"
    amount = "" if trigger == RELEASE else f" {every:g} {unit}"
    return {"trigger": trigger, "every": every, "at": None, "left": left, "text": f"{what}{amount}ごと（{when}）"}


def _discover_times(asked: _Asked) -> _Times:
    last = _newest(asked.shared_at(DISCOVER), asked.world.discover_record(asked.main)["at"])
    below = asked.frequency[BELOW] if BELOW in asked.frequency else 0  # `same_as_main` のときだけある
    note = f"着手できる待機の Issue が {below:g} 件を下回ったときにも始まる" if below > 0 else None
    return [_by_time(asked, INTERVAL, asked.frequency[INTERVAL], last)], note


def _debt_times(asked: _Asked) -> _Times:
    world, main, entry, records = asked.world, asked.main, asked.entry, asked.records
    timing = debt_patrol.timing_from(asked.frequency)
    since = debt_patrol.counted_from(world.debt_record(main), entry.get(debt_patrol.DEBT_LAST), records.get(DEBT))
    found = []
    if timing.merged_pulls > 0:
        merged = timing.merged_pulls if since is None else world.debt_merged(main, since)
        found.append(_by_amount(MERGED, timing.merged_pulls, merged, "マージ", "本"))
    if timing.days > 0:
        found.append(_by_time(asked, DAYS, timing.days * DAY, _newest(since)))
    if timing.audit_days > 0:
        ledger = world.debt_audit_record(main)
        measured = None if ledger is None else {"at": ledger.at}
        audited = debt_patrol.counted_from(measured, entry.get(debt_patrol.AUDIT_LAST), records.get(debt_patrol.SHARED_AUDIT))
        found.append(_by_time(asked, AUDIT_DAYS, timing.audit_days * DAY, _newest(audited), "全体は "))
    return found, None


def _health_times(asked: _Asked) -> _Times:
    kept = asked.entry.get(HEALTH_KEY)
    looked = {} if kept is None else kept[LOOKED]
    found = []
    for group in watch_health.record_groups(asked.world.health_intervals(asked.main), asked.frequency):
        # まとめて測るものは、いちばん前に測ったものの時期が来たら始まる
        oldest = min((looked[n] for n in group.names), key=datetime.fromisoformat) if all(n in looked for n in group.names) else None
        last = _newest(oldest, asked.shared_at(group.kind))
        trigger = INTERVAL if group.kind == HEALTH else group.names[0]
        found.append(_by_time(asked, trigger, group.seconds, last, "" if trigger == INTERVAL else f"{trigger} は "))
    return found, None


def _stocktake_times(asked: _Asked) -> _Times:
    if INTERVAL not in asked.frequency:
        return [_by_amount(RELEASE, 1, 0, "リリース", "回")], None
    since = stocktake.shared_since(asked.entry.get(STOCKTAKE_SINCE), asked.records.get(STOCKTAKE))
    last = asked.now if since is None else _newest(since["at"])  # 初めて見たリポジトリは今を基準にする
    return [_by_time(asked, INTERVAL, asked.frequency[INTERVAL], last)], None


def _docs_times(asked: _Asked) -> _Times:
    world, main, last = asked.world, asked.main, asked.entry.get(doc_patrol.DOC_LAST)
    setting, past = world.doc_setting(main), world.doc_record(main)
    if setting is None:
        return [], "文書の目次の設定（workflow.doc_patrol）が無いので巡回しない"
    lines, version = (0, None) if past is None else world.doc_changes(main, past["commit"])
    least, found = asked.frequency[LINES], []
    if least > 0:
        found.append(_by_amount(LINES, least, least if past is None else lines, "コードの変更", "行"))
    if setting.on_release:
        released = past is None or (lines > 0 and version != past["version"])
        found.append(_by_amount(RELEASE, 1, int(released), "リリース", "回"))
    began = _newest(past and past["at"], doc_patrol.failed_at(last), asked.shared_at(DOCS))
    earliest = None if began is None else began + timedelta(seconds=setting.min_seconds)
    return found, f"最短の間隔があるので {_minute_text(earliest)} より前には始まらない" if earliest and earliest > asked.now else None


def _dependencies_times(asked: _Asked) -> _Times:
    kept = asked.entry.get(DEPENDENCIES)  # 担当を決めるたびに、見る時期の来た依存を探す
    return [_by_time(asked, INTERVAL, asked.frequency[INTERVAL], None if kept is None else _newest(kept["at"]))], None


def _proposals_times(asked: _Asked) -> _Times:
    return [_by_time(asked, INTERVAL, asked.frequency[INTERVAL], _newest(asked.shared_at(PROPOSALS)))], "前の提案への回答の後に始まる"


# 種類 → 次の時期を求める口
_TIMES: dict[str, Callable[[_Asked], _Times]] = {
    DISCOVER: _discover_times,
    DEBT: _debt_times,
    HEALTH: _health_times,
    STOCKTAKE: _stocktake_times,
    DOCS: _docs_times,
    DEPENDENCIES: _dependencies_times,
    PROPOSALS: _proposals_times,
}


def _patrol_row(kind: str, asked: _Asked) -> dict[str, Any]:
    try:
        triggers, note = _TIMES[kind](asked)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git・GitHub のどの失敗でも、ほかの種類の時期は出す
        triggers, note = [], f"次の時期を読めない: {type(exc).__name__}: {exc}"
        print(f"{asked.main} の{LABELS[kind]}の{note}", file=sys.stderr, flush=True)
    return {"kind": kind, "label": LABELS[kind], "triggers": triggers, "note": note}


def note_patrol_times(world: World, state: Mapping[str, Any], main: str, entry: dict[str, Any]) -> None:
    """`main` の巡回の種類・頻度・次の時期を計画に写す。巡回を始めるかを決めた後に呼ぶ。"""
    entry[KEY] = None
    if entry["leaving"]:
        return
    try:
        rules = {kind: rule for kind in KINDS if (rule := patrol_rule(world, state, main, entry, kind)) is not None}
        if not rules:
            return
        running = {kind: rule.frequency for kind, rule in rules.items() if rule.runs}
        records = world.patrol_records(main) if running else {}
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git のどの失敗でも、計画は止めずに次の周で読み直す
        error = f"巡回の決まりか前回の時期を読めない: {type(exc).__name__}: {exc}"
        print(f"{main} の{error}", file=sys.stderr, flush=True)
        entry[KEY] = {"patrols": [], "error": error}
        return
    now = datetime.now(timezone.utc)
    rows = [_patrol_row(kind, _Asked(world, main, entry, frequency, records, now)) for kind, frequency in running.items()]
    entry[KEY] = {"patrols": rows, "error": None}


def patrols_text(found: Mapping[str, Any]) -> str:
    """計画の状態の要約に出す、1 つのサブリポジトリの巡回の文。"""
    if found["error"] is not None:
        return str(found["error"])
    said = [
        f"{row['label']} {'・'.join([*(t['text'] for t in row['triggers']), *filter(None, [row['note']])])}" for row in found["patrols"]
    ]
    return "、".join(said) or "自動で巡回しない"
