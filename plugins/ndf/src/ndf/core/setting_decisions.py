"""設定の決定（#7718。設計は issues/7718/design.md）: キーごとに、決めた・まだ決めていない・決めなくてよいのどれかに分け、数を返す。

記録・今の値・前提の今の値は呼び手が渡す。ここは設定のファイルも git も読まない。値がスキーマに合うかの検査（`value_errors`）は
`jsonschema` に依存するので、hook も読む `ndf.core.settings` でなくここに置く。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple, Optional

from jsonschema import Draft202012Validator

from ndf import contracts
from ndf.core import settings

DECIDED, UNDECIDED, NOT_NEEDED = "decided", "undecided", "not_needed"
STATES = (DECIDED, UNDECIDED, NOT_NEEDED)
# 決める者
HUMAN, AI = "human", "ai"
# 決定の行の、前から書いてある値を AI が残すと決めたマーカー
EXISTING = "existing"
# 人が決めるキーを、AI が人の選択なしに決められない理由
HUMAN_KEY = "人が決めるキーである"
# 前提の名前の接頭辞（ほかの設定の値。`setting:project.phase` など）
SETTING_PREMISE = "setting:"
# 前提の名前の接頭辞（値のパスに当たるファイルがあるか。`files:src/auth/**` など）
FILES_PREMISE = "files:"
# 決定の行の、前提の欄の名前
PREMISES = "premises"
# 見直す理由。前提は、この後ろに前提の名前を付ける。`DEFINITION` は、決定の行で定義のダイジェストを持つ欄の名前でもある
PREMISE, DEFINITION, BROKEN, VALUE = "premise:", "definition", "invalid", "value"
# 決定を残す所 → その所の値を持つスコープ
SCOPES_OF = {settings.REPO: (settings.REPO,), settings.PC: settings.HOST_SCOPES, settings.LOCAL: (settings.LOCAL,)}
# 段階（`project.phase`）を NDF が自動で書いたコミットの、本文の末尾の行（#7714）
PHASE_SETUP_TRAILER = "NDF-Phase-Setup: auto"


class Value(NamedTuple):
    """設定に書いてあるかと、効いている値。"""

    set: bool
    value: Any


class Now(NamedTuple):
    """キーの今の値と定義のダイジェスト。`broken` は、今の値がスキーマに合わないか。"""

    value: Value
    definition: str
    broken: bool


@dataclass(frozen=True)
class Judged:
    """キー 1 つの状態。`row` は根拠になった決定（無ければ None）、`review` は決定を見直す理由。"""

    key: str
    state: str
    decider: str
    now: Value
    row: Optional[Mapping[str, Any]] = None
    review: tuple[str, ...] = field(default=())


def value_errors(value: Any, found: settings.Definition) -> list[str]:
    """値がキーのスキーマの全体に合わない所（`<場所>: <理由>`）。空なら合う。"""
    schema = settings.file_schema(found.file)
    node = {**found.schema, "$defs": schema["$defs"]} if "$defs" in schema else found.schema
    errors = contracts.validator_errors(Draft202012Validator(node), value)
    wrong = settings.shape_error(value, found.schema)
    return errors if wrong is None or errors else [wrong]


def record_home(found: settings.Definition) -> str:
    """決定を残す所。リポジトリに置けるキーはリポジトリの記録、ほかはその PC か、その clone。"""
    if settings.REPO in found.rules.scopes:
        return settings.REPO
    return settings.PC if set(settings.HOST_SCOPES) & set(found.rules.scopes) else settings.LOCAL


def decider_of(found: settings.Definition) -> str:
    """決める者。守りの区分のキーと、注釈 `decider` のあるキーは人が決める。"""
    return HUMAN if found.rules.class_ == settings.GUARD or found.rules.decider is not None else AI


def value_in(row: Mapping[str, Any]) -> Value:
    """決定の行 `row` の、決めたときの値。"""
    return Value(row["set"], row["value"])


def review_reasons(row: Mapping[str, Any], now: Now, premises: Mapping[str, Any]) -> tuple[str, ...]:
    """決定 `row` を見直す理由。`premises` は読めた前提の今の値で、読めない前提は変わったとみなさない。"""
    changed = [f"{PREMISE}{name}" for name, then in row[PREMISES].items() if name in premises and premises[name] != then]
    if not row["set"] and row[DEFINITION] != now.definition:
        changed.append(DEFINITION)
    if now.broken:
        changed.append(BROKEN)
    if value_in(row) != now.value:
        changed.append(VALUE)
    return tuple(changed)


def state_of_key(
    found: settings.Definition,
    now: Now,
    row: Optional[Mapping[str, Any]],
    premises: Mapping[str, Any],
    elsewhere: Optional[Mapping[str, Any]] = None,
) -> Judged:
    """キー `found` の状態。`elsewhere` は、決定の記録の外に残る決定（対応の項目の「行わない」と、段階の自動設定）。"""
    decider = decider_of(found)
    if found.rules.no_decision is not None:
        return Judged(found.key, NOT_NEEDED, decider, now.value, {"reason": found.rules.no_decision})
    if row is not None:
        review = review_reasons(row, now, premises)
        return Judged(found.key, UNDECIDED if review else DECIDED, decider, now.value, row, review)
    return Judged(found.key, UNDECIDED if elsewhere is None else DECIDED, decider, now.value, elsewhere)


def state_counts(judged: Iterable[Judged]) -> dict[str, int]:
    """キーの数と、状態ごとの数。"""
    found = Counter(one.state for one in judged)
    return {"total": found.total(), **{state: found[state] for state in STATES}}


class Prior(NamedTuple):
    """決め直す前の値と、その決定の行。`committed` は、作業の前のコミットから読んだか（読めないときは、最後の決定か今の値で代える）。"""

    value: Value
    row: Optional[Mapping[str, Any]]
    committed: bool

    @property
    def by_ai(self) -> bool:
        """書いてあった値を、AI が決めたと分かるか。"""
        row = self.row
        return row is not None and row["by"]["kind"] == AI and EXISTING not in row and value_in(row) == self.value


def ai_refusal(found: settings.Definition, now: Value, prior: Prior, rows: Iterable[Optional[Mapping[str, Any]]]) -> Optional[str]:
    """AI が今の値を決めたと記録できない理由。記録できるなら None。`rows` は、そのキーの今までの決定。"""
    if decider_of(found) == HUMAN:
        return HUMAN_KEY
    if any(row is not None and row["by"]["kind"] == HUMAN for row in rows):
        return "人が決めた値である"
    if not prior.value.set or now == prior.value:
        return None
    if found.rules.class_ == settings.COMMAND:
        return "書いてあるコマンドを変えている"
    return None if prior.by_ai else "決めた者の分からない値を変えている"


def is_existing(now: Value, prior: Prior) -> bool:
    """AI が残すと決めた、決めた者の分からない値か。"""
    return now.set and (not prior.by_ai if now == prior.value else not prior.committed)
