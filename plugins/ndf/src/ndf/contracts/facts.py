"""事実の表（`contracts/facts/<名前>.json` と `contracts/domains/<名前>.json`）の読み手。

2 つ以上の読み手が使う事実（終了コードの区分・領域の語彙など）を表に 1 か所で持ち、コードは値を写さずに引く。
`facts/` はコントラクトそのものの表（D1）、`domains/` は領域の表（ランタイム・収束ループ・設定の保存先など。D2）を置く。
表の名前は 2 つの保存先をまたいで 1 つに決まり、読み手は名前だけで引く（保存先を知らない）。
表の共通の形は `contracts/facts/fact.schema.json` にあり、行の形は表の `columns` の設定から作って確かめる。
"""

from __future__ import annotations

import re
from typing import Any, NamedTuple

from jsonschema import Draft202012Validator

from ndf import contracts

FACTS_DIR = "facts"
DOMAINS_DIR = "domains"
# 表を置く保存先（引く順）。表の名前は保存先をまたいで重ならない
TABLE_DIRS = (FACTS_DIR, DOMAINS_DIR)
# 表の共通の形のファイル（保存先に表と並ぶが、表ではない）
SCHEMA_FILE = "fact.schema.json"
SCHEMA = f"{FACTS_DIR}/{SCHEMA_FILE}"
NAME = re.compile(r"^[a-z][a-z0-9-]*$")
# 列の ref の 2 つの形（`limits#<接頭辞>` と `<保存先>/<表>`）のうち前者の頭。limits は limits.NDF_SETTINGS と同じ
LIMITS_REF = "limits#"


class FactsError(contracts.ContractError):
    """表が無い・形が違う・引いた行や列が無い。"""


class Table(NamedTuple):
    name: str
    summary: str
    owner: str
    columns: dict[str, dict[str, Any]]
    rows: tuple[dict[str, Any], ...]


def row_schema(columns: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """列の設定から行の形を作る。設定に無い列を持たず、`optional` でない列を欠かず、列の型に合う。

    `id` は既定で空でない文字列で、`id` の列の設定があればそれで置き換える。`optional` は `True` のときだけ欠いてよい
    （共通の形が `optional` を真偽に限るため、表を読む経路ではどちらの書き方でも同じ）。
    """
    props: dict[str, Any] = {"id": {"type": "string", "minLength": 1}}
    for col, decl in columns.items():
        kind = decl["type"]
        # 配列の要素は既定で文字列。`items` が `object` の列は要素の形を読み手が確かめる（cli-floors の help の見本）
        props[col] = (
            {"type": "array", "items": {"type": decl["items"] if "items" in decl else "string"}} if kind == "array" else {"type": kind}
        )
    required = ["id", *(c for c, d in columns.items() if c != "id" and d.get("optional") is not True)]
    return {"type": "object", "additionalProperties": False, "required": required, "properties": props}


def _validate_rows(raw: dict[str, Any], where: str) -> None:
    """行を列の設定から作った形で確かめ、最初に形の違う行で `FactsError`。"""
    validator = Draft202012Validator(row_schema(raw["columns"]))
    for i, row in enumerate(raw["rows"]):
        bad = sorted(e.message for e in validator.iter_errors(row))
        if bad:
            raise FactsError(f"事実の表 {where} の行 {i}（{row.get('id')!r}）の形が違う: {'; '.join(bad)}")


def _validate(raw: Any, name: str, where: str) -> Table:
    contracts.require_schema(raw, SCHEMA, FactsError, f"事実の表 {where}")
    _validate_rows(raw, where)
    dup = contracts.duplicates(r["id"] for r in raw["rows"])
    if dup:
        raise FactsError(f"事実の表 {where} に同じ id が 2 つある: {', '.join(dup)}")
    return Table(name, raw["summary"], raw["owner"], dict(raw["columns"]), tuple(raw["rows"]))


def _found() -> dict[str, list[str]]:
    """表の名前 → 表を持つ保存先の並び（共通の形のファイルは含まない）。"""
    found: dict[str, list[str]] = {}
    for d in TABLE_DIRS:
        for p in sorted((contracts.contracts_dir() / d).glob("*.json")):
            if p.name != SCHEMA_FILE:
                found.setdefault(p.stem, []).append(d)
    return found


def names() -> tuple[str, ...]:
    """保存先にある表の名前（辞書順）。"""
    return tuple(sorted(_found()))


def location(name: str) -> str:
    """表 `name` の保存先（`contracts/` からの相対の `<保存先>/<name>.json`）。

    2 つの保存先が同じ名前を持てば `FactsError`。どちらにも無ければ `facts/` の候補を返す（読む側が無いことを報告する）。
    """
    found = _found()
    dirs = found[name] if name in found else [FACTS_DIR]
    if len(dirs) > 1:
        raise FactsError(f"事実の表 {name} が 2 つの保存先にある: {', '.join(f'{d}/{name}.json' for d in dirs)}")
    return f"{dirs[0]}/{name}.json"


def table(name: str) -> Table:
    """表 `facts/<name>.json` を 1 プロセスに 1 回読んで返す。"""
    if not NAME.match(name):
        raise FactsError(f"表の名前が違う形: {name!r}")
    return _read(name)


@contracts.cached_reader
def _read(name: str) -> Table:
    where = location(name)
    return _validate(contracts.load_as(where, FactsError), name, where)


def _require_columns(t: Table, cols) -> None:
    unknown = sorted(c for c in cols if c != "id" and c not in t.columns)
    if unknown:
        raise FactsError(f"事実の表 {t.name} に列 {', '.join(unknown)} が無い")


def rows(name: str, **where: Any) -> tuple[dict[str, Any], ...]:
    """条件（列 = 値）に合う行を表の並びで返す。列を持たない行は条件に合わない。"""
    t = table(name)
    _require_columns(t, where)
    return tuple(r for r in t.rows if all(c in r and r[c] == v for c, v in where.items()))


def ids(name: str, **where: Any) -> tuple[str, ...]:
    """条件に合う行の `id` を表の並びで返す。"""
    return tuple(r["id"] for r in rows(name, **where))


def row(name: str, id: str) -> dict[str, Any]:
    """`id` の行。無ければ `FactsError`。"""
    for r in table(name).rows:
        if r["id"] == id:
            return r
    raise FactsError(f"事実の表 {name} に行 {id!r} が無い")


# CI の結論の区分の表の名前（`contracts/domains/ci-outcomes.json`）
CI_OUTCOMES = "ci-outcomes"


def ci_cancelled() -> str:
    """CI の結論の表（`ci-outcomes`）で、区分が通過・失敗・待ちのどれでもない 1 行の結論（取り消し）。`adapters.ci` と
    `release-steps dispatch-merge` の判定が、この 1 つの定義を読む。"""
    return next(r["id"] for r in rows(CI_OUTCOMES) if r["outcome"] not in ("passed", "failed", "pending"))


def value(name: str, id: str, col: str) -> Any:
    """`id` の行の列 `col` の値。行が無い・列が設定に無い・行がその列を持たなければ `FactsError`。"""
    found = row(name, id)
    _require_columns(table(name), [col])
    if col not in found:
        raise FactsError(f"事実の表 {name} の行 {id} は列 {col} を持たない")
    return found[col]


def column(name: str, col: str) -> dict[str, Any]:
    """列 `col` を持つ行の `id` → 値（表の並び）。列を持たない行（任意の列）は含まない。"""
    t = table(name)
    _require_columns(t, [col])
    return {r["id"]: r[col] for r in t.rows if col in r}


def _limits_ref_errors(name: str, col: str, prefix: str, values: list[tuple[str, Any]], policy_names: set[str]) -> list[str]:
    return [f"{name}:{rid} の {col} {v!r} の方針 {prefix}{v} が上限の設定に無い" for rid, v in values if f"{prefix}{v}" not in policy_names]


def _table_ref_errors(name: str, col: str, ref: str, values: list[tuple[str, Any]]) -> list[str]:
    other = ref.split("/", 1)[1]
    if location(other) != f"{ref}.json":
        return [f"{name} の列 {col} の ref {ref} の表は {location(other)} にある"]
    known = set(ids(other))
    return [f"{name}:{rid} の {col} {v!r} が表 {other} に無い" for rid, v in values if v not in known]


def ref_errors(name: str, policy_names: set[str] | None) -> list[str]:
    """列の `ref`（`limits#<接頭辞>` か `<保存先>/<表>`）の先に値があるかを確かめる。

    `policy_names` が None（上限の設定を読めない）なら `limits#` への参照は確かめない。
    読めない誤りは呼び出し側が 1 件で出しており、参照ごとに「無い」と重ねて出さないため。
    """
    t = table(name)
    return [e for col, decl in t.columns.items() for e in _column_ref_errors(t, col, decl.get("ref"), policy_names)]


def _column_ref_errors(t: Table, col: str, ref: str | None, policy_names: set[str] | None) -> list[str]:
    """列 1 つの `ref` の先に無い値。`ref` が無い列と、上限の設定を読めないときの `limits#` への参照は空。"""
    if not ref:
        return []
    values = [(r["id"], r[col]) for r in t.rows if col in r]
    if not ref.startswith(LIMITS_REF):
        return _table_ref_errors(t.name, col, ref, values)
    if policy_names is None:
        return []
    return _limits_ref_errors(t.name, col, ref.removeprefix(LIMITS_REF), values, policy_names)


def _coerce(value: str) -> Any:
    """シェルから渡された値を型へ直す（`true`・`false` は真偽、数字だけは整数、ほかは文字列）。"""
    if value in ("true", "false"):
        return value == "true"
    if re.fullmatch(r"-?[0-9]+", value):
        return int(value)
    return value


def parse_where(args: list[str]) -> dict[str, Any]:
    """シェルから渡された `列=値` を条件に直す（値の型は `_coerce`）。"""
    out: dict[str, Any] = {}
    for arg in args:
        if "=" not in arg:
            raise FactsError(f"条件は 列=値 で書く: {arg!r}")
        col, value = arg.split("=", 1)
        out[col] = _coerce(value)
    return out
