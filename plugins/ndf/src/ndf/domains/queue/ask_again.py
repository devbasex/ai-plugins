"""設計の承認と要求の承認を取り直す理由（質問の `decide` の `reask`。#7774）。前に出した質問と本文を比べるだけで、外は読まない。

人へ出していない質問（オーガナイザーの受け付けで取り下げたもの）は、人から見て初めてのリクエストなので、前のリクエストと数えない。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any, Optional

from ndf.core import issue_body
from ndf.domains.ask import files, intake
from ndf.domains.queue import ask_overlap
from ndf.domains.run import design_gate, requirement_gate, start_conditions
from ndf.domains.run.start_conditions import DECIDE

REASK = "reask"
CONDITION = ask_overlap.CONDITION
_NAMES = {ask_overlap.DESIGN: "設計", ask_overlap.REQUIREMENT: "要求"}


def reask_of(earlier: Iterable[Mapping[str, Any]], question: Mapping[str, Any], body: str) -> dict[str, str]:
    """新しい質問 `question` が承認の取り直しなら、理由を持つ `decide` の項目。初めてのリクエストか、設計・要求の承認でなければ空。
    `earlier` は先に出した質問（出した順）、`body` は Issue の今の本文（読めなければ空）。"""
    kind = ask_overlap.approval_kind(question[DECIDE][CONDITION])
    if kind is None:
        return {}
    before = [q for q in earlier if _is_before(q, question, body, kind) and _reached_person(q)]
    if before:
        return {REASK: _reason_since(before[-1], question, body, _NAMES[kind])}
    if kind == ask_overlap.REQUIREMENT and (told := _told_in_body(question, body)) is not None:
        return {REASK: told}
    return {}


def _is_before(earlier: Mapping[str, Any], question: Mapping[str, Any], body: str, kind: str) -> bool:
    """先の質問 `earlier` が、同じ Issue の同じ承認を前に求めたものか。決まっていない別の行が本文に残っていれば、別の承認である。"""
    old, new = earlier[DECIDE], question[DECIDE]
    if old["issue"] != new["issue"] or ask_overlap.approval_kind(old[CONDITION]) != kind:
        return False
    if start_conditions.same_text(old[CONDITION]) == start_conditions.same_text(new[CONDITION]):
        return True
    return bool(body) and not ask_overlap.is_open_row(body, old[CONDITION])


def _reached_person(question: Mapping[str, Any]) -> bool:
    """質問が人へ出たか。受け付けで決着した質問は、決着の時刻までに人へ出ていたかで決める。"""
    settled = question.get("answer") or question.get(files.RETRACTED)
    return intake.shown(question, None if settled is None else datetime.fromisoformat(settled["at"]))


def _reason_since(before: Mapping[str, Any], question: Mapping[str, Any], body: str, name: str) -> str:
    """前の質問 `before` の決着ごとの、取り直す理由。"""
    changes = "。".join(_moved_since(before, question, body))
    if before["state"] == files.RETRACTED:
        return f"前に求めた{name}の承認は、承認されないまま取り下げた（{before[files.RETRACTED]['reason']}）。{changes}"
    if before["state"] != files.ANSWERED:
        return f"{name}の承認を求めた後、承認されないうちに承認の行が書き直された。{changes}"
    option, note = before["answer"]["option"] or issue_body.CHANGE, before["answer"]["note"]
    if option == issue_body.APPROVE:
        return f"前に求めた{name}の承認は、承認済みだった。{changes}"
    said = f"（{note}）" if note else ""
    return f"前に求めた{name}の承認への回答は「{option}」だった{said}。{changes}"


def _moved_since(before: Mapping[str, Any], question: Mapping[str, Any], body: str) -> list[str]:
    """前の質問の後に変わったこと。無ければ、変わっていないと書いた 1 文。"""
    old, new = (design_gate.pr_in(q[DECIDE][CONDITION]) for q in (before, question))
    moved = [] if None in (old, new) or old == new else [f"承認する設計の PR が {old} から {new} に変わった"]
    told = [*_changed_meaning(body, question), *moved, *ask_overlap.basis_changes(before, question)]
    return told or ["承認する中身は、前に求めたときから変わっていない"]


def _changed_meaning(body: str, question: Mapping[str, Any]) -> list[str]:
    """要求の承認の材料に `ndf run` が残した、前の承認から変わったこと（#7076）。"""
    if not requirement_gate.is_requirement(question[DECIDE][CONDITION]):
        return []
    why = requirement_gate.changed_since_approval(body)
    return [] if why is None else [f"受け入れ条件か決めることの意味が変わった: {why}"]


def _told_in_body(question: Mapping[str, Any], body: str) -> Optional[str]:
    """前の質問がこのマシンに残っていないときの、本文から分かる取り直しの理由。"""
    past = requirement_gate.answered_before(body, question[DECIDE][CONDITION])
    changed = _changed_meaning(body, question)
    if past is None and not changed:
        return None
    first = "前に要求の承認を求めている" if past is None else f"前に求めた要求の承認に回答がある（{past}）"
    return "。".join([first, *changed])
