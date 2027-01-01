"""質問と検証リクエストを 1 行で指す文（#7576）。全文の見せ方（`brief`）と hook が、頼んでいることの名前を共有する。

hook の経路から読むので、標準ライブラリと `files` だけを使う。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional

from ndf.domains.ask import files

# 依頼の 4 項目と読む資料の項目（#7572）
ASKS_FOR, TARGET, BACKGROUND, HAPPENS_NEXT, MATERIALS = "asks_for", "target", "background", "happens_next", "materials"
# 依頼の 6 見出しの形が持つ 3 つの欄（見せる順）と見出し、それが置き換える前の形の欄（#7795）
PREMISE, PROBLEM, TO_DECIDE = "premise", "problem", "to_decide"
SUBJECT = {PREMISE: "前提", PROBLEM: "課題", TO_DECIDE: "決めたいこと"}
BLOCKED, PURPOSE = "blocked", "purpose"
# 何を決めるかの 1 文。通知の題に使う任意の項目（#7980）
HEADLINE = "headline"
# 推奨の項目
RECOMMENDATION = "recommendation"
# 前の形の欄 → 代わりに書く欄
REPLACED_BY = {BACKGROUND: PREMISE, BLOCKED: PROBLEM, PURPOSE: TO_DECIDE}
_APPROVAL, _CHOICE, _WORK = "承認", "選択", "作業"


def is_headed(part: Mapping[str, Any]) -> bool:
    """質問か、検証リクエストのリクエスト `part` が、3 つの欄のそろった依頼の 6 見出しの形か。"""
    return all(name in part for name in SUBJECT)


def is_approval(question: Mapping[str, Any]) -> bool:
    return question.get(ASKS_FOR) == "approval"


def asks_label(question: Mapping[str, Any]) -> Optional[str]:
    """頼んでいることの名前。4 項目の無い前の形の質問では None。"""
    if question.get("kind") == files.VERIFICATION:
        return _WORK
    if ASKS_FOR not in question:
        return None
    return _APPROVAL if is_approval(question) else _CHOICE


def waiting_line(question: Mapping[str, Any], chars: int) -> str:
    """短い ID・頼んでいること・1 行の要約。要約は `chars` 字までにする。"""
    label = asks_label(question)
    held = "（受け付けで捌くのを待つ）" if files.in_intake(question) else ""
    text = question["request"]["title"] if question.get("kind") == files.VERIFICATION else question["question"]
    line = " ".join(text.split())
    short = line if len(line) <= chars else f"{line[: chars - 1]}…"
    return f"{files.short_id(question['id'])} {'質問' if label is None else label}{held}: {short}"
