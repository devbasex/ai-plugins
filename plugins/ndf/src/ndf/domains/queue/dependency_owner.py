"""依存の種類ごとの更新の担当と理由を、外部サービスの稼働の記録から決める（#7705 の決定 1・2）。

上から順に見て、最初に当たった行で決める。

| 稼働の記録と設定 | 担当 |
| --- | --- |
| 期限の中に、動いた記録がある | `service`（外部サービス） |
| 設定で人がわざと外していて、ほかのサービスの設定にも載っていない | `excluded`（だれも上げない） |
| 設定か記録を読めない | 前の担当のまま。前の担当が無ければ `unknown` |
| 動いた記録が期限より古い | 前の担当のまま。上げられるバージョンがあるのにサービスの PR も依存の一覧の行も無いと分かれば、止まったとみなして `supervisor` |
| 動いた記録が無い（設定のファイルだけのものを含む） | `supervisor`（`ndf supervisor`） |

期限は、記録の間隔のうち最も長いものの 2 倍である（下限と、記録が 1 件だけのときの日数は `limits/queue.dependency-owner`）。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime, timedelta
from itertools import pairwise
from typing import Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.domains.queue.dependency_kinds import FORMATS, File
from ndf.domains.queue.dependency_services import POLICY, Activity

SERVICE, SUPERVISOR, EXCLUDED, UNKNOWN = "service", "supervisor", "excluded", "unknown"
# 担当の行の項目。`OVERDUE` は稼働の記録が期限を過ぎ、上げられるバージョンがあるかを 1 回だけ探すのを待つか、`UNCOVERED` は担当のサービスが
# 動いた記録の無いディレクトリ（`ndf supervisor` が受け持つ）
OWNER, OVERDUE, UNCOVERED = "owner", "overdue", "uncovered"
# 期限を過ぎて、上げられるバージョンを探し終えた時刻。同じ止まり方のまま期限がもう 1 回過ぎるまでは、探し直さない
SEARCHED = "searched"
_PATTERNED = {row.kind for row in FORMATS}


class _Settled(NamedTuple):
    """1 種類の担当と理由。"""

    owner: str
    reason: str
    service: Optional[str] = None
    last: Optional[datetime] = None
    overdue: bool = False
    uncovered: tuple[str, ...] = ()
    searched: Optional[datetime] = None


def deadline(times: Sequence[datetime]) -> datetime:
    """動いた時刻 `times`（新しい順・1 件以上）から決める、止まったかを疑い始める時刻。"""
    gaps = [(later - earlier).total_seconds() for later, earlier in pairwise(times)]
    return times[0] + timedelta(seconds=limits.scaled(POLICY, max(gaps)) if gaps else limits.value(POLICY, "max_interval"))


def _beats(activity: Activity, kind: str) -> tuple[datetime, ...]:
    """種類 `kind` の動いた時刻。人が設定で外した種類は、外す前の記録を数えない。"""
    return activity.beats[kind] if kind in activity.beats and kind not in activity.plan.off else ()


def _day(at: datetime) -> str:
    return at.date().isoformat()


def _working(kind: str, activity: Activity, files: Sequence[File], now: datetime) -> _Settled:
    times = _beats(activity, kind)
    seen = activity.directories[kind] if kind in activity.directories else {}
    limit = deadline(times) - times[0]
    working = {folder for folder, at in seen.items() if now <= at + limit}
    here = {f.directory for f in files if f.kind == kind and f.path not in activity.plan.dropped}
    uncovered = tuple(sorted(here - working)) if seen else ()
    return _Settled(SERVICE, f"{activity.service} が {_day(times[0])} に動いた", activity.service, times[0], uncovered=uncovered)


def _excluded_by_person(kind: str, found: Sequence[Activity]) -> Optional[_Settled]:
    """人がわざと外した種類。ほかのサービスの設定に載っていれば、サービスの分担と読んで外したとしない。"""
    out = next((a for a in found if kind in a.plan.off), None)
    if out is None or any(kind in a.plan.takes for a in found):
        return None
    why = f"{out.service} の設定（{out.plan.path}）で人が対象から外した: {out.plan.off[kind]}"
    return _Settled(EXCLUDED, why, out.service)


def _unchanged(before: Optional[Mapping[str, Any]], reason: str) -> _Settled:
    """読めないので前の担当のままにする。前の担当が無ければ、まだ決められない。"""
    if before is None:
        return _Settled(UNKNOWN, reason)
    last = None if before["last"] is None else datetime.fromisoformat(before["last"])
    return _Settled(before[OWNER], reason, before["service"], last, before[OVERDUE], tuple(before[UNCOVERED]))


def _unoffered(names: Collection[str], offered: str) -> list[str]:
    """上げられるバージョンのある依存 `names` のうち、サービスの PR にも依存の一覧の更新の行にも名前の無いもの。"""
    return sorted(n for n in names if not is_named(n, offered))


def is_named(name: str, text: str) -> bool:
    """文 `text` に、依存の名前 `name` がそのまま（ほかの名前の一部でなく）あるか。"""
    return re.search(rf"(?<![\w@/.-]){re.escape(name)}(?![\w/-])", text, re.IGNORECASE) is not None


def _searched_at(times: Sequence[datetime], before: Optional[Mapping[str, Any]], now: datetime) -> Optional[datetime]:
    """最後に動いた時刻 `times[0]` のまま、もう探し終えていて、期限がもう 1 回過ぎていなければ、その探し終えた時刻。"""
    if before is None or before.get(SEARCHED) is None or before["last"] != times[0].isoformat():
        return None
    at = datetime.fromisoformat(before[SEARCHED])
    return at if now <= at + (deadline(times) - times[0]) else None


def _silent(
    kind: str, activity: Activity, before: Optional[Mapping[str, Any]], names: Optional[Collection[str]], now: datetime
) -> _Settled:
    """動いた記録が期限より古い種類。`names` は上げられるバージョンのある依存で、まだ探していなければ None。"""
    last, service = _beats(activity, kind)[0], activity.service
    said = f"{service} が最後に動いたのは {_day(last)} で、期限を過ぎている"
    if before is not None and before[OWNER] == SUPERVISOR:
        return _Settled(SUPERVISOR, said, service, last)
    kept = _searched_at(_beats(activity, kind), before, now)
    if names is None and kept is not None:
        return _Settled(SERVICE, f"{said}が、出していない更新は無い", service, last, searched=kept)
    if names is None:
        owner = SERVICE if before is not None and before[OWNER] == SERVICE else UNKNOWN
        return _Settled(owner, f"{said}。上げられるバージョンがあるかを次の確認で探し、止まったかを決める", service, last, True)
    if left := _unoffered(names, activity.offered):
        why = f"{said}。上げられるバージョンがあるのに PR も依存の一覧の行も無いので、止まったとみなす: {'・'.join(left[:3])}"
        return _Settled(SUPERVISOR, why, service, last)
    return _Settled(SERVICE, f"{said}が、出していない更新は無い", service, last, searched=now)


def _unheard(kind: str, found: Sequence[Activity]) -> _Settled:
    written = [f"{a.service} の設定（{a.plan.path}）" for a in found if kind in a.plan.takes]
    why = f"{'と '.join(written)}はあるが、この種類で動いた記録が無い" if written else "外部サービスを使っていない"
    return _Settled(SUPERVISOR, why)


def _decide_kind(
    kind: str,
    files: Sequence[File],
    found: Sequence[Activity],
    before: Optional[Mapping[str, Any]],
    names: Optional[Collection[str]],
    now: datetime,
) -> _Settled:
    heard = sorted((a for a in found if _beats(a, kind)), key=lambda a: _beats(a, kind)[0], reverse=True)
    # ディレクトリを分けずにすべてを見るサービスを先にする
    alive = sorted((a for a in heard if now <= deadline(_beats(a, kind))), key=lambda a: kind in a.directories)
    if alive:
        return _working(kind, alive[0], files, now)
    if (out := _excluded_by_person(kind, found)) is not None:
        return out
    if unread := [a.plan.unread for a in found if a.plan.unread is not None]:
        return _unchanged(before, unread[0])
    return _silent(kind, heard[0], before, names, now) if heard else _unheard(kind, found)


def _kinds_to_decide(files: Sequence[File], found: Sequence[Activity]) -> list[str]:
    """担当を決める種類: ファイルのあるものと、ファイルの形を知らない種類のうちサービスが扱うもの。"""
    here = dict.fromkeys(f.kind for f in files)
    named = {k for a in found for k in (*a.beats, *a.plan.takes)} - _PATTERNED
    return [*here, *sorted(named)]


def owners_of(
    files: Sequence[File],
    found: Sequence[Activity],
    before: Mapping[str, Mapping[str, Any]],
    now: datetime,
    upgradable: Optional[Mapping[str, Collection[str]]] = None,
) -> dict[str, dict[str, Any]]:
    """種類 → 担当の行。`before` は前の行、`upgradable` は期限を過ぎた種類（`overdue`）→ 上げられるバージョンのある依存の名前で、渡さない種類は
    前の担当を変えない。担当もサービスも変わらなければ、決めた時刻 `at` を前のまま残す。"""
    rows = {}
    for kind in _kinds_to_decide(files, found):
        past = before.get(kind)
        got = _decide_kind(kind, files, found, past, None if upgradable is None else upgradable.get(kind), now)
        same = past is not None and (past[OWNER], past["service"]) == (got.owner, got.service)
        rows[kind] = {
            OWNER: got.owner,
            "service": got.service,
            "reason": got.reason,
            "at": past["at"] if same and past is not None else now.isoformat(),
            "last": None if got.last is None else got.last.isoformat(),
            OVERDUE: got.overdue,
            UNCOVERED: list(got.uncovered),
            SEARCHED: None if got.searched is None else got.searched.isoformat(),
        }
    return rows
