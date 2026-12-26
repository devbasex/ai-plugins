"""`ndf run` の、Issue の受け入れ条件を AI が見直す工程（`review_criteria`。#7034）。`steps.ACTIONS` から選ばれる。

変えるファイルの数の見積もり（`split`）とテストを書く工程の前に置き、後の工程は見直した後の条件を読む。
`standard`・`strict` ではいつも見直す。`prototype` の工程の定義は確かめられない文の語（`unclear`）を持ち、受け入れ条件が、
ほかの章の箇条書きの数以下か（`criteria_edits.outnumbered`。#7199）、その語を含む条件があるときだけ見直す。`light`・`hotfix` の定義にはこの工程が無い。

読むだけの AI が、行ごとの直し（`edits`）と人にしか決められない点（`questions`）を返し、本文はスクリプトが書く。

- 意味を変えない直しは本文の行に当て、直した所を本文の章に残す（`criteria_edits`）
- 意味を変える直し（`changes_meaning`）は当てず、`questions` と一緒に `## 着手の条件` の `decide:` の行にして人へ質問し、
  条件待ちで止まる（`claims.ADDED_WAITS`。`ndf supervisor` は失敗に数えずに回答を待つ）。回答の後はこの工程から続き、決まったとおりに直す

マージ済みの PR の残りを作る続きの回（記録の `before`）では見直さない。前の回が見直した条件で作り始めているためである。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.domains.run import claims, criteria_edits, leftover, start_conditions
from ndf.domains.run.criteria_edits import Edit, one_line
from ndf.domains.run.flow import Job, definition_file
from ndf.domains.run.outside import NO_COMMENTS, Failed

# 見直しの結果を残す記録の項目: `edits`（直しの件数）・`asked`（人へ問うた `decide:` の行の文）
KEY = "criteria_review"
# 工程の定義の、確かめられない文の語。あれば、受け入れ条件がほかの章の箇条書きの数以下か、語を含む条件があるときだけ見直す
UNCLEAR = "unclear"


def review_criteria(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """受け入れ条件を AI に見直させ、直しを Issue の本文へ書く。人へ問うことが残れば、回答を待って止まる。"""
    body = job.outside.issue(job.number)["body"].removesuffix(NO_COMMENTS)
    _refuse_unanswered(body, job.data[KEY]["asked"] if KEY in job.data else [])
    if job.data.get("before") or not _needs_review(step, body):
        job.skip()
        return
    rows = criteria_edits.editable_rows(body)
    listed = "\n".join(f"{i}. {text}" for i, text in enumerate(rows, start=1)) or "（無い）"
    prompt = job.prompt(step, rows=listed, note=criteria_edits.NOTE_HEADING)
    answer, spent, account = job.outside.decide(prompt, job.main, step, definition_file(step["schema"]))
    job.charge(spent, account)
    edits, questions = sorted_answer(rows, answer)
    questions = _not_asked(body, questions)
    if edits or questions:
        job.outside.revise_criteria(job.number, edits, questions)
    job.save(**{KEY: {"edits": len(edits), "asked": questions}})
    job.say(f"受け入れ条件を見直した: 直した所 {len(edits)} 件・人へ問うこと {len(questions)} 件")
    if questions:
        raise _waiting(questions)


def _needs_review(step: Mapping[str, Any], body: str) -> bool:
    if UNCLEAR not in step or criteria_edits.outnumbered(leftover.authored_text(body)):
        return True
    return any(word in text for text in criteria_edits.editable_rows(body) for word in step[UNCLEAR])


def sorted_answer(rows: Sequence[str], answer: Mapping[str, Any]) -> tuple[list[Edit], list[str]]:
    """AI の回答を、本文へ当てる直しと、人へ問う `decide:` の行の文に分ける。`rows` は AI に見せた条件の文。
    一覧に無い番号の直しと、文の変わらない直しは捨てる。"""
    edits, questions = [], []
    for given in answer["edits"]:
        row, new, why = given["row"], one_line(given["text"]), one_line(given["why"])
        if row is not None and (row > len(rows) or rows[row - 1] == new):
            continue
        old = None if row is None else rows[row - 1]
        if given["changes_meaning"]:
            change = f"に「{new}」を足すか" if old is None else f"「{old}」を「{new}」に変えるか"
            questions.append(_decide_line(f"受け入れ条件{change}", why))
        else:
            edits.append(Edit(old, new, why))
    questions += [_decide_line(one_line(q["ask"]), one_line(q["why"])) for q in answer["questions"]]
    return edits, questions


def _decide_line(ask: str, why: str) -> str:
    return start_conditions.same_text(f"{start_conditions.DECIDE}: {ask}（理由: {why}）")


def _not_asked(body: str, questions: Sequence[str]) -> list[str]:
    """`questions` のうち、本文の `## 着手の条件` にまだ無いもの（回答の済んだ行は、後ろに回答者と時刻が続く）。"""
    known = [start_conditions.same_point(c["text"]) for c in start_conditions.read_conditions(body)]
    return [q for q in dict.fromkeys(questions) if not any(k.startswith(start_conditions.same_point(q)) for k in known)]


def _refuse_unanswered(body: str, questions: Sequence[str]) -> None:
    """前の回で問うた `questions` に回答の無いものが残れば、AI を呼ばずに待ちへ戻る。"""
    waiting = {c["text"] for c in start_conditions.read_conditions(body) if not c["checked"]}
    if left := [q for q in questions if q in waiting]:
        raise _waiting(left)


def _waiting(questions: Sequence[str]) -> Failed:
    return Failed(f"{claims.ADDED_WAITS}: {' / '.join(questions)}")
