"""重なった・済んだ決めることの質問を、AI を呼ばずに見分ける（#7658）。判定は値を比べるだけで、外は読まない。

| 起きたこと | すること |
| --- | --- |
| 行の文が書き直され、同じ Issue の同じ承認（設計・要求）がもう一度質問になる | 先の質問を取り下げ、1 件にまとめる。元（題・本文・設計の PR の先頭のコミット）が同じなら、人へ出した資料を新しい質問へ付け替える |
| 元のどれかが変わっていた | 資料は付け替えず、先の質問の ID を残す。資料を書く AI に、前の資料と変わったものを渡す |
| Issue が閉じた・決まっていない行が消えた | 取り下げる |

設計の PR がマージ済みでも、取り下げない。設計の承認は、設計の PR をマージした後に求めることがあり、マージは承認の回答ではないためである。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Optional

from ndf.core import design_settings, issue_body
from ndf.domains.ask import files
from ndf.domains.ask.approval_proof import CONDITION
from ndf.domains.run import issue_trail, leftover, requirement_gate, start_conditions
from ndf.domains.run.start_conditions import DECIDE

DESIGN, REQUIREMENT = "design", "requirement"
# 承認の区分ごとの、質問の文に含まれる語
NAMES = {DESIGN: "設計", REQUIREMENT: "要求"}
# 質問の `decide` の項目: 資料の元の値・元が変わったので置き換えた先の質問の ID
BASIS, REPLACES = "basis", "replaces"
CONTENT, HEAD = "content", "head"
CLOSED, GONE = "対象の Issue が閉じた", "着手の条件に、決まっていないこの行がもう無い（決まったか、書き直された）"


def approval_kind(condition: str) -> Optional[str]:
    """決めることの行が問う承認の区分。設計の承認でも要求の承認でもなければ None（重なりを判定しない）。"""
    found = start_conditions.condition_of(f"- {condition}")
    if found is not None and "design" in found:
        return DESIGN
    return REQUIREMENT if requirement_gate.is_requirement(condition) else None


def material_body(body: str) -> str:
    """資料の元になる本文: 着手の条件・進行の章と `decide:` の行を除く。どれも承認の行と記録で、承認する中身ではない。"""
    for heading in (start_conditions.HEADING, leftover.PROGRESS_SECTION):
        body = issue_body.section_pattern(heading).sub("", body)
    rows = ((line, start_conditions.condition_of(line)) for line in body.splitlines())
    return "\n".join(line for line, found in rows if found is None or found["kind"] != DECIDE).strip()


def basis_of(title: str, body: str, head: Optional[str]) -> dict[str, Optional[str]]:
    """資料の元の値: 題と本文の内容の識別値と、設計の PR の先頭のコミット（設計の承認でなければ None）。"""
    return {CONTENT: issue_trail.content_digest(title, material_body(body)), HEAD: head}


def is_open_row(body: str, condition: str) -> bool:
    """本文の着手の条件に、決まっていない行 `condition` があるか。"""
    return start_conditions.same_text(condition) in start_conditions.unchecked_texts(body, {DECIDE})


def settled_reason(question: Mapping[str, Any], is_closed: bool, body: str) -> Optional[str]:
    """回答を待つ決めることの質問 `question` が、もう必要でない理由。必要なら None。ほかの所に届いた回答が本文に写っていれば、
    待っていた会話が読めるよう、その全文を添える（#7853）。"""
    condition = question[DECIDE][CONDITION]
    if not is_closed and is_open_row(body, condition):
        return None
    why, answer = CLOSED if is_closed else GONE, answer_in(body, condition)
    if answer is None:
        return why
    return f"{why}。Issue に写った先の回答: {files.said(answer)}（回答した人: {answer['by']}・回答した時刻: {answer['at']}）"


def answer_in(body: str, condition: str) -> Optional[dict[str, Any]]:
    """本文 `body` に写った、行 `condition` への人の回答（`option`・`note`・`by`・`at`）。`decisions.apply_answer` が `## 進行` に書いた行を読む。
    着手の条件の行にその回答のチェックが無ければ、前の回の回答なので None（#7853）。"""
    options = "|".join((issue_body.APPROVE, issue_body.CHANGE, issue_body.DROP))
    row = re.compile(rf"- ({options}): {re.escape(' '.join(condition.split()))}（(.*?)・(\d{{4}}-\d\d-\d\dT[^）\s]+)）(?: (.*))?")
    checked, progress = start_conditions.conditions_text(body), leftover.progress_of(body)
    if checked is None or progress is None:
        return None
    found = [m for line in progress.splitlines() if (m := row.fullmatch(line.strip())) and f"{m[1]}: {m[2]}・{m[3]}" in checked]
    return {"option": found[-1][1], "note": found[-1][4], "by": found[-1][2], "at": found[-1][3]} if found else None


def is_same_approval(earlier: Mapping[str, Any], question: Mapping[str, Any], body: str) -> bool:
    """先の質問 `earlier` が、新しい質問 `question` と同じ Issue の同じ承認で、行の文だけが書き直されたか。
    先の質問の行が本文に残っていれば、別の承認である。"""
    old, new = earlier[DECIDE], question[DECIDE]
    kind = approval_kind(new[CONDITION])
    is_same = old["issue"] == new["issue"] and kind is not None and approval_kind(old[CONDITION]) == kind
    return is_same and not is_open_row(body, old[CONDITION])


def is_reusable(earlier: Mapping[str, Any], question: Mapping[str, Any]) -> bool:
    """先の質問の資料を、AI を呼ばずに新しい質問へ付け替えてよいか。元を読めなかった質問は、同じと言えないので偽。
    承認すると書ける設定の値の行も資料に入っているので、その行が違えば付け替えない（#7711）。"""
    old, new = earlier[DECIDE], question[DECIDE]
    same = design_settings.told_lines(old) == design_settings.told_lines(new)
    return same and old.get(BASIS) is not None and old[BASIS] == new.get(BASIS)


def basis_changes(earlier: Mapping[str, Any], question: Mapping[str, Any]) -> list[str]:
    """先の質問の資料を作った時から変わった、資料の元。"""
    old, new = earlier[DECIDE].get(BASIS), question[DECIDE].get(BASIS)
    if old is None or new is None:
        return ["前の資料の元を読めていないので、何が変わったかは分からない"]
    told = [] if old[CONTENT] == new[CONTENT] else ["Issue の題か本文が変わった"]
    return told if old[HEAD] == new[HEAD] else [*told, f"設計の PR の先頭のコミットが {old[HEAD]} から {new[HEAD]} に変わった"]
