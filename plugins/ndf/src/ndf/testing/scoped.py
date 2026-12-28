"""設定（`.ndf/project.json`）の `test` のセクションの読み方: 範囲だけを打つコマンドのキーと、範囲の判定。

コマンドを打たない。打つのは呼び出し元である。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

SCOPE_KEY = "scope_command"


def ci_only(test: Mapping[str, Any]) -> bool:
    """設定の `test` のセクションがテストを CI に寄せる（`ci.only` が真）か。"""
    ci = test.get("ci")
    return isinstance(ci, dict) and ci.get("only") is True


def in_scope(path: str, scope: Sequence[str]) -> bool:
    """`path` が範囲（ファイルかディレクトリの並び）の中か。`.` は作業場所の全体。"""
    for loc in scope:
        base = loc.rstrip("/")
        if base in ("", ".") or path == base or path.startswith(base + "/"):
            return True
    return False
