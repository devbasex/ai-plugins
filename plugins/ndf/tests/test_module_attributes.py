"""NDF のコードが、読み込んだ NDF のモジュールに無い属性を参照しない（#6614 の受け入れ条件 3）。

CI の静的解析は ruff だけで、型の検査を掛けていない。ruff は `from ndf.x import mod` で読み込んだモジュールの
`mod.name` が実在するかを見ないので、#6602 の `discovered.read_read_discovered` は実行するまで落ちなかった。
型の検査を全体へ入れる代わりに、この形（NDF のモジュールの属性の参照）だけを、モジュールを読み込んで確かめる。
ファイルの中で同じ名前を変数へ束ねた所（関数の引数・代入）は、どちらを指すか分からないので見ない。
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path
from types import ModuleType

SRC = Path(__file__).resolve().parents[1] / "src"


def _modules(tree: ast.AST) -> dict[str, ModuleType]:
    """ファイルが読み込んだ NDF のモジュール（名前 → モジュール）。モジュールでない名前（関数・クラス）は入れない。"""
    out: dict[str, ModuleType] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module and node.module.split(".")[0] == "ndf":
            for alias in node.names:
                got = getattr(importlib.import_module(node.module), alias.name, None)
                if isinstance(got, ModuleType):
                    out[alias.asname or alias.name] = got
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname and alias.name.split(".")[0] == "ndf":
                    out[alias.asname] = importlib.import_module(alias.name)
    return out


def _rebound(tree: ast.AST) -> set[str]:
    """ファイルの中で変数として束ねた名前（代入・引数）。"""
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    return names | {a.arg for a in ast.walk(tree) if isinstance(a, ast.arg)}


def missing_attributes(path: Path) -> list[str]:
    """`path` の中の、読み込んだ NDF のモジュールに無い属性の参照（`行: モジュール.属性`）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules = _modules(tree)
    for name in _rebound(tree):
        modules.pop(name, None)
    return [
        f"{node.lineno}: {modules[node.value.id].__name__}.{node.attr}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in modules
        if not hasattr(modules[node.value.id], node.attr)
    ]


def test_NDF_のコードは読み込んだモジュールにある属性だけを参照する() -> None:
    found = {str(p.relative_to(SRC)): got for p in sorted((SRC / "ndf").rglob("*.py")) if (got := missing_attributes(p))}
    assert found == {}


def test_無い関数の呼び出しを見つける(tmp_path: Path) -> None:
    """#6614 と同じ形（読み込んだモジュールの無い関数を呼ぶ）を見つけ、変数へ束ねた同じ名前は見ない。"""
    path = tmp_path / "x.py"
    path.write_text(
        "from ndf.domains.run import discovered\n"
        "from ndf import values\n"
        "def f(hub):\n"
        "    discovered.read_counts(hub)\n"
        "    return discovered.read_read_discovered(hub)\n"
        "def g():\n"
        "    values = []\n"
        "    values.append(1)\n",
        encoding="utf-8",
    )
    assert missing_attributes(path) == ["5: ndf.domains.run.discovered.read_read_discovered"]
