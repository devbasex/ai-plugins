"""共有の worktree の設定（`.ndf/worktree.json`）を使えるかの判断（純粋な関数。ファイルも git も触らない）。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

# 読める worktree の設定（`.ndf/worktree.json`）のバージョン
WORKTREE_VERSION = 1


def worktree_usable(data: Mapping[str, Any]) -> bool:
    """共有の worktree の設定 `data` を使えるか（バージョンが読めるバージョンか）。`ndf_settings.load` はこれが偽なら理由を添えて止める。"""
    return data.get("version") == WORKTREE_VERSION
