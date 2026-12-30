"""要求の承認（#7075）: `## 着手の条件` の行 `decide: 要求の承認` と、承認の質問に出す材料の章。本文を読んで文を返すだけの純粋な関数。

要求の承認は、Issue の受け入れ条件と「決めること」を対象にした、作り始める前の人の承認である。設計の PR を持たない。
「変更要求」の回答の後に聞き直すときは、行の文に回を添える（`decide: 要求の承認: 2 回目`）。前の回と同じ文にすると、`ndf supervisor` が
回答の済んだ質問と読んで、新しい質問を出さないためである。前の回の行は、回答の記録として残す。

`## 受け入れ条件` の同じ行（`criterion`）は、Issue の種類によらず要求の承認を求める目印である（#7077）。作る前の承認の要望と、設計の承認からの
移し替え（`design_move`）が書く。承認の質問は出さず、`ndf run` が材料をまとめて `## 着手の条件` の行を足してから出す。

材料の章（`HEADING`）には、受け入れ条件を写さない。質問を作るときに、本文の今の受け入れ条件から読む。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.core import issue_body
from ndf.domains.run import criteria_edits, start_conditions

NAME = "要求の承認"
# 承認の材料を書く章。`## ndf run` で始め、人の書き換えと見分ける（`leftover.NDF_HEADINGS`）
HEADING = "## ndf run がまとめた要求の承認の材料"
PURPOSE, KEPT, DECISION, MOCK = "何のために作るか", "変えないこと", "決めること", "画面のモック"
# 承認を取り直すときに、材料に添える理由（#7076）
CHANGED = "前の承認から変わったこと"
# 要求の承認の行に書く、承認の材料にする設計の PR の頭（#7077）
DESIGN = "材料の設計"
# 質問に出す受け入れ条件の頭
CRITERION = "受け入れ条件"
# 要求の承認へ移した設計の承認の行に、チェックと一緒に足す文（`design_move`）
REPLACED = "要求の承認に置き換えた"
# 設計書か画面モックを先に作るかの判定（`design_judge`）で必要でなくなった承認の行に、チェックと一緒に足す文（#7278）
WITHDRAWN = "設計書か画面モックを先に作るかの判定で、この承認は必要でなくなった"
# 取り下げた行か質問かを見分ける文。言い方を変える前（#7739）に書いた文にも、`WITHDRAWN` にも含まれる
WITHDRAWN_MARK = "先に作るかの判定で、この承認は必要でなくなった"
NO_MATERIAL = "承認の材料がまだ本文に無い。Issue を開いて読む"
_CONDITION = re.compile(rf"^{start_conditions.DECIDE}:\s*{NAME}(?::\s*\d+ 回目)?(?=$|[\s（(])")
# チェックが付いていても承認と読まない回答（行の後ろの `（<回答>: <回答者>・<時刻>）`）
_NOT_APPROVED = tuple(f"（{said}: " for said in (issue_body.CHANGE, issue_body.DROP, issue_body.REFEREE_DECIDED))
# 画面のモックの字下げ。本文の見出しや囲みと読まれず、桁もそろったまま出る
_INDENT = " " * 6


class Decision(NamedTuple):
    """人が要求と一緒に決めること 1 件。`pick` は推す案（決めることの文に入っていれば空）。"""

    ask: str
    pick: str
    why: str


def criterion(design: Optional[str] = None) -> str:
    """作り始める前に要求の承認を求める、受け入れ条件の行の文（#7077）。`design` は承認の材料にする設計の PR。"""
    return f"{start_conditions.DECIDE}: {NAME}" + (f"（{DESIGN}: {design}）" if design else "")


def is_requirement(condition: str) -> bool:
    """着手の条件の行の文 `condition` が要求の承認か。"""
    return _CONDITION.match(condition) is not None


def _written_rows(body: Optional[str]) -> list[dict[str, Any]]:
    return [c for c in start_conditions.read_conditions(body) if is_requirement(c["text"])]


def _rows(body: Optional[str]) -> list[dict[str, Any]]:
    """要求の承認の行。取り下げた行（`WITHDRAWN_MARK`）は、承認を求めていないので除く。"""
    return [c for c in _written_rows(body) if WITHDRAWN_MARK not in c["text"]]


def is_withdrawn(body: Optional[str]) -> bool:
    """本文に、取り下げた要求の承認の行があるか。"""
    return len(_written_rows(body)) > len(_rows(body))


def has_condition(body: Optional[str]) -> bool:
    """本文に要求の承認の行があるか（回答の有無によらない）。"""
    return bool(_rows(body))


def is_approved(body: Optional[str]) -> bool:
    """最後の要求の承認の行を、人が承認したか。「変更要求」・「作らない」の回答と、レフェリーが決めた記録は承認と読まない。"""
    rows = _rows(body)
    return bool(rows) and rows[-1]["checked"] and not any(mark in rows[-1]["text"] for mark in _NOT_APPROVED)


def open_condition(body: Optional[str]) -> Optional[str]:
    """回答を待っている要求の承認の行の文。無ければ None。"""
    rows = _rows(body)
    return rows[-1]["text"] if rows and not rows[-1]["checked"] else None


def answered_before(body: Optional[str], condition: str) -> Optional[str]:
    """要求の承認の行 `condition` より前の回の、回答のある最後の行の文。無ければ None。"""
    rows = [c["text"] for c in _rows(body) if c["checked"] and c["text"] != condition]
    return rows[-1] if rows else None


def next_condition(body: Optional[str]) -> str:
    """これから承認を求める行の文。回答を待つ行があればその文、前の回の回答か取り下げた行があれば次の回の文。"""
    count = len(_written_rows(body)) + 1
    first = f"{start_conditions.DECIDE}: {NAME}"
    return open_condition(body) or (first if count == 1 else f"{first}: {count} 回目")


def decision_row(text: str) -> str:
    """承認の材料の「決めること」の 1 行。"""
    return f"- {DECISION}: {text}"


def render_design_material(material: Mapping[str, Any], decisions: Sequence[Decision], heading: str) -> str:
    """設計の承認の材料の章 `heading`（#7278）。画面のモックは、設計の PR が実物を持つので書かない。"""
    line = criteria_edits.one_line
    rows = [
        f"- {PURPOSE}: {line(material['purpose'])}",
        *(f"- {KEPT}: {line(kept)}" for kept in material["kept_as_is"]),
        *(decision_row(_decision_text(d)) for d in decisions),
    ]
    return f"{heading}\n\n" + "\n".join(rows) + "\n"


def render_material(material: Mapping[str, Any], decisions: Sequence[Decision], changed: Optional[str] = None) -> str:
    """承認の材料の章。`material` は AI の回答（`review_criteria.schema.json` の `material`）、`decisions` は決めること、
    `changed` は承認を取り直す理由（取り直しでなければ None。#7076）。"""
    line = criteria_edits.one_line
    mock = "\n".join(f"{_INDENT}{row.rstrip()}" for row in material["mock"].strip("\n").splitlines())
    rows = [
        f"- {PURPOSE}: {line(material['purpose'])}",
        *([] if changed is None else [f"- {CHANGED}: {line(changed)}"]),
        *(f"- {KEPT}: {line(kept)}" for kept in material["kept_as_is"]),
        *(decision_row(_decision_text(d)) for d in decisions),
        f"- {MOCK}:\n\n{mock}",
    ]
    return f"{HEADING}\n\n" + "\n".join(rows) + "\n"


def _decision_text(decision: Decision) -> str:
    pick = f" → 推す案: {decision.pick}" if decision.pick else ""
    return f"{decision.ask}{pick}（理由: {decision.why}）"


def material_of(body: Optional[str]) -> Optional[str]:
    """本文の承認の材料の章の中身。無ければ None。"""
    return start_conditions.section_text(body, HEADING)


def changed_since_approval(body: Optional[str]) -> Optional[str]:
    """承認の材料に残した、承認を取り直す理由（`render_material` の `changed`）。無ければ None。"""
    head = f"- {CHANGED}: "
    return next((row.removeprefix(head) for row in _material_rows(body) if row.startswith(head)), None)


def _material_rows(body: Optional[str], heading: str = HEADING) -> list[str]:
    found = start_conditions.section_text(body, heading)
    return [] if found is None else found.splitlines()


def material_decisions(body: Optional[str], heading: str = HEADING) -> list[str]:
    """承認の材料の章 `heading` の「決めること」の行。"""
    return [row for row in _material_rows(body, heading) if row.startswith(f"- {DECISION}: ")]


def already_decided(body: Optional[str], ask: str, heading: str = HEADING) -> bool:
    """承認の材料の「決めること」に、`ask` がもうあるか（空白と句読点の違いは問わない）。"""
    head = start_conditions.same_point(f"{DECISION}: {ask}")
    return any(start_conditions.same_point(row.removeprefix("- ")).startswith(head) for row in _material_rows(body, heading))


def question_points(body: Optional[str], heading: str = HEADING) -> list[str]:
    """承認の質問に出す、章 `heading` の材料: 何のために作るか・本文の今の受け入れ条件・変えないこと・決めること・画面のモック。"""
    items: list[str] = []
    for row in _material_rows(body, heading):
        if row.startswith("- "):
            items.append(row.removeprefix("- "))
        elif items and row.strip():  # 画面のモックの続きの行
            items[-1] += f"\n{row.removeprefix(_INDENT)}"
    items = items or [NO_MATERIAL]
    criteria = criteria_edits.editable_rows("" if body is None else body) or ["本文に無い"]
    return list(dict.fromkeys([items[0], *(f"{CRITERION}: {text}" for text in criteria), *items[1:]]))
