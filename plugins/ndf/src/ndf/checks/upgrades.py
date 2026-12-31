"""規則 `settings-upgrades`: 設定のキーを足すか変えたら、新しいバージョンへの対応の項目か「対応は不要」のマーカーがあることを確かめる（#6855）。

- 項目（`contracts/upgrades/items/<ID>.json`）とマーカー（`contracts/upgrades/none/<名前>.json`）は、受け持つキーと、そのキーの定義の
  ダイジェストを `keys` に持つ。今の定義のダイジェストを持つものが 1 つも無いキーを違反にする。定義を変えるとダイジェストが変わるので、
  足したときと同じく、項目かマーカーの新しいファイルが必要になる
- 項目が済んだかを見るキー（`set_any`）は、リポジトリに置けて、この NDF にあるキーである。守りのキーを見る項目は、人の承認が必要

説明の文（注釈 `x-ndf` の `public` と `trouble` を含む）だけの変更は、利用者の対応を変えないのでダイジェストに入れない。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from ndf import contracts
from ndf.checks.model import Finding, Scope, Source
from ndf.core import settings, upgrades
from ndf.core.canonical_digest import sha256_of

RULE = "settings-upgrades"
SCHEMA = contracts.schema_path(RULE)
# ディレクトリ → 中のファイルの形
SHAPES = {upgrades.ITEMS: f"{SCHEMA}#/$defs/Item", upgrades.NONE: f"{SCHEMA}#/$defs/NoUpgrade"}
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


def keys_without_upgrade(keys: Mapping[str, str], covers: Iterable[Mapping[str, str]]) -> list[str]:
    """今のダイジェスト `keys` のうち、`covers` のどれも同じダイジェストで持たないキー。"""
    known = {(key, digest) for one in covers for key, digest in one.items()}
    return [key for key, digest in keys.items() if (key, digest) not in known]


def item_errors(item: Mapping[str, Any], definitions: Mapping[str, settings.Definition]) -> list[str]:
    """項目 1 件が見るキーの誤り。"""
    watched = [definitions.get(key) for key in (item["set_any"] if "set_any" in item else [])]
    if any(d is None or settings.REPO not in d.rules.scopes for d in watched):
        return ["set_any に、この NDF に無いキーかリポジトリに置けないキーがある"]
    if any(d is not None and d.rules.class_ == settings.GUARD for d in watched) and not item["approval"]:
        return ["守りのキーを見る項目は、人の承認が必要（approval を真にする）"]
    return []


def check(scope: Scope, rules: dict[str, Any]) -> list[Finding]:
    """項目とマーカーの形と、受け持ちの無いキーを指摘にする。項目を配らないプラグインには当てない。"""
    where = {scope.plugin_rel(src): src for src in scope.sources}
    if not any(rel.startswith(f"{contracts.DEFAULT_DIR.name}/{upgrades.ITEMS}/") for rel in where):
        return []
    definitions = settings.definitions()
    found, covers = [], []
    for folder, shape in SHAPES.items():
        for name, raw in upgrades.read_folder(folder).items():
            src = where[f"{contracts.DEFAULT_DIR.name}/{folder}/{name}.json"]
            errors = contracts.schema_errors(raw, shape)
            if not errors:
                covers.append(raw["keys"])
                errors = item_errors(raw, definitions) if folder == upgrades.ITEMS else []
            found += [Finding(RULE, src.rel, 1, e) for e in errors]
    keys = {key: definition_digest(d) for key, d in definitions.items()}
    for key in keys_without_upgrade(keys, covers):
        rel = schema_rel(where, definitions[key].file)
        detail = (
            f"設定のキー {key} を足したか変えたが、対応の項目も「対応は不要」のマーカーも無い。利用者が設定を直すか選ぶ変化なら "
            f"contracts/{upgrades.ITEMS}/<ID>.json、何もしなくてよいなら理由とともに contracts/{upgrades.NONE}/<名前>.json を足し、"
            f'keys に "{key}": "{keys[key]}" を書く'
        )
        found.append(Finding(RULE, rel, 1, detail))
    return found


def schema_rel(where: Mapping[str, Source], file: str) -> str:
    """設定のファイル `file` のスキーマの、リポジトリの根からのパス。集めたファイル `where` に無ければ、プラグインの下のパス。"""
    schema = f"{contracts.DEFAULT_DIR.name}/{definition_schema(file)}"
    return where[schema].rel if schema in where else schema


def definition_schema(file: str) -> str:
    """設定のファイル `file` のスキーマの、コントラクトの保存先からの相対パス。"""
    row = next(r for r in contracts.load_json("domains/ndf-files.json")["rows"] if r["path"] == file)
    return contracts.schema_path(f"ndf-settings/{row['id']}")
