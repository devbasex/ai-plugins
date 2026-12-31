"""設定のキーの定義のダイジェスト。定義が変わったかを、規則 `settings-upgrades`（#6855）と設定の決定の記録（#7718）が同じ値で比べる。

説明の文（注釈 `x-ndf` の説明だけの項目を含む）だけの変更は、ダイジェストに入れない。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ndf.core import settings
from ndf.core.canonical_digest import sha256_of

KEY_DIGEST_LEN = 12
# ダイジェストに入れない、説明だけの欄
PROSE = frozenset({"description", "description_en", "title", "$comment"})
# キーの注釈と、その中でダイジェストに入れない説明だけの項目（値ごとの意味 `choices` は、選ぶ人の対応を変えうるので入れる。#7719）
NOTES = "x-ndf"
EXPLAINING = settings.EXPLAINS - {"choices"}


def _schema_core(node: Any, defs: Mapping[str, Any], seen: tuple[str, ...] = ()) -> Any:
    """`$ref` をたどって置き換え、説明の欄を除いた写し。自分を指す定義は名前のまま残す。"""
    if isinstance(node, list):
        return [_schema_core(v, defs, seen) for v in node]
    if not isinstance(node, dict):
        return node
    ref = node.get("$ref")
    if isinstance(ref, str) and ref not in seen:
        node = {**defs[ref.rpartition("/")[2]], **{k: v for k, v in node.items() if k != "$ref"}}
        seen = (*seen, ref)
    if isinstance(node.get(NOTES), dict):
        node = _without_explanations(node)
    # `properties` の下はキーの名前なので、説明の欄と同じ名前のキーを落とさない
    return {
        k: {name: _schema_core(sub, defs, seen) for name, sub in v.items()} if k == "properties" else _schema_core(v, defs, seen)
        for k, v in node.items()
        if k not in PROSE or not isinstance(v, str)
    }


def _without_explanations(node: Mapping[str, Any]) -> dict[str, Any]:
    """注釈 `x-ndf` から説明だけの項目を除いた写し。残る項目が無ければ、注釈ごと除く。"""
    kept = {k: v for k, v in node[NOTES].items() if k not in EXPLAINING}
    return {**{k: v for k, v in node.items() if k != NOTES}, **({NOTES: kept} if kept else {})}


def definition_digest(found: settings.Definition) -> str:
    """キーの定義のダイジェスト。下の別のキー（`apart`）は、それぞれのキーが持つので除く。"""
    whole = settings.file_schema(found.file)
    schema = _schema_core(found.schema, whole["$defs"] if "$defs" in whole else {})
    if found.apart:
        schema = {**schema, "properties": {k: v for k, v in schema["properties"].items() if k not in found.apart}}
    return sha256_of(schema, KEY_DIGEST_LEN)
