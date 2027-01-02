"""構文木の歩き方。1 回の検査ではどの規則も同じファイルの木を歩くので、ファイルの木（`ast.Module`）のノードは 1 回だけ集めて使い回す。

`ast.walk` と同じ順で返し、`ctx`（`Load`・`Store`・`Del`）だけを除く（位置も中身も持たず、読む規則が無い。ノードの約 3 割を占める）。
"""

from __future__ import annotations

import ast

# ファイルの木にノードの並びを置く属性の名前。木と一緒に捨てられるように木そのものへ置く（`_fields` に無いので、ほかの歩き方には出ない）
_KEPT = "_ndf_nodes"


def children(node: ast.AST) -> list[ast.AST]:
    """`node` の直の子（`ast.iter_child_nodes` と同じ順）。"""
    found: list[ast.AST] = []
    for name in node._fields:
        if name == "ctx":
            continue
        value = getattr(node, name, None)
        if isinstance(value, list):
            found += [v for v in value if isinstance(v, ast.AST)]
        elif isinstance(value, ast.AST):
            found.append(value)
    return found


def nodes(top: ast.AST) -> list[ast.AST]:
    """`top` とその下のノード。ファイルの木なら、2 回目からは集めた並びを返す（呼び手は並びと木を変えない）。"""
    kept = getattr(top, _KEPT, None)
    if kept is not None:
        return kept
    found = [top]
    for node in found:  # 足したノードも続けて読む（`ast.walk` と同じ幅優先）
        found += children(node)
    if isinstance(top, ast.Module):
        setattr(top, _KEPT, found)
    return found
