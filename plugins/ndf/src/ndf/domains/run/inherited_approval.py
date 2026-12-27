"""承認済みの Issue から分けた Issue が、元の Issue の人の承認を引き継ぐかを決め、引き継いだことを本文に残す（#7253）。

引き継ぐのは、元の Issue の本文が次のどちらも満たすときだけである。分けた Issue の側の文は根拠にしない。

- 要求の承認か設計の承認への人の最後の回答が「承認する」で、回答を待つ行が無い（`approval_of`）
- この Issue を作りの Issue として挙げている（`lists_build`）。読む形は、`ndf run` が分けた理由の章（`REASON_HEADING`）の終わりに並ぶ Issue、
  見出しに「作りの Issue」のある章の箇条か表の行の最初の Issue、文の中の「作りの Issue（#12・#13）」の 3 つである（「作りの子」も同じ）

元の Issue の候補は管理先が返す（`Tracker.naming_issues`）。引き継ぐのは作り始める前の承認だけで、取り返しのつかない操作とリリースの承認は、
それぞれの所で今までどおり人に聞く。引き継いだ Issue をさらに分けたときは、残した章から元の承認をたどる。
"""

from __future__ import annotations

import re
from collections.abc import Collection
from typing import NamedTuple, Optional

from ndf.core import issue_body, tracker
from ndf.core.issue_sections import HEADING as CRITERIA
from ndf.domains.run import criteria_marks, design_gate, design_move, leftover, requirement_gate, start_conditions
from ndf.domains.run.flow import Job

# 引き継いだことを書く本文の章。`## ndf run` で始め、人の書き換えと見分ける（`leftover.NDF_HEADINGS`）
HEADING = "## ndf run が引き継いだ要求の承認"
# 引き継いだ承認を残す記録の項目
KEY = "inherited_approval"
# `ndf run` が分けた理由と分けた Issue を書く、元の Issue の本文の章（`split` が書く）
REASON_HEADING = "## ndf run が分けた理由"
NO_STAMP = "回答者と日時の記録なし"
_ORIGIN, _APPROVED = "引き継いだ元の Issue", "引き継いだ承認の記録"

_ANSWERS = "|".join((issue_body.APPROVE, issue_body.CHANGE, issue_body.DROP))
_STAMP = r"(?P<stamp>[^（）]*・(?P<at>\d{4}-\d{2}-\d{2}[^（）]*))"
# チェックの付いた行の後ろの回答と、`## 進行` に写した回答の行（`queue.decisions.apply_answer` が書く）
_TICKED = re.compile(rf"（(?P<option>{_ANSWERS}): {_STAMP}）")
_SAID = re.compile(rf"^[-*]\s+(?P<option>{_ANSWERS}):\s*(?P<asked>.*?)（{_STAMP}）")
# チェックが付いていても、人の回答ではない行
_NOT_SAID = (requirement_gate.WITHDRAWN, design_move.REPLACED, f"（{issue_body.REFEREE_DECIDED}: ")

_REF = rf"(?:https?://[^\s（）()、,]+/issues/\d+|[\w.-]+/[\w.-]+#\d+|{tracker.TICKET_MARK_FORMS}\d+|(?<![\w/])#\d+)(?!\d)"
_BUILD = r"作りの ?(?:Issue|子)"
_BUILD_HEADING = re.compile(rf"^#+\s.*{_BUILD}")
_BUILD_TEXT = re.compile(rf"{_BUILD}\s*[（(:：]?\s*({_REF}(?:\s*[・、,]?\s*{_REF})*)")
_ITEM = re.compile(rf"^\s*(?:[-*|]|\d+\.)\s.*?({_REF})")
# 分けた理由の文の終わりに並ぶ、起票した Issue。理由の文の中で触れただけの Issue は読まない
_PARTS = re.compile(rf"({_REF}(?:,\s*{_REF})*)\s*$")


class Approval(NamedTuple):
    """人の承認。`issue` は承認された Issue、`name` は承認の名前、`stamp` は回答者と日時。"""

    issue: str
    name: str
    stamp: str


class _Answer(NamedTuple):
    at: str
    refused: bool
    name: str
    stamp: str


def inherits(job: Job, body: str) -> bool:
    """本文 `body` の Issue が、元の Issue の承認を引き継ぐか。引き継ぐなら、どの Issue のいつの承認かを本文と記録に残す。
    自身の要求か設計の承認の行がある Issue は、その行で決めるので引き継がない。"""
    if criteria_marks.has_requirement(body) or criteria_marks.has_design(body):
        return False
    if KEY not in job.data:
        found = _inherited(job)
        if found is None:
            return False
        job.outside.note_in_issue(job.number, HEADING, _inherited_text(found))
        job.save(**{KEY: found._asdict()})
        job.say(f"{found.issue} の{found.name}（{found.stamp}）を引き継いだ")
    return True


def _inherited(job: Job) -> Optional[Approval]:
    for origin in job.outside.naming_issues(job.number):
        if lists_build(origin.body, origin.forms) and (found := approval_of(origin.name, origin.body)) is not None:
            return found
    return None


def approval_of(issue: str, body: str) -> Optional[Approval]:
    """Issue `issue` の本文 `body` が受けている人の承認。最後の回答が「承認する」でないか、回答を待っていれば None。
    自身の承認が無ければ、前に引き継いだ承認。"""
    answers = _answers(body)
    if answers is None:
        return None
    if answers:
        last = max(answers)  # 同じ日時に食い違う回答があれば、承認でない方を採る
        return None if last.refused else Approval(issue, last.name, last.stamp)
    section = start_conditions.section_text(body, HEADING)
    found = None if section is None else re.search(rf"^- {_ORIGIN}: (\S+)\n- {_APPROVED}: ([^（]+)（([^（）]+)）$", section, re.MULTILINE)
    return None if found is None else Approval(*found.groups())


def _answers(body: str) -> Optional[list[_Answer]]:
    """本文に残る、要求か設計の承認への人の回答。着手の条件に回答を待つ行があれば None。

    着手の条件の行は、作った後の残りで書き直されるので、`## 進行` に写した回答も読む。"""
    answers = []
    for heading in (start_conditions.HEADING, CRITERIA):
        for line in _section_rows(body, heading):
            row = start_conditions.condition_of(line)
            name = None if row is None else _gate(row["text"])
            if row is None or name is None or any(mark in line for mark in _NOT_SAID):
                continue
            if row["checked"]:
                answers.append(_heard_answer(name, _TICKED.search(line)))
            elif heading == start_conditions.HEADING:
                return None
    for line in _section_rows(body, leftover.PROGRESS_SECTION):
        said = _SAID.match(line)
        name = None if said is None else _gate(said["asked"])
        if name is not None:
            answers.append(_heard_answer(name, said))
    return answers


def _section_rows(body: str, heading: str) -> list[str]:
    section = start_conditions.section_text(body, heading)
    return [] if section is None else section.splitlines()


def _gate(text: str) -> Optional[str]:
    """条件の文 `text` が求める、作り始める前の承認の名前。ほかの承認（取り返しのつかない操作など）なら None。"""
    if requirement_gate.is_requirement(text):
        return requirement_gate.NAME
    return design_gate.NAME if criteria_marks.mentions_design(text) else None


def _heard_answer(name: str, said: Optional[re.Match[str]]) -> _Answer:
    if said is None:  # 人が手でチェックだけを付けた行
        return _Answer("", False, name, NO_STAMP)
    return _Answer(said["at"], said["option"] != issue_body.APPROVE, name, said["stamp"])


def lists_build(body: str, forms: Collection[str]) -> bool:
    """本文 `body` が、`forms` のどれかの書き方の Issue を、作りの Issue として挙げているか。"""
    wanted = {form.lower() for form in forms}
    return any(ref.lower() in wanted for ref in _build_refs(body))


def _build_refs(body: str) -> list[str]:
    refs: list[str] = []
    heading = ""
    for line in body.splitlines():
        if re.match(r"#+\s", line):
            heading = line.strip()
            continue
        if heading == REASON_HEADING:
            hit = _PARTS.search(line)
        elif _BUILD_HEADING.match(heading):
            hit = _ITEM.match(line)
        else:
            hit = None
        for found in (hit, *_BUILD_TEXT.finditer(line)):
            if found is not None:
                refs += re.findall(_REF, found[1])
    return refs


def _inherited_text(found: Approval) -> str:
    return (
        f"- {_ORIGIN}: {found.issue}\n- {_APPROVED}: {found.name}（{found.stamp}）\n\n"
        "元の Issue の本文がこの Issue を作りの Issue として挙げているので、要求の承認を聞き直さずに作る。"
        "取り返しのつかない操作とリリースの承認は引き継がない。"
    )
