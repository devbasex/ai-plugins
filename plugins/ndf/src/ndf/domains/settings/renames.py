"""利用者の設定（`.ndf/`）のキーの改名（#3613）と削除（#4882）。改名表 `contracts/data/ndf-settings-renames.json` を読む。

改名表のうち、同じファイルの中でキーの名前と値を改める行と、その場で消す行だけを扱う。ブランチ戦略のセクションへ移す行と
移した後に消す行は `ndf project branch-strategy migrate` の受け持ちである。

行の読み取り・旧いキーの検出・停止理由の文は、下の層からも使うので `ndf.contracts.settings_renames` が持ち、ここは
同じ名前で渡して、中身を書き換える変換（`migrate`）を足す。この関数群は設定ファイルを読み書きせず、終了コードを持たない。
移行のコマンド（`ndf settings migrate`）・設定を読む側の止める検査・規約の規則 spec-decl が同じ関数を通して改名表を読む。
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from ndf.contracts.settings_renames import (
    EVERY,
    LegacyKey,
    Rename,
    container_of,
    expanded_positions,
    legacy_detail,
    legacy_keys,
    load,
    pointer_of,
    relpath,
    tokens,
)

__all__ = ["EVERY", "LegacyKey", "Rename", "legacy_detail", "legacy_keys", "load", "migrate", "relpath", "tokens"]


def _rename_in_place(obj: dict[str, Any], old: str, new: str) -> None:
    """`obj` のキー `old` を、元の並びの位置のまま `new` へ改める（同じ辞書を書き換え、参照を保つ）。"""
    items = list(obj.items())
    obj.clear()
    obj.update(((new if k == old else k), v) for k, v in items)


def _apply_row(row: Rename, out: dict[str, Any], patch: list[dict[str, Any]]) -> None:
    for old, new in list(expanded_positions(row, out)):
        parent = container_of(out, old)
        if new is None:
            patch += [
                {"op": "test", "path": pointer_of(old), "value": copy.deepcopy(parent[old[-1]])},
                {"op": "remove", "path": pointer_of(old)},
            ]
            del parent[old[-1]]
            continue
        if new[-1] in parent:
            continue  # 利用者が旧いキーと新しいキーの両方を書いた設定は、機械が選ばずに残す
        value = parent[old[-1]]
        patch += [
            {"op": "test", "path": pointer_of(old), "value": copy.deepcopy(value)},
            {"op": "move", "from": pointer_of(old), "path": pointer_of(new)},
        ]
        _rename_in_place(parent, old[-1], new[-1])
        if isinstance(value, str) and value in row.values and row.values[value] != value:
            patch += [
                {"op": "test", "path": pointer_of(new), "value": value},
                {"op": "replace", "path": pointer_of(new), "value": row.values[value]},
            ]
            container_of(out, new)[new[-1]] = row.values[value]


def migrate(file: str, data: Mapping[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """旧いキーを新しいキーへ、旧い値を新しい値へ変え、消す項目を除いた中身と、JSON Patch（RFC 6902）の操作の列。
    `data` は変えない。

    操作はキーの改名が `move`、値の対応が `replace`、削除が `remove` で、どの直前にも元の位置の今の値を持つ `test` を置く。
    表に無いキーと、`values` に無い値は変えない。
    """
    out = copy.deepcopy(dict(data))
    patch: list[dict[str, Any]] = []
    for row in load():
        if row.file == file:
            _apply_row(row, out, patch)
    return out, patch
