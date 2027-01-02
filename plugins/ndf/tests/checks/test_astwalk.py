"""構文木のノードの使い回し（`ndf.checks.astwalk`。#8177）。"""

from __future__ import annotations

import ast

from ndf.checks import astwalk, run
from ndf.checks.model import load_rules

SOURCE = """
@deco(1)
def f(a, *b, c: int = 2, **d) -> None:
    x[0] = [y for y in b if (z := y)]
    try:
        a.b.c += 1
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"{exc!r:>{a}}") from exc
    match a:
        case {"k": [1, *rest]}:
            return lambda q: q if q else {**d}
"""


def test_nodes_are_those_of_ast_walk_in_the_same_order_without_ctx():
    tree = ast.parse(SOURCE)
    expected = [n for n in ast.walk(tree) if not isinstance(n, ast.expr_context)]
    assert astwalk.nodes(tree) == expected  # 集めるとき
    assert astwalk.nodes(tree) == expected  # 使い回すとき
    assert astwalk.nodes(tree.body[0]) == [n for n in ast.walk(tree.body[0]) if not isinstance(n, ast.expr_context)]


def test_violations_are_found_again_when_the_collected_nodes_are_reused(plugin):
    """同じ木を使い回す 2 回目の検査も、1 回目と同じ違反を見つける。直したファイルを読み直せば消える。"""
    bad = "import yaml\n\n\ndef f(d):\n    return d.get('k', 1)\n"
    plugin.write("src/ndf/a.py", bad)
    rules = load_rules()
    scope = plugin.scope()
    first = run.check(scope, rules)
    assert {(f.rule, f.line) for f in first} == {("I3", 1), ("NDF502", 5)}
    assert run.check(scope, rules) == first
    plugin.write("src/ndf/a.py", "def f(d):\n    return d\n")
    assert run.check(plugin.scope(), rules) == []
    plugin.write("src/ndf/a.py", bad)
    assert run.check(plugin.scope(), rules) == first
