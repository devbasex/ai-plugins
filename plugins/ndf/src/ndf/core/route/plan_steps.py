"""プランのステップのつながりをたどる・付け替える処理（`ndf.core.route` の行数の上限のため分けた。#4912）。"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ndf.contracts.routing import END
from ndf.core.route import launch_scripts

# ステップのルートのキー: 1 つのルートを持つキーと、場合 → ルートの対応表を持つキー（ステップを外すときに付け替える）
TARGET_KEYS = ("next", "on_fail", "resume")
TARGET_TABLE_KEYS = ("on_cause", "on_answer")


def _plain_next(found: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """ステップの id → 通常の遷移先（そのステップの `next`、無ければ並びの次。末尾は終了）。"""
    ids = [str(s["id"]) for s in found]
    return {i: str(s["next"]) if "next" in s else after for i, s, after in zip(ids, found, [*ids[1:], END])}


def _successors(found: Sequence[Mapping[str, Any]], drop: frozenset[str]) -> dict[str, str]:
    """外すステップの id → 代わりのルート（そのステップの `next`、無ければ並びの次。外すステップが続けば辿る）。"""
    plain = _plain_next(found)
    out: dict[str, str] = {}
    for i in (x for x in plain if x in drop):
        target = plain[i]
        while target in drop and target != i:
            target = plain[target]
        out[i] = target
    return out


def _moved(target: Any, moved: Mapping[str, str]) -> Any:
    """ルート `target` が外したステップなら代わりのルート、そうでなければそのまま。"""
    return moved[target] if target in moved else target


def _retarget(step: Mapping[str, Any], moved: Mapping[str, str]) -> dict[str, Any]:
    """ステップのルート（`next`・`on_fail`・`on_cause`・`on_answer`）のうち外したステップを代わりのルートへ置き換える。"""
    out = dict(step)
    for key in TARGET_KEYS:
        if key in out:
            out[key] = _moved(out[key], moved)
    for key in TARGET_TABLE_KEYS:
        if isinstance(out.get(key), Mapping):
            out[key] = {k: _moved(v, moved) for k, v in out[key].items()}
    return out


def without_steps(plan: Mapping[str, Any], ids: Iterable[str]) -> dict[str, Any]:
    """プランから `ids` のステップを外し、そこへ向かうルートを外したステップの続きへ付け替える。"""
    drop = frozenset(ids)
    found = list(plan["steps"])
    moved = _successors(found, drop)
    return {**plan, "steps": [_retarget(s, moved) for s in found if s["id"] not in drop]}


def may_read_pr_number(plan: Mapping[str, Any], start: str, writer: str) -> bool:
    """`start` から流すと、番号を保存する `writer` のステップを通らずに、PR の番号を読むステップへ進みうるか。

    番号を読むのは、引数が `launch_scripts.PR_NUMBER_FILE` を持つステップと、レビュー（`{{review}}`）のステップである。プランに無い
    `start` は、読みうるとみなす。
    """
    steps = {str(s["id"]): s for s in plan["steps"]}
    if start not in steps:
        return True
    plain = _plain_next(plan["steps"])
    seen, todo = {writer}, [start]
    while todo:
        sid = todo.pop()
        if sid in seen or sid not in steps:
            continue
        seen.add(sid)
        step = steps[sid]
        text = json.dumps(step, ensure_ascii=False)
        if launch_scripts.PR_NUMBER_FILE in text or "{{review}}" in text:
            return True
        todo.append(plain[sid])
        if "on_fail" in step:
            todo.append(step["on_fail"])
        for key in TARGET_TABLE_KEYS:
            if key in step:
                todo.extend(step[key].values())
    return False
