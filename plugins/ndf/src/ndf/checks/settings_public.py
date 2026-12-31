"""規則 `settings-public`: 公開の設定に置く理由の無いキーと、置き分けの基準で定数か内部の設定に当たると形で分かるキーを落とす（#7719）。

見るのは理由（注釈 `x-ndf` の `public`）の有無と、キーの形だけである。書いた理由が正しいかは、レビューで見る。
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping
from typing import Any

from ndf import contracts
from ndf.checks.model import Finding, Scope
from ndf.checks.spec_model import opt
from ndf.checks.upgrades import schema_rel
from ndf.core import settings

RULE = "settings-public"
FACT = "fact"
# 公開の設定に置く理由の種類（`public` の値）
KINDS = (settings.GUARD, FACT, "choice", "environment")


def _value_shapes(schema: dict[str, Any], defs: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    """`$ref`・`anyOf`・`oneOf` をたどった値の形。値が無いこと（`null`）だけの形は除く。"""
    if "$ref" in schema:
        schema = {**defs[schema["$ref"].rpartition("/")[2]], **{k: v for k, v in schema.items() if k != "$ref"}}
    branches = [*opt(schema, "anyOf"), *opt(schema, "oneOf")]
    for branch in branches:
        yield from _value_shapes(branch, defs)
    if not branches and schema.get("type") != "null":
        yield schema


def _takes_numbers(shapes: Iterable[dict[str, Any]]) -> bool:
    """数だけを取る形か。"""
    types: set[str] = set()
    for shape in shapes:
        kind = opt(shape, "type", "")
        types |= {kind} if isinstance(kind, str) else set(kind) - {"null"}
    return bool(types) and types <= {"integer", "number"}


def _has_one_value(shapes: Iterable[dict[str, Any]]) -> bool:
    """選べる値が 1 つだけか。"""
    values: list[Any] = []
    for shape in shapes:
        if "const" not in shape and "enum" not in shape:
            return False
        values += [shape["const"]] if "const" in shape else shape["enum"]
    return len({settings.choice_name(v) for v in values if v is not None}) == 1


def _is_gone(key: str, gone: Collection[str]) -> bool:
    """`key` か、その上のキーが、外したキーか。"""
    parts = key.split(".")
    return any(".".join(parts[:n]) in gone for n in range(1, len(parts) + 1))


def reasons(found: settings.Definition, defs: Mapping[str, Any], gone: Collection[str]) -> list[str]:
    """キー 1 つが落ちる理由と直し方。`defs` はそのファイルのスキーマの `$defs`、`gone` は外したキーの名前。"""
    rules, shapes = found.rules, list(_value_shapes(found.schema, defs))
    guarded = rules.class_ in (settings.GUARD, settings.COMMAND)
    has_default = rules.default_from is not None or found.schema.get("default") is not None
    out = []
    if rules.public not in KINDS:
        out.append(
            f"公開に置く理由が無い。x-ndf の public に {'・'.join(KINDS)} のどれかを書く。どれにも当たらなければ公開の設定に置かない"
        )
    elif (rules.public == settings.GUARD) != guarded:
        out.append(
            f"守りの区分と合わない（public は {rules.public}、class は {rules.class_}）。public の guard は、class が guard か command のキーだけに書く"
        )
    if _has_one_value(shapes):
        out.append("選べる値が 1 つだけなので、定数に当たる。使う所の定数にする")
    if _takes_numbers(shapes) and rules.public in KINDS and rules.public != settings.GUARD:
        if rules.public == FACT and has_default:
            out.append(
                "どのプロジェクトでも動く既定がある数なので、固有の事実でない。public を choice か environment にするか、内部の設定か定数にする"
            )
        elif not rules.trouble or not rules.trouble.strip():
            out.append("利用者が数を選ぶ手がかりが無い。x-ndf の trouble に、この設定が効く困りごとを書く")
    if _is_gone(found.key, gone):
        out.append("一度外したキーである。外した理由を contracts/data/ndf-settings-renames.json で確かめ、公開に戻すなら、その行を消す")
    return out


def check(scope: Scope, _rules: dict[str, Any]) -> list[Finding]:
    """公開の設定のキーごとの理由を指摘にする。設定のスキーマを配らないプラグインには当てない。"""
    where = {scope.plugin_rel(src): src for src in scope.sources}
    if not any(rel.startswith(f"{contracts.DEFAULT_DIR.name}/schemas/ndf-settings/") for rel in where):
        return []
    gone = settings.gone_keys()
    return [
        Finding(RULE, schema_rel(where, found.file), 1, f"設定のキー {key}: {why}")
        for key, found in settings.definitions().items()
        for why in reasons(found, opt(settings.file_schema(found.file), "$defs", {}), gone)
    ]
