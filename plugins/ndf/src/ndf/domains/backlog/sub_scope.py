"""サブリポジトリ（`core/sub_repository`）の棚卸しが見てよい範囲（#7103）。

サブリポジトリの棚卸しは、流してよい範囲（`queue.scope`。`milestone:<題>` か `label:<名前>`）の中の Issue だけを見て、外の Issue へ書かない。
範囲で絞った候補の記録は、見た番号を metrics の `IN_SCOPE` に持ち、`ndf issues apply` が plan の番号と照らす。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.core import settings
from ndf.core.sub_repository import is_sub_repository

# 候補の記録の metrics の、見た Issue の番号のキー（範囲で絞らなければ項目が無い）
IN_SCOPE = "in_scope"


def stocktake_scope(main: Path, env: Mapping[str, str]) -> Optional[str]:
    """棚卸しが見てよい範囲（設定の値のまま）。サブリポジトリでないか、範囲を決めていなければ None（開いている Issue をすべて見る）。"""
    return chosen_scope(main, env) if is_sub_repository(main, env) else None


def chosen_scope(main: Path, env: Mapping[str, str]) -> Optional[str]:
    """流してよい範囲（設定の値のまま）。サブリポジトリかによらない。決めていなければ None。"""
    got = settings.Settings(main, main, env).resolve(settings.ISSUE_SCOPE)
    return None if got.scope == settings.DEFAULT else str(got.value)


def covered(scope: Optional[str], issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """棚卸しの形の Issue のうち、範囲 `scope` の中のもの。None なら絞らない。"""
    if scope is None:
        return issues
    kind, _, name = scope.partition(":")
    name = name.strip()
    return [i for i in issues if (i["milestone"] == name if kind == "milestone" else name in i["labels"])]


def outside_numbers(plan: Mapping[str, Any], keys: Iterable[str], inside: Iterable[int]) -> list[int]:
    """plan の並び `keys` が書く Issue のうち、見た番号 `inside` に無いもの。"""
    rows = [e for key in keys if isinstance(plan.get(key), list) for e in plan[key]]
    return sorted({e["number"] for e in rows if isinstance(e, dict) and isinstance(e.get("number"), int)} - set(inside))
