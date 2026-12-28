"""テストのファイルとコードの言語の見分け方と、Python のファイルが import する名前の読み取り。

テストのファイルの見分け方は領域の表 `test-files`、コードの言語は表 `languages` から読む。
"""

from __future__ import annotations

import ast
import fnmatch
from collections.abc import Mapping
from pathlib import PurePosixPath
from typing import Any

from ndf.contracts import facts

TABLE = "test-files"
# テストを支える役割（`conftest.py` など）。この役割の行はテストとして集めない（列 `role` を省いた行はテストそのもの）
SUPPORT_ROLE = "support"
PYTHON_SUFFIX = ".py"
# Python のパッケージを表すファイル。表 `test-files` に足すとリリースがすべての `__init__.py` を対象外に数えるので、表には置かない
PACKAGE_MARKERS = frozenset({"__init__.py"})


def is_test_file(path: str) -> bool:
    """表 `test-files` の役割 `test` の行（列 `role` を省いた行を含む）のどれか 1 つに当たればテストのファイル。"""
    p = PurePosixPath(path)
    for row in facts.rows(TABLE):
        if "role" in row and row["role"] == SUPPORT_ROLE:
            continue
        if row["where"] == "name" and fnmatch.fnmatchcase(p.name, row["pattern"]):
            return True
        if row["where"] == "dir" and row["pattern"] in p.parts[:-1]:
            return True
    return False


def imports_of(source: str, path: str) -> frozenset[str]:
    """Python のファイルが import する名前。`from a import b` は `a` と `a.b` の両方。構文の誤りは `SyntaxError`。

    相対の import（`from .conftest import X`）は、`path`（ファイルのパス）のパッケージから数えた名前にする（#5044）。
    """
    package = PurePosixPath(path).parent.parts
    return frozenset(name for node in ast.walk(ast.parse(source)) for name in _imported(node, package))


def _imported(node: ast.AST, package: tuple[str, ...]) -> list[str]:
    """1 つのノードが import する名前（import でなければ空）。`package` はそのファイルのディレクトリ（相対の import の起点）。"""
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    base = _relative_base(node, package)
    if not base:
        return [a.name for a in node.names]
    if not node.module:
        return [f"{base}.{a.name}" for a in node.names]
    return [*(f"{base}.{a.name}" for a in node.names), base]


def _relative_base(node: ast.ImportFrom, package: tuple[str, ...]) -> str:
    """`from <base> import ...` の base。相対の import は `package` から `level - 1` 段上がった所に付ける。"""
    if not node.level:
        return "" if node.module is None else node.module
    up = node.level - 1
    parts = [*(package[: len(package) - up] if up else package), *([node.module] if node.module else [])]
    return ".".join(parts)


def code_language(path: str) -> Mapping[str, Any] | None:
    """表 `languages` の `code` の言語のうち、ファイル名の末尾に最も長い拡張子が当たる行。コードでなければ None。"""
    name = PurePosixPath(path).name
    found = [(len(e), r) for r in facts.rows("languages", code=True) for e in r["extensions"] if name.endswith(e)]
    return max(found, key=lambda f: f[0])[1] if found else None
