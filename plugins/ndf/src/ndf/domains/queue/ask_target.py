"""人に問う質問（計画の `asks`）と承認待ち（`approvals`）の対象。対象が替われば、同じ Issue でも新しい質問として知らせる（#8059）。

質問の文は AI が書き、同じことを問うときも言い回しが変わるので比べない。対象は、判断の AI が質問に添えた `asks_about`（決めることの行・承認する PR）と、
スクリプトが読んだ PR の先頭のコミット（設計のバージョン）で見分ける。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Optional

from ndf.domains.ask.approval_proof import CONDITION
from ndf.domains.queue.ask_overlap import HEAD
from ndf.domains.queue.events import PULL
from ndf.domains.run import design_gate, start_conditions

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 質問の項目: 対象。中身は、決めることの行の文・承認する PR の URL（`PULL`）・PR の先頭のコミット
SUBJECT = "asks_about"


def with_subjects(world: World, main: str, asks: Sequence[Mapping[str, Any]], before: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """判断の AI が返した質問 `asks` の対象をそろえたもの。`before` は計画にある先の質問。対象の無い質問は `asks_about` を持たない。"""
    return [_with_subject(world, main, ask, before) for ask in asks]


def _with_subject(world: World, main: str, ask: Mapping[str, Any], before: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    out = {k: v for k, v in ask.items() if k != SUBJECT}
    same = (a for a in before if a["issue"] == ask["issue"] and a.get("why") == ask.get("why"))
    earlier = next((a[SUBJECT] for a in same if a.get(SUBJECT)), {})
    found = _written_subject(ask.get(SUBJECT))
    if all(earlier.get(k) in (None, v) for k, v in found.items()):  # AI が書き落とした項目は、食い違いが無ければ先の質問から補う
        found = {**{k: earlier.get(k) for k in (CONDITION, PULL)}, **found}
    if not any(found.values()):
        return out
    pull = found.get(PULL)
    head = None if pull is None else _design_head(world, main, pull, earlier)
    return {**out, SUBJECT: {CONDITION: found.get(CONDITION), PULL: pull, HEAD: head}}


def _written_subject(subject: Optional[Mapping[str, Any]]) -> dict[str, str]:
    """AI が書いた対象のうち、値のあるもの。行の文は空白と古い形の違いをそろえる。"""
    if subject is None:
        return {}
    named = {k: str(subject[k]).strip() for k in (CONDITION, PULL) if subject[k]}
    return {k: start_conditions.same_text(v.removeprefix("- [ ] ")) if k == CONDITION else v for k, v in named.items()}


def _design_head(world: World, main: str, pull: str, earlier: Mapping[str, Any]) -> Optional[str]:
    """承認する PR `pull` の先頭のコミット。読めなければ、同じ PR の先の質問の値（読めないことを、替わったと知らせない）。"""
    found = design_gate.pull_of(pull)
    if found is None:
        return None
    try:
        return world.pull_head(*found)
    except Exception as exc:  # noqa: BLE001 外部コマンド: PR を読めなくても、質問は人へ出す
        print(f"{main} の質問が承認を求める {pull} の先頭を読めない（{type(exc).__name__}: {exc}）", file=sys.stderr, flush=True)
        return earlier.get(HEAD) if earlier.get(PULL) == pull else None


def ask_key(ask: Mapping[str, Any]) -> str:
    """質問 `ask` を見分けるキー（Issue の番号と対象）。対象が分からなければ番号だけ。"""
    if SUBJECT not in ask:
        return str(ask["issue"])
    return _row_key(ask["issue"], [ask[SUBJECT][k] for k in (CONDITION, PULL, HEAD)])


def approval_key(row: Mapping[str, Any]) -> str:
    """承認待ち `row` を見分けるキー（Issue の番号と、材料の PR・先頭のコミット）。"""
    material = row["approval"]
    return _row_key(row["issue"], [*(p for k in ("pulls",) if k in material for p in material[k]), material.get(HEAD)])


def _row_key(number: int, parts: Sequence[Optional[str]]) -> str:
    return "|".join([str(number), *("-" if part is None else part for part in parts)])
