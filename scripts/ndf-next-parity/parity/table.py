"""機能の対応表（`features.json`）と直しの棚卸し（`fixes.json`）を読み、形を確かめ、一覧を引く。

形と書き方の決まりは同じディレクトリの `README.md` にある。入れ替え（S2）の確かめは、対応表の行の
`feature`・`to`・`not_built`・`trial` の 4 つのキーだけを読む。
"""

from __future__ import annotations

import functools
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

import jsonschema

HERE = Path(__file__).resolve().parent
# ファイルの名前 → スキーマ（schema.json）の $defs の名前
SHAPES = {"features": "features_file", "fixes": "fixes_file"}
# 実地の記録（field/records/*.json）と確かめる対象（field/targets.json）の形の名前 → $defs の名前（#3692）。
# `load` は SHAPES の名前を同じディレクトリの表として読むため、SHAPES とは分けて持つ
FIELD_SHAPES = {"observations": "observations_file", "targets": "targets_file"}
# fixes.json の部のうち、id を持つ部と、移行先（to）を持ちうる部
ID_PARTS = ("fixes", "regressions")
DESTINATION_PARTS = (*ID_PARTS, "intake")


def load(name: str) -> dict[str, Any]:
    """`<name>.json`（`features` か `fixes`）を読む。"""
    if name not in SHAPES:
        raise ValueError(f"知らない表: {name}")
    return _read(name)


def _read(name: str) -> Any:
    """同じディレクトリの `<name>.json` を読む。"""
    return json.loads((HERE / f"{name}.json").read_text(encoding="utf-8"))


@functools.cache
def _schema() -> dict[str, Any]:
    """`schema.json`。共有の値なので、呼び手は書き換えずに写してからキーを足す。"""
    return _read("schema")


def _schema_errors(name: str, doc: Any) -> list[str]:
    """`doc` の形の誤りを、`name` で始まる行で並べる。形は `name` を SHAPES・FIELD_SHAPES から引く。"""
    schema = {**_schema(), "$ref": f"#/$defs/{SHAPES.get(name) or FIELD_SHAPES[name]}"}
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    found = sorted(("/".join(str(p) for p in e.absolute_path) or "(最上位)", e.message) for e in validator.iter_errors(doc))
    return [f"{name}: {where}: {message}" for where, message in found]


def _duplicates(ids: list[str]) -> list[str]:
    return sorted(i for i, n in Counter(ids).items() if n > 1)


def _unknown_children(name: str, items: list[dict[str, Any]], locations: Mapping[str, Any]) -> list[str]:
    return [
        f"{name}: 移行先 {item['to']} が locations に無い（{item.get('id') or item.get('issue')}）"
        for item in items
        if "to" in item and item["to"] not in locations
    ]


def shape_errors(features: Any, fixes: Any) -> list[str]:
    """2 つの表の誤りを並べる。空なら合う。

    スキーマ（キー・値の形・`to` か作らない理由のどちらか 1 つ）に加え、id の重なり・`locations` に無い移行先・
    受け付けた不具合が指す対応表の行が無いことを数える。
    """
    errs = _schema_errors("features", features) + _schema_errors("fixes", fixes)
    return errs or _reference_errors(features, fixes)


def _reference_errors(features: Mapping[str, Any], fixes: Mapping[str, Any]) -> list[str]:
    """スキーマで表せない参照の誤り（id の重なり・`locations` に無い移行先・対応表に無い行を指す受け付け）。"""
    locations = features["locations"]
    rows = features["rows"]
    ids = [r["id"] for r in rows]
    errs = [f"features: id が重なる: {i}" for i in _duplicates(ids)]
    errs += [f"fixes: id が重なる: {i}" for i in _duplicates([f["id"] for part in ID_PARTS for f in fixes[part]])]
    errs += _unknown_children("features", rows, locations)
    for part in DESTINATION_PARTS:
        errs += _unknown_children(part, fixes[part], locations)
    return errs + _missing_rows(fixes["intake"], set(ids))


def _missing_rows(intake: list[dict[str, Any]], known: set[str]) -> list[str]:
    return [f"intake: #{i['issue']} の行 {i['row']} が対応表に無い" for i in intake if i["row"] is not None and i["row"] not in known]


def field_errors(records: Mapping[str, Any], targets: Any, features: Mapping[str, Any]) -> list[str]:
    """実地の記録のファイル（ファイル名 → 中身）と確かめる対象の誤りを並べる。空なら合う（#3692 の I1〜I4）。

    形の誤りがあれば、参照は確かめずに返す（`shape_errors` と同じ順）。誤りの行はファイル名で始まる。
    """
    errs = _schema_errors("targets", targets)
    for name, doc in records.items():
        errs += [f"{name}: {e}" for e in _schema_errors("observations", doc)]
    return errs or _field_reference_errors(records, targets, features)


def _field_reference_errors(records: Mapping[str, Any], targets: Mapping[str, Any], features: Mapping[str, Any]) -> list[str]:
    """対応表に無い行と、`targets.json` に無い不具合・機能を指す記録を並べる。"""
    known = {
        "row": ({r["id"] for r in features["rows"]}, "対応表"),
        "defect": ({d["issue"] for d in targets["defects"]}, "targets.json"),
        "feature": (set(targets["features"]), "targets.json"),
    }
    return [
        f"{name}: observations/{i}: {key} {o[key]} が {where} に無い"
        for name, doc in records.items()
        for i, o in enumerate(doc["observations"])
        for key, (values, where) in known.items()
        if key in o and o[key] not in values
    ]


class Entrypoint(NamedTuple):
    """エントリポイントの今の保存先と、移行後の保存先（移行先の子の locations）。作らない行は `after` が空。"""

    now: str
    to: str | None
    after: tuple[str, ...]
    conductor: bool


def entrypoints(features: Mapping[str, Any], *, conductor_only: bool = False) -> list[Entrypoint]:
    """エントリポイントの一覧。`conductor_only` なら conductor が直に打つものだけ。"""
    rows = [r for r in features["rows"] if r["kind"] == "entrypoint" and (r.get("conductor") or not conductor_only)]
    return [_entrypoint(r, features["locations"]) for r in rows]


def _entrypoint(row: Mapping[str, Any], locations: Mapping[str, Any]) -> Entrypoint:
    return Entrypoint(row["now"], row.get("to"), _destination(locations, row), bool(row.get("conductor")))


def _destination(locations: Mapping[str, Any], row: Mapping[str, Any]) -> tuple[str, ...]:
    """行の移行先の子の保存先。移行先（`to`）の無い行は空。"""
    to = row.get("to")
    return tuple(locations[to]) if to else ()


def _under(module: str, location: str) -> bool:
    """モジュール（`a.b.c`）が保存先（`src/a/b/` のディレクトリか `src/a/b/c.py` のファイル）にあるか。"""
    path = "src/" + module.replace(".", "/")
    if location.endswith("/"):
        return (path + "/").startswith(location)
    return path == location.removesuffix(".py")


def user_commands(features: Mapping[str, Any], commands: Mapping[str, str]) -> dict[str, list[str]]:
    """利用者が手で打つ今のコマンド → 移行先の子の保存先にあるサブコマンドの名前（まだ無ければ空）。

    `commands` はサブコマンドの表（`cli.COMMANDS`）。サブコマンドの名前は表に写さず、移行先の子の保存先にモジュールがある
    サブコマンドをこの表から引く。
    """
    by_child = features["locations"]
    found: dict[str, list[str]] = {}
    for r in features["rows"]:
        if not r.get("user_command"):
            continue
        found[r["now"]] = _commands_under(commands, _destination(by_child, r))
    return found


def _commands_under(commands: Mapping[str, str], locations: Sequence[str]) -> list[str]:
    """サブコマンドの表から、モジュールがいずれかの保存先の下にあるサブコマンドの名前を並べる。"""
    return sorted(cmd for cmd, module in commands.items() if any(_under(module, p) for p in locations))
