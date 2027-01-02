"""モジュールをまたぐ数の定数の規則（`shared-number`）: 最上位の大文字の数の定数のうち、ほかのモジュールが読むものを数える。

0 件にはできないので、件数をラチェットの基準と比べる（`ndf.checks.ratchet`）。文字列・真偽値・集まりの定数は数えない。
"""

from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from ndf.checks import astwalk, imports
from ndf.checks.facts import CONST, assigned_to
from ndf.checks.model import Finding, Scope, Source
from ndf.checks.smells import dotted

RULE = "shared-number"
# import が名前を束ねる囲み
SCOPES = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _is_number(node: ast.expr | None) -> bool:
    """数か、数だけの計算式（`-1`・`24 * 60`）か。"""
    if isinstance(node, ast.UnaryOp):
        return _is_number(node.operand)
    if isinstance(node, ast.BinOp):
        return _is_number(node.left) and _is_number(node.right)
    return isinstance(node, ast.Constant) and type(node.value) in (int, float)


def number_constants(tree: ast.Module) -> dict[str, int]:
    """最上位にある大文字の名前の数の定数 → 行。"""
    return {
        target.id: node.lineno
        for node in tree.body
        for target in assigned_to(node)
        if isinstance(target, ast.Name) and CONST.match(target.id) and _is_number(node.value)
    }


def foreign_names(src: Source, module: str) -> set[str]:
    """モジュールが読む、ほかのモジュールの名前（完全な名前）。import した名前と、import したモジュールの属性を集める。"""
    nodes = astwalk.nodes(src.tree)
    bound = {pair for node in nodes if isinstance(node, SCOPES) for pair in imports.bindings(node, module, src.is_package).items()}
    full: dict[str, set[str]] = defaultdict(set)
    for name, target in bound:
        full[name].add(target)
    found = {target for _, target in bound}
    for node in nodes:
        if isinstance(node, ast.Attribute):
            root, _, rest = dotted(node).partition(".")
            found |= {f"{target}.{rest}" for target in full[root]}
    return found


def shared(modules: Mapping[str, Source]) -> list[Finding]:
    """ほかのモジュールが読む数の定数。定数ごとに 1 件で、定義の行に付ける。"""
    readers: dict[str, set[str]] = defaultdict(set)
    for module, src in modules.items():
        for name in foreign_names(src, module):
            readers[name].add(src.rel)
    found = []
    for module, src in modules.items():
        for name, line in number_constants(src.tree).items():
            others = tuple(sorted(readers[f"{module}.{name}"] - {src.rel}))
            if others:
                detail = f"数の定数 {name} をほかのモジュールが読む（{'・'.join(others)}）。数を使う処理ごと 1 つのモジュールに置く"
                found.append(Finding(RULE, src.rel, line, detail, others))
    return found


def check(scope: Scope, _rules: dict[str, Any]) -> list[Finding]:
    return shared(scope.modules())
