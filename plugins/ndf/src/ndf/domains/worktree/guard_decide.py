"""共有の worktree の設定（`.ndf/worktree.json`）を使えるかの判断（純粋な関数。ファイルも git も触らない）。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Iterable

from ndf import values
from ndf.core import json_pointer

# 読める worktree の設定（`.ndf/worktree.json`）のバージョン
WORKTREE_VERSION = 1


def worktree_usable(data: Mapping[str, Any], rows: Iterable[Mapping[str, Any]]) -> bool:
    """共有の worktree の設定 `data` を使えるか（バージョンが読めるバージョンで、ブランチ戦略へ移した旧いキーが残っていない）。

    `rows` は改名表の行の並び。`ndf_settings.load` はこれが偽なら理由を添えて止め。
    """
    if data.get("version") != WORKTREE_VERSION:
        return False
    olds = (r.get("old") for r in rows if isinstance(r, Mapping) and r.get("file") == "worktree" and values.concerns_section(r))
    return not any(isinstance(old, str) and json_pointer.has(data, old) for old in olds)
