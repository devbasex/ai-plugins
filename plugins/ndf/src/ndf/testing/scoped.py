"""設定（`.ndf/project.json`）の `test` のセクションの読み方: 範囲だけを打つコマンドのキーと、範囲と対象 `paths` の判定。

コマンドを打たない。打つのは呼び出し元である。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ndf.adapters.paths import path_matches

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


def suite_paths(suite: Mapping[str, Any]) -> list[str]:
    """suite の対象 `paths`。書いていなければ空。"""
    return [p.removeprefix("./") for p in suite["paths"]] if "paths" in suite else []


def covers_any(suite: Mapping[str, Any], files: Sequence[str]) -> bool:
    """suite の対象が `files` のどれかを含むか。対象を書いていなければ全体を見るとみなす。"""
    paths = suite_paths(suite)
    return not paths or any(in_scope(f, paths) or path_matches(f, paths) for f in files)
