"""設定の調べごとの数の並びと、決めていないキーが減らないときの知らせ（#7951。設計は issues/7718/design.md の「数の移り変わりと知らせ」）。

リポジトリの設定と、PC と個人の設定を分けて数える。キーの状態・減らない理由に当たるキー・前の知らせは呼び手が渡し、ここは計画の記録も
GitHub も読まず、何も書かない。まだどこからも呼ばない（つなぐのは #7911）。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import NamedTuple, Optional

from ndf.contracts import limits
from ndf.core import setting_decisions as core
from ndf.core import settings

KEEP = "queue.setting-counts"


class Part(StrEnum):
    """分けて数える設定のまとまり。"""

    REPO = "repo"
    PERSONAL = "personal"


class Reason(StrEnum):
    """決めていないキーが減らない理由。知らせには、この順に並べる。"""

    ANSWER = "回答待ち"
    ISSUE = "Issue の途中"
    WITHDRAWN = "取り下げた質問"
    DECLINED = "「行わない」と回答した"
    UNSETTLED = "回答から値が決まらない"
    NEW_KEYS = "新しいキーが増えた"


@dataclass(frozen=True)
class Survey:
    """成功した調べ 1 回。`periodic` は定期の調べか（偽なら、NDF のバージョンが上がったときの調べ）。"""

    at: str
    periodic: bool
    judged: Sequence[core.Judged]

    def of(self, part: Part) -> list[core.Judged]:
        return [one for one in self.judged if _part_of(one.key) == part]


class Row(NamedTuple):
    """並びの 1 行。`counts` は、まとまりごとの `setting_decisions.state_counts`。"""

    at: str
    periodic: bool
    counts: Mapping[Part, Mapping[str, int]]


class Notice(NamedTuple):
    """決めていないキーが減っていない知らせ。`left` は残っている数で、`reasons` は当たる理由が無ければ空。"""

    left: int
    reasons: tuple[Reason, ...]


def _part_of(key: str) -> Part:
    return Part.REPO if core.record_home(settings.definition(key)) == settings.REPO else Part.PERSONAL


def added(rows: Sequence[Row], survey: Optional[Survey]) -> tuple[Row, ...]:
    """並び `rows`（古い順）の末尾に調べの数を足し、最新の分だけを残した並び。失敗した調べ（None）は足さない。"""
    if survey is None:
        return tuple(rows)
    row = Row(survey.at, survey.periodic, {part: core.state_counts(survey.of(part)) for part in Part})
    return (*rows, row)[-int(limits.value(KEEP, "count")) :]


def undecreased(rows: Sequence[Row], survey: Optional[Survey], held: Mapping[Reason, Collection[str]]) -> dict[Part, Notice]:
    """前の定期の調べから減っていないまとまりの知らせ。

    `rows` は今の調べ `survey` を足す前の並び、`held` は理由ごとの当たるキー（`NEW_KEYS` は数から決めるので渡さない）。今の調べが失敗（None）か
    定期でないとき、前の定期の調べが無いときは、比べられないので知らせない。
    """
    before = next((row for row in reversed(rows) if row.periodic), None)
    if survey is None or not survey.periodic or before is None:
        return {}
    found = {part: _undecreased_in(survey.of(part), before.counts[part], held) for part in Part}
    return {part: notice for part, notice in found.items() if notice is not None}


def _undecreased_in(judged: Sequence[core.Judged], before: Mapping[str, int], held: Mapping[Reason, Collection[str]]) -> Optional[Notice]:
    left = {one.key for one in judged if one.state == core.UNDECIDED}
    if not left or len(left) < before[core.UNDECIDED]:
        return None
    applies = {reason for reason, keys in held.items() if not left.isdisjoint(keys)}
    if _to_decide(core.state_counts(judged)) > _to_decide(before):
        applies.add(Reason.NEW_KEYS)
    return Notice(len(left), tuple(reason for reason in Reason if reason in applies))


def _to_decide(counts: Mapping[str, int]) -> int:
    """決めなくてよいキーを除いた数。決定を見直すだけでは変わらず、キーが増えたときに増える。"""
    return counts["total"] - counts[core.NOT_NEEDED]


def to_send(found: Mapping[Part, Notice], sent: Mapping[Part, Notice]) -> dict[Part, Notice]:
    """知らせ `found` のうち、人へ通知するもの。まとまりごとに、最後に通知した知らせ `sent` と数か理由が違うものだけ。"""
    return {part: notice for part, notice in found.items() if sent.get(part) != notice}
