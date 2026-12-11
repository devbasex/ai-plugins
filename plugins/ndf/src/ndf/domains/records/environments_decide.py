"""未公開環境の定義（`.ndf/environments.json`）の読み取りの判断（純粋な関数。#5037）。

通信は `environments.py` に分け、ここはバイト列と値だけを扱う。定義が無い・読めないときは既定の中身を作らず、
C1〜C4 はすべて当たる側に倒す（I1）。
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from enum import Enum, StrEnum, auto
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.progress import model
from ndf.progress.gate import checks


class State(StrEnum):
    """定義の状態。値は名前と同じ文字列。"""

    defined = auto()
    absent = auto()
    unreadable = auto()


DEFINED, ABSENT, UNREADABLE = State.defined, State.absent, State.unreadable
SCOPE_HEADING = "C1〜C4 の当たる範囲"
MASKED = "［定義の値］"
SCHEMA = "schemas/ndf-settings/environments.schema.json"
_HEADING = re.compile(r"(#+)\s+(.*)")


class UnreadableCause(Enum):
    """`unreadable` の原因。`Definition.cause` にだけ置く。"""

    query_failed = "query_failed"
    settings_broken = "settings_broken"
    base_missing = "base_missing"
    definition_invalid = "definition_invalid"


class Environment(NamedTuple):
    name: str
    stage: str
    targets: tuple[str, ...]
    private: tuple[str, ...]
    ended: Optional[dict[str, Any]]


class Definition(NamedTuple):
    state: State
    environments: tuple[Environment, ...]
    base: str = ""
    commit: str = ""
    problems: tuple[str, ...] = ()
    cause: Optional[UnreadableCause] = None


def problems_of(raw: bytes) -> list[str]:
    """定義の形に合わない理由（JSON として読めない・スキーマに合わない・名前が重なる）。合えば空。"""
    try:
        data = json.loads(raw)
    except ValueError as exc:
        return [f"JSON として読めない: {exc}"]
    found = contracts.schema_errors(data, SCHEMA)
    if found:
        return found
    names = [e["name"] for e in data["unreleased"]]
    return [f"名前が重なる: {n}" for n in sorted({n for n in names if names.count(n) > 1})]


def definition_of(raw: Optional[bytes], *, base: str = "", commit: str = "") -> Definition:
    """読んだバイト列から状態と環境の一覧を決める。None は起点にファイルが無いと確かめたときだけ。"""
    if raw is None:
        return Definition(ABSENT, (), base, commit)
    problems = problems_of(raw)
    if problems:
        return Definition(UNREADABLE, (), base, commit, tuple(problems), UnreadableCause.definition_invalid)
    envs = tuple(
        Environment(e["name"], e["stage"], tuple(e["targets"]), tuple(e["private"]), e.get("ended")) for e in json.loads(raw)["unreleased"]
    )
    return Definition(DEFINED, envs, base, commit)


def _active(e: Environment) -> bool:
    return e.ended is None


def active_names(d: Definition) -> frozenset[str]:
    """有効な環境（`ended` を持たない）の名前。"""
    return frozenset(e.name for e in d.environments if _active(e))


def basis_of(d: Definition) -> checks.ExemptBasis:
    """突き合わせに使う値（コミットと、環境ごとの名前・対象の数・有効か）。"""
    return checks.ExemptBasis(d.commit, tuple(checks.ExemptEnv(e.name, len(e.targets), _active(e)) for e in d.environments))


def scope_section(principles: str) -> str:
    """共通原則の本文から `### C1〜C4 の当たる範囲` のセクションを、同じか上の階層の見出しの前まで切り出す。"""
    lines = principles.splitlines()
    start = level = None
    for i, line in enumerate(lines):
        m = _HEADING.fullmatch(line)
        if start is None:
            if m and m.group(2).strip() == SCOPE_HEADING and len(m.group(1)) == 3:
                start, level = i, 3
        elif m and len(m.group(1)) <= level:
            return "\n".join(lines[start:i]).rstrip()
    if start is None:
        raise ValueError(f"共通原則に見出し「{SCOPE_HEADING}」が無い")
    return "\n".join(lines[start:]).rstrip()


def _form() -> str:
    items = " / ".join(sorted(model.EXEMPT_OPERATIONS))
    pairs = "、".join(f"{k}: {'・'.join(v)}" for k, v in model.EXEMPT_OPERATIONS.items())
    return "\n".join(
        [
            "当たらない判定は `exempted` の配列で返す。1 件は次の 6 つの欄だけを持つ（知らない欄があれば定義に合わないものになる）。",
            f"- `{model.EXEMPT_FIELDS[0]}`: {items}",
            f"- `{model.EXEMPT_FIELDS[1]}`: 上の環境の名前",
            f"- `{model.EXEMPT_FIELDS[2]}`: その環境の対象の番号（0 から）",
            f"- `{model.EXEMPT_FIELDS[3]}`: {' / '.join(sorted({o for v in model.EXEMPT_OPERATIONS.values() for o in v}))}",
            f"- `{model.EXEMPT_FIELDS[4]}`: {' / '.join(model.EXEMPT_MATCHED_BY)}",
            f"- `{model.EXEMPT_FIELDS[5]}`: {' / '.join(model.EXEMPT_RESTORE)}",
            f"`{model.EXEMPT_FIELDS[0]}` と `{model.EXEMPT_FIELDS[3]}` の組は次のとおり（{pairs}）。自由記述の理由は書かない。",
        ]
    )


def block(principles: str, d: Definition) -> str:
    """当たる範囲・定義の状態・環境と対象の番号・回答の形を 1 つの Markdown の文に組む。読んだコミットは載せない。"""
    parts = [scope_section(principles)]
    if d.state != DEFINED:
        why = "定義が無い" if d.state == ABSENT else "定義を読めない"
        parts += [f"定義: {why}", "C1〜C4 はすべて当たる。当たらない判定は返さない。"]
        return "\n\n".join(parts)
    parts.append(f"定義: 起点 `{d.base}` の未公開環境の定義")
    lines: list[str] = []
    for number, e in enumerate(d.environments):
        if _active(e):
            lines.append(f"環境 {number}: {e.name}（{e.stage}）")
            lines += [f"  - 対象 {t}: {text}" for t, text in enumerate(e.targets)]
        else:
            lines.append(f"環境 {number}: 未公開環境でなくなった（{e.ended['on']}・{e.ended['reason']}）。{e.name}")
    parts.append("\n".join(lines) if lines else "有効な環境は無い。C1〜C4 はすべて当たる。")
    parts.append(_form())
    return "\n\n".join(parts)


def private_values(d: Definition) -> tuple[str, ...]:
    """すべての環境（`ended` を含む）の `private` の値を、長い順に重なりを除いて並べる。"""
    seen = {v for e in d.environments for v in e.private}
    return tuple(sorted(seen, key=lambda v: (-len(v), v)))


def mask_private(texts: Sequence[str], values: Sequence[str]) -> list[str]:
    """文の中の `values` の値を、前後が英数字・`-`・`_` でない位置だけ「［定義の値］」へ置き換える。"""
    ordered = sorted({v for v in values if v}, key=lambda v: (-len(v), v))
    if not ordered:
        return list(texts)
    pattern = re.compile(r"(?<![A-Za-z0-9_-])(?:" + "|".join(re.escape(v) for v in ordered) + r")(?![A-Za-z0-9_-])")
    return [pattern.sub(MASKED, t) for t in texts]


def target_unchanged(before: Definition, after: Definition, environment: int, target: int) -> bool:
    """同じ番号の環境が `after` で有効で、名前と `target` の記述が `before` と同じか。"""
    if not all(0 <= environment < len(d.environments) for d in (before, after)):
        return False
    b, a = before.environments[environment], after.environments[environment]
    if not (_active(a) and a.name == b.name and 0 <= target < min(len(a.targets), len(b.targets))):
        return False
    return a.targets[target] == b.targets[target]
