"""保存先の表（`locations`・`ndf-files`）から、起点からの相対パスを引く。

表の列 `path` を読むのはこのモジュールだけで、`ndf.core.places` もここを呼ぶ。起点（列 `root`）は扱わず、列 `env` は名前を返すだけで値を読まない。
標準ライブラリと `ndf.identity` だけを読むので、`ndf.core.places` を読めない所（層の下の `ndf.contracts`・`ndf.adapters` と、
`jsonschema` を読めない hook のエントリポイント）からも呼べる。表の形は `ndf check` の規則 `facts` が確かめるので、ここでは確かめない。
"""

from __future__ import annotations

import json
from functools import cache
from typing import Any

from ndf.identity import ROOT

# コントラクトの表の保存先（プラグインの根の下。`ndf.contracts` も同じ値を既定にする）
CONTRACTS_DIR = ROOT / "contracts"


class UnknownPlace(LookupError):
    """保存先の表に行が無い。"""


@cache
def _rows(table: str) -> dict[str, dict[str, Any]]:
    """表 `table` の行（id → 行）。1 プロセスに 1 回だけ読む。"""
    raw = json.loads((CONTRACTS_DIR / "domains" / f"{table}.json").read_text(encoding="utf-8"))
    return {row["id"]: row for row in raw["rows"]}


def _row(table: str, row: str) -> dict[str, Any]:
    rows = _rows(table)
    if row not in rows:
        raise UnknownPlace(f"保存先の表 {table} に {row!r} が無い")
    return rows[row]


def rel(name: str) -> str:
    """表 `locations` の行 `name` の、起点からの相対パス。"""
    return _row("locations", name)["path"]


def file_rel(row: str) -> str:
    """表 `ndf-files` の行 `row` の、保存先の起点からの相対パス（`<locations の path>/<ndf-files の path>`）。"""
    found = _row("ndf-files", row)
    return f"{rel(found['location'])}/{found['path']}"


def name_in_place(row: str) -> str:
    """表 `ndf-files` の行 `row` の、保存先からの相対パス。"""
    return _row("ndf-files", row)["path"]


def env_of(name: str) -> str | None:
    """表 `locations` の行 `name` を差し替える環境変数の名前。列 `env` が無ければ None。"""
    return _row("locations", name).get("env")
