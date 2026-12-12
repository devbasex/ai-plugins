"""指摘 1 件の重さを、3 つの軸（`effect`・`where`・`defenses`）と対象の種類から決める（#5271。純粋な関数）。

- 決まりは `contracts/data/review-severity.json` の行で、上から当て、最初に当たった行で決める。実行中のリリース対象から読み、
  レビューする作業場所の同名のファイルは読まない
- 重さの名前と止めるか（`blocking`）は `contracts/domains/severities.json` が持つ。表の `block` はその軸の `blocking` の重さ
  （`effect` が `loss` なら critical、`wrong` なら major）に置き換える
- 同じ `Axes` には同じ結果を返す。MVV の欄は `Axes` に無い
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, NamedTuple, Optional

import pathspec

from ndf import contracts
from ndf.contracts import facts
from ndf.contracts.result import SEVERITIES
from ndf.domains.crossreview import criteria_decide

TABLE = "data/review-severity.json"
# 表の `severity` で、軸の `effect` から決まる止める重さを表す値
BLOCK = "block"
CODE, DESIGN, PROCEDURE = "code", "design", "procedure"
KINDS = (CODE, DESIGN, PROCEDURE)
# 手順書の誤った作業をさせる文の行の名前と、判定役がその指摘を成り立たないと示したときに `check.rule` へ残す名前
PROCEDURE_RULE, UNFOUNDED = "procedure", "procedure_unfounded"
# 軸が欠けたとき、保護の種類で道筋が書かれていれば補う最も重い側の値
_HEAVIEST = {"effect": "loss", "where": "main", "defenses": 0}
# 保護の種類の指摘の根拠（被害の原因と、被害に至る道筋）の欄
GROUNDS = ("attacker", "route")
# 行が持つ、重さを決めた軸・証拠・表の行の欄（出し直しで重い報告に置き換える。軸と証拠が別の報告から来ないようにする）
ROW_KEYS = (
    "effect",
    "where",
    "defenses",
    "target",
    "rule",
    criteria_decide.DECIDED,
    "closed",
    "repro",
    "design_fault",
    *GROUNDS,
)
_WHEN_KEYS = frozenset({"axes", "protect", "routed", "effect", "where", "target", "defended", "defenses_min", "evidence"})
_TOPIC = re.compile(r"[a-z_]+")


class TableInvalid(Exception):
    """表を読めない・形が違う。`ValueError` を継がない（`cli._or_stop` が `invalid` へ変えないため）。"""


class Rule(NamedTuple):
    name: str
    when: Mapping[str, Any]
    severity: str
    warn: bool = False
    closed: bool = False


class Table(NamedTuple):
    effects: tuple[str, ...]
    wheres: tuple[str, ...]
    design_faults: tuple[str, ...]
    targets: Mapping[str, tuple[str, ...]]
    required: Mapping[str, int]
    blocking: Mapping[str, str]
    rules: tuple[Rule, ...]
    topics: tuple[str, ...]


@dataclass(frozen=True)
class Context:
    """1 回の起動で変わらない、重さを決める材料。"""

    table: Table
    design_pr: bool
    procedure_paths: tuple[str, ...] = ()


class Axes(NamedTuple):
    """表を引く値。知らない値と欠けは None。`filled` は最も重い側の値で補った軸の名前。"""

    target: str
    effect: Optional[str]
    where: Optional[str]
    defenses: Optional[int]
    protect: tuple[str, ...] = ()
    attacker: str = ""
    route: str = ""
    repro: str = ""
    design_fault: str = ""
    filled: tuple[str, ...] = ()


class Decided(NamedTuple):
    severity: str
    rule: str
    warn: bool
    closed: bool


def _strings(value: Any, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise TableInvalid(f"{TABLE} の {what} が文字列の並びでない")
    return tuple(value)


def _rule(raw: Any, severities: frozenset[str]) -> Rule:
    if not isinstance(raw, Mapping) or not isinstance(raw.get("name"), str) or not isinstance(raw.get("when"), Mapping):
        raise TableInvalid(f"{TABLE} の rules の行の形が違う")
    name, when, severity = raw["name"], raw["when"], raw.get("severity")
    if not set(when) <= _WHEN_KEYS:
        raise TableInvalid(f"{TABLE} の行 {name} に知らない条件がある")
    if severity != BLOCK and severity not in severities:
        raise TableInvalid(f"{TABLE} の行 {name} の重さが尺度に無い")
    return Rule(name, dict(when), str(severity), raw.get("warn") is True, raw.get("closed") is True)


def _rule_rows(raw: Mapping[str, Any]) -> tuple[Rule, ...]:
    rules = raw.get("rules")
    if not isinstance(rules, list) or not rules:
        raise TableInvalid(f"{TABLE} の rules が空か並びでない")
    severities = frozenset(facts.ids(SEVERITIES))
    parsed = tuple(_rule(r, severities) for r in rules)
    names = [r.name for r in parsed]
    if len(set(names)) != len(names):
        raise TableInvalid(f"{TABLE} の行の名前が重なる")
    if parsed[-1].when:
        raise TableInvalid(f"{TABLE} の最後の行の when が空でない")
    return parsed


def _topics_of(raw: Mapping[str, Any]) -> tuple[str, ...]:
    topics = _strings(raw.get("topics"), "topics")
    if topics[-1:] != ("other",) or not all(_TOPIC.fullmatch(t) for t in topics):
        raise TableInvalid(f"{TABLE} の topics の形が違う（最後が other の英小文字の語）")
    return topics


def _required_of(raw: Mapping[str, Any]) -> dict[str, int]:
    required = raw.get("required")
    if not isinstance(required, Mapping) or "loss" not in required or "*" not in required:
        raise TableInvalid(f"{TABLE} の required が loss と * を持たない")
    if not all(type(v) is int and v >= 0 for v in required.values()):
        raise TableInvalid(f"{TABLE} の required の値が 0 以上の整数でない")
    return dict(required)


def _blocking_of(raw: Mapping[str, Any]) -> dict[str, str]:
    blocking = raw.get("blocking")
    if not isinstance(blocking, Mapping) or not all(blocking.get(e) in facts.ids(SEVERITIES) for e in ("loss", "wrong")):
        raise TableInvalid(f"{TABLE} の blocking が loss・wrong の重さを持たない")
    if not all(facts.value(SEVERITIES, blocking[e], "blocking") for e in ("loss", "wrong")):
        raise TableInvalid(f"{TABLE} の blocking の重さが止める重さでない")
    return dict(blocking)


def _targets_of(raw: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    targets = raw.get("targets")
    if not isinstance(targets, Mapping) or not {PROCEDURE, DESIGN} <= set(targets):
        raise TableInvalid(f"{TABLE} の targets の形が違う")
    return {k: _strings(v, f"targets.{k}") for k, v in targets.items()}


def _build(raw: Any) -> Table:
    """表の中身の形を確かめて `Table` にする。形が違えば `TableInvalid`。"""
    if not isinstance(raw, Mapping):
        raise TableInvalid(f"{TABLE} がオブジェクトでない")
    return Table(
        _strings(raw.get("effects"), "effects"),
        _strings(raw.get("wheres"), "wheres"),
        _strings(raw.get("design_faults"), "design_faults"),
        _targets_of(raw),
        _required_of(raw),
        _blocking_of(raw),
        _rule_rows(raw),
        _topics_of(raw),
    )


@contracts.cached_reader
def load_severity_table() -> Table:
    """リリース対象の表を読み、形を確かめて返す。読めない・形が違えば `TableInvalid`。"""
    try:
        raw = contracts.load_json(TABLE)
    except (OSError, ValueError) as err:
        raise TableInvalid(f"{TABLE} を読めない: {type(err).__name__}") from err
    return _build(raw)


def _matches(patterns: tuple[str, ...], path: str) -> bool:
    return pathspec.PathSpec.from_lines("gitwildmatch", patterns).match_file(path)


def finding_target_of(ctx: Context, path: Optional[str]) -> str:
    """指摘のパスから対象の種類を決める。パスが無ければ、設計 PR は design、ほかは code。"""
    if not isinstance(path, str) or not path.strip():
        return DESIGN if ctx.design_pr else CODE
    plain = criteria_decide.plain_path(path)
    if _matches(ctx.procedure_paths, plain) or _matches(ctx.table.targets[PROCEDURE], plain):
        return PROCEDURE
    if _matches(ctx.table.targets[DESIGN], plain):
        return DESIGN
    return DESIGN if plain.endswith(".md") else CODE


def _text(value: object) -> str:
    text = criteria_decide.nonblank_text(value)
    return text.strip() if text is not None else ""


def axes_of(ctx: Context, item: Mapping[str, Any]) -> Axes:
    """相手役の 1 件から表を引く値を取り出す。知らない値は None。保護の種類で攻撃者と道筋を書いた指摘は、欠けた軸を
    最も重い側の値で補い、補った軸の名前を `filled` に入れる。"""
    t = ctx.table
    effect, where = item.get("effect"), item.get("where")
    defenses = item.get("defenses")
    fault = _text(item.get("design_fault"))
    axes = Axes(
        target=finding_target_of(ctx, item.get("path")),
        effect=effect if isinstance(effect, str) and effect in t.effects else None,
        where=where if isinstance(where, str) and where in t.wheres else None,
        defenses=defenses if type(defenses) is int and defenses >= 0 else None,
        protect=criteria_decide.protect_of(item.get("protect")),
        attacker=_text(item.get("attacker")),
        route=_text(item.get("route")),
        repro=_text(item.get("repro")),
        design_fault=fault if fault in t.design_faults else "",
    )
    if not (axes.protect and axes.attacker and axes.route):
        return axes
    missing = {k: v for k, v in _HEAVIEST.items() if getattr(axes, k) is None}
    return axes._replace(**missing, filled=tuple(missing))


def _needed(table: Table, effect: Optional[str]) -> int:
    return table.required[effect] if effect is not None and effect in table.required else table.required["*"]


def _clause_holds(table: Table, axes: Axes, key: str, want: Any) -> bool:
    if key == "axes":
        return (axes.effect is None or axes.where is None or axes.defenses is None) == (want == "invalid")
    if key == "protect":
        return bool(axes.protect) == want
    if key == "routed":
        return bool(axes.attacker and axes.route) == want
    if key in ("effect", "where", "target"):
        return getattr(axes, key) in want
    if axes.defenses is None:
        return False
    if key == "defended":
        return (axes.defenses >= _needed(table, axes.effect)) == want
    if key == "defenses_min":
        return axes.defenses >= want
    evidence = {CODE: axes.repro, DESIGN: axes.design_fault}
    return (bool(evidence[axes.target]) if axes.target in evidence else True) == want


def decide(table: Table, axes: Axes) -> Decided:
    """表の行を上から当て、最初に当たった行で重さを決める。"""
    for rule in table.rules:
        if all(_clause_holds(table, axes, k, v) for k, v in rule.when.items()):
            severity = table.blocking[axes.effect or "wrong"] if rule.severity == BLOCK else rule.severity
            return Decided(severity, rule.name, rule.warn or bool(axes.filled), rule.closed)
    raise TableInvalid(f"{TABLE} のどの行にも当たらない")


def topic_of(table: Table, value: object) -> str:
    """論点の値。一覧に無い・欠けは `other`。"""
    return value if isinstance(value, str) and value in table.topics else table.topics[-1]


def rule_of(row: Mapping[str, Any]) -> str:
    """指摘の行に今当たっている表の行の名前。判定役の回答で引き直した名前（`check.rule`）があればそれ、無ければ行の `rule`。"""
    check = row.get(criteria_decide.CHECK)
    holder = check if isinstance(check, Mapping) and "rule" in check else row
    return _text(holder.get("rule"))
