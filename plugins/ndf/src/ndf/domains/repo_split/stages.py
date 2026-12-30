"""分離の段の判定（#7704）: 段の表・記録・調べた事実の 3 つだけから、今の段・抜けている段・直すリポジトリを決める。

通信もファイルの読み書きもしない（表を読む `load_table` を除く）。記録と事実が食い違えば、事実を採る。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any, NamedTuple, Optional

from ndf import contracts

TABLE = "workflow/repo-split/stages.json"
SOURCE, TARGET = "source", "target"
# 条件の結果の出所
BY_FACTS, BY_RECORD, BY_SKIP = "facts", "record", "skip"


class Result(str, Enum):
    """条件の結果。`UNMET` と `UNKNOWN` は、どちらも満たしたと数えない。"""

    MET = "met"
    UNMET = "unmet"
    UNKNOWN = "unknown"


class Unknown(str, Enum):
    """調べられないときの扱い（表の `when_unknown`）。`RECORD` は記録を採り、`STOP` は進めない。"""

    RECORD = "record"
    STOP = "stop"


class Fact(NamedTuple):
    """調べた結果。`detail` は理由、`next` はこの条件を満たすために先にすること（無ければ段の表の文を使う）。"""

    result: Result
    detail: str
    next: Optional[str] = None


@dataclass(frozen=True)
class Condition:
    """次へ進む条件。欄の意味は表の `summary` が持つ。"""

    id: str
    text: str
    check: Optional[str]
    when_unknown: Unknown
    until: Optional[str]


@dataclass(frozen=True)
class Stage:
    """段の表の 1 行。"""

    id: int
    name: str
    does: str
    next: str
    undo: str
    person: Optional[str]
    fix_in: str
    needs: tuple[int, ...]
    skippable: bool
    conditions: tuple[Condition, ...]


@dataclass(frozen=True)
class Table:
    """段の表。`switch` は、直すリポジトリが移す先へ替わる条件。"""

    switch: str
    stages: tuple[Stage, ...]

    def stage_of(self, condition: str) -> Optional[Stage]:
        """条件 `condition` を持つ段。無ければ None。"""
        return next((s for s in self.stages if any(c.id == condition for c in s.conditions)), None)

    def stage(self, number: int) -> Optional[Stage]:
        return next((s for s in self.stages if s.id == number), None)

    def before(self, stage: Stage) -> frozenset[int]:
        """`stage` より先に終える段の番号（間接のものを含む）。"""
        near = [s for s in self.stages if s.id in stage.needs]
        return frozenset(stage.needs).union(*(self.before(s) for s in near))

    def after(self, stage: Stage) -> frozenset[int]:
        """`stage` を先に終えないと始められない段の番号。"""
        return frozenset(s.id for s in self.stages if stage.id in self.before(s))


class Judged(NamedTuple):
    """条件 1 つの結果と、その出所。"""

    condition: Condition
    result: Result
    by: str
    fact: Optional[Fact]


@dataclass(frozen=True)
class Standing:
    """分離の今の状態。`stage` はすべて終わっていれば None、`furthest` は終えた段が無ければ None。"""

    stage: Optional[Stage]
    furthest: Optional[int]
    gaps: tuple[int, ...]
    fix_in: str
    judged: tuple[Judged, ...]
    open_stages: frozenset[int]

    def of(self, condition: str) -> Judged:
        return next(j for j in self.judged if j.condition.id == condition)

    def next_text(self) -> str:
        """次にすること。"""
        if self.stage is None:
            return "すべての段が終わった。親の Issue を閉じる"
        ids = {c.id for c in self.stage.conditions}
        facts = [j.fact for j in self.judged if j.condition.id in ids and j.result is not Result.MET and j.fact is not None]
        first = next((f.next for f in facts if f.next is not None), None)
        return first if first is not None else f"{self.stage.next}（段 {self.stage.id}）"


def _condition(row: Mapping[str, Any]) -> Condition:
    return Condition(**{**row, "when_unknown": Unknown(row["when_unknown"])})


def read_stages() -> Table:
    """段の表。形が違えば `contracts.ContractError`。"""
    raw = contracts.load_json(TABLE)
    try:
        stages = tuple(
            Stage(**{**row, "needs": tuple(row["needs"]), "conditions": tuple(_condition(c) for c in row["conditions"])})
            for row in raw["stages"]
        )
        return Table(raw["switch"], stages)
    except (KeyError, TypeError, ValueError) as exc:
        raise contracts.ContractError(f"段の表 {TABLE} の形が違う: {exc}") from exc


def _judge_condition(condition: Condition, skipped: bool, done: Collection[str], facts: Mapping[str, Fact]) -> Judged:
    if skipped:
        return Judged(condition, Result.MET, BY_SKIP, None)
    settled = condition.until is not None and condition.until in done
    fact = None if condition.check is None or settled else facts.get(condition.check)
    if fact is not None and (fact.result is not Result.UNKNOWN or condition.when_unknown == Unknown.STOP):
        return Judged(condition, fact.result, BY_FACTS, fact)
    return Judged(condition, Result.MET if condition.id in done else Result.UNKNOWN, BY_RECORD, fact)


def stand(table: Table, done: Collection[str], skipped: Collection[int], facts: Mapping[str, Fact]) -> Standing:
    """記録（満たした条件 `done` と飛ばした段 `skipped`）と、調べる項目ごとの事実 `facts` から、今の状態を決める。"""
    judged = tuple(_judge_condition(c, s.id in skipped, done, facts) for s in table.stages for c in s.conditions)
    met = {j.condition.id for j in judged if j.result is Result.MET}
    unfinished = [s for s in table.stages if any(c.id not in met for c in s.conditions)]
    ids = frozenset(s.id for s in unfinished)
    furthest = max((s.id for s in table.stages if s.id not in ids), default=None)
    gaps = tuple(s.id for s in unfinished if furthest is not None and s.id < furthest)
    fix_in = TARGET if table.switch in met else SOURCE
    return Standing(unfinished[0] if unfinished else None, furthest, gaps, fix_in, judged, ids)
