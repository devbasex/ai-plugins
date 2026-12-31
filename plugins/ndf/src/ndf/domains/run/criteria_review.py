"""`ndf run` の、Issue の受け入れ条件を AI が見直す工程（`review_criteria`。#7034）。`steps.ACTIONS` から選ばれる。

変えるファイルの数の見積もり（`split`）とテストを書く工程の前に置き、後の工程は見直した後の条件を読む。
`standard`・`strict` ではいつも見直す。`prototype` の工程の定義は確かめられない文の語（`unclear`）を持ち、受け入れ条件が、
ほかの章の箇条書きの数以下か（`criteria_edits.outnumbered`。#7199）、その語を含む条件があるときだけ見直す。`light`・`hotfix` の定義にはこの工程が無い。

読むだけの AI が、行ごとの直し（`edits`）と人にしか決められない点（`questions`）を返し、本文はスクリプトが書く。

- 意味を変えない直しは本文の行に当て、直した所を本文の章に残す（`criteria_edits`）
- 意味を変える直し（`changes_meaning`）は当てず、`questions` と一緒に `## 着手の条件` の `decide:` の行にして人へ質問し、
  条件待ちで止まる（`claims.ADDED_WAITS`。`ndf supervisor` は失敗に数えずに回答を待つ）。回答の後はこの工程から続き、決まったとおりに直す

要求の承認が必要な Issue（`need_approval`）では、`prototype` でもいつも見直し、
人へ問うことを承認の材料にまとめて、`decide: 要求の承認` の行 1 つで人の承認を待つ（`requirement_gate`。#7075）。承認されるまで後の工程へ進まない。
承認した受け入れ条件と決めることのスナップショットを本文に残し、作り始める前に照らす。意味が変わっていれば、承認を取り直す（`requirement_snapshot`。#7076）。

フィーチャートグル `features.design_first` が On なら、始めに、設計書か画面モックを先に作るかを判定する（`design_judge`。#7261）。
先に作る Issue では、要求の承認を求めずに、人へ問うことを設計の承認の材料にまとめて残し、設計書か画面モックだけを作る回にする（`design_ahead`。#7278）。
設計の承認の後の回は、決まったとおりに条件を直して実装へ進む。先に作らない Issue に要求の承認を求めるかは、工程の定義の `design_first.requirement` で
決める（`prototype` は求めず、待っていた承認を取り下げる）。

マージ済みの PR の残りを作る続きの回（記録の `before`）では見直さない。前の回が見直した条件で作り始めているためである。
ただし、要求の承認の後に意味が変わっていれば、続きの回でも承認を取り直す。設計の承認を待つ Issue は、始めに要求の承認へ置き換えるので
（`design_move`。#7077）、設計の PR がマージ済みでも、続きの回で要求の承認を求める。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf import contracts
from ndf.adapters.github_pulls import pull_url
from ndf.domains.run import (
    claims,
    condition_route,
    criteria_edits,
    criteria_marks,
    design_ahead,
    design_gate,
    design_judge,
    design_move,
    inherited_approval,
    leftover,
    need_approval,
    requirement_gate,
    requirement_snapshot,
    start_conditions,
)
from ndf.domains.run.design_ahead import Stage
from ndf.domains.run.criteria_edits import Edit, one_line
from ndf.domains.run.flow import Job, definition_file
from ndf.domains.run.outside import Failed
from ndf.domains.run.requirement_gate import Decision

# 見直しの結果を残す記録の項目: `edits`（直しの件数）・`asked`（人へ問うた `decide:` の行の文）
KEY = requirement_snapshot.REVIEW_KEPT
# 工程の定義の、確かめられない文の語。あれば、受け入れ条件がほかの章の箇条書きの数以下か、語を含む条件があるときだけ見直す
UNCLEAR = "unclear"
# 承認の名前 → 設計の文書と実装の順序についての、材料をまとめる AI への指示
_ORDERS = {
    requirement_gate.NAME: "設計の文書だけの PR を先に出す・設計の承認を待つ、という条件は、承認の後にすぐ作るので、edits で作るものの条件に書き直す"
    "（意味を変える直しに数えない）",
    design_gate.NAME: "設計書か画面モックは、この見直しの後に作って、material と一緒に見せる。mock には「この後に作る」と書く",
}


def review_criteria(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """受け入れ条件を AI に見直させ、直しを Issue の本文へ書く。人へ問うことが残れば、回答を待って止まる。"""
    design_judge.judge_first(job, step)
    if _settle_before_coding(job, step):
        return
    issue = job.outside.issue(job.number)
    if design_move.is_waiting(issue["body"], left := _merged_unmet(job)):
        job.outside.replace_design(job.number, left)
        job.say("決まっていない設計の承認を、要求の承認に置き換えた")
        issue = job.outside.issue(job.number)
    body = issue["body"]
    _refuse_unanswered(job, body, job.data[KEY]["asked"] if KEY in job.data else [])
    changed = requirement_snapshot.changed_reason(job, step, body)
    named = _names_requirement(job, body)
    if job.data.get("before") and changed is None and not named:
        job.skip()
        return
    if not (named or need_approval.need_approval(job, step, {**issue, "body": body})):
        _review_alone(job, step, body)
        return
    # 材料をまとめる前に人が行を書いて承認した Issue は、承認の不要な Issue と同じに見直す
    if requirement_gate.material_of(body) is None and requirement_gate.is_approved(body) and changed is None:
        _review_alone(job, step, body)
    else:
        _review_for_approval(job, step, body, changed)
    if requirement_snapshot.snapshot_of(body) is None:  # ここへ進むのは承認の後だけ
        requirement_snapshot.keep_snapshot(job)


def _settle_before_coding(job: Job, step: Mapping[str, Any]) -> bool:
    """設計書か画面モックを先に作るかの判定で、要求の承認を求めない Issue の見直しを済ませたか（#7278）。求める Issue と、判定していない Issue なら偽。"""
    body, left = _issue_body(job), _merged_unmet(job)
    first = design_judge.follows_first(job, body, left)
    initial = not step[design_judge.STEP]["requirement"]
    judged = first or design_judge.KEY in job.data
    unasked = first or judged and initial and not criteria_marks.requirement_named(body)
    if not judged:
        return False
    # 見直しへ戻った理由（`VerdictChanged`）は、まだ始めていない実装の AI に、前の実装の直しとして渡さない
    fresh = {} if job.data.get("worktree") else {"feedback": None}
    job.save(**{design_ahead.UNASKED: unasked, design_ahead.DRAWING: False}, **fresh)
    gone = design_move.unneeded(body, first, initial)
    if any(gone):
        job.outside.withdraw_approvals(job.number, gone)
        job.say("設計書か画面モックを先に作るかの判定で必要でなくなった、作る前の承認を取り下げた")
        body = _issue_body(job)
    if not unasked:
        return False
    _refuse_unanswered(job, body, job.data[KEY]["asked"] if KEY in job.data else [])
    if first:
        _review_ahead(job, step, body, left)
    elif job.data.get("before"):
        job.skip()
    else:
        _review_alone(job, step, body)
    return True


def _issue_body(job: Job) -> str:
    return str(job.outside.issue(job.number)["body"])


def _review_ahead(job: Job, step: Mapping[str, Any], body: str, left: Sequence[str]) -> None:
    """設計書か画面モックを先に作る Issue の見直し（#7278）。設計だけの回なら承認の材料を残し、承認の後の回なら決まったとおりに条件を直す。"""
    stage = design_ahead.design_stage(body, left, bool(job.data.get("before")))
    if stage is Stage.WAIT:
        design = str(criteria_marks.waiting_design(body, left))
        row = design_gate.condition(design_gate.link_of(design, pull_url(job.outside.repo, 0)))
        job.outside.revise_criteria(job.number, [], _not_asked(body, [row]))
        raise _waiting(job, body, [row])
    drawing = stage is Stage.DRAW
    job.save(**{design_ahead.DRAWING: drawing, design_ahead.REDESIGNING: criteria_marks.redesign_of(body)})
    ready = start_conditions.section_text(body, design_ahead.HEADING) is not None
    if KEY in job.data and ready or not (drawing or requirement_gate.material_decisions(body, design_ahead.HEADING)):
        job.skip()
        return
    rows = criteria_edits.editable_rows(body)
    answer = _ask_review(job, step, rows, f"\n\n{_material_asks(step, design_ahead.HEADING, design_gate.NAME)}")
    edits, decisions = _for_approval(rows, answer, None if drawing else body, design_ahead.HEADING)
    if not drawing:  # 承認の後に新しく決めることが出れば、設計の承認をやり直さずに、その点だけを問う
        _write_review(job, body, edits, _not_asked(body, [_decide_line(_decision_ask(d), d.why) for d in decisions]))
        return
    if answer.get("material") is None:
        raise Failed("AI の回答に承認の材料（material）が無いので、設計の承認の資料を作れない")
    material = requirement_gate.render_design_material(answer["material"], decisions, design_ahead.HEADING)
    _write_review(job, body, edits, [], material)


def _decision_ask(decision: Decision) -> str:
    return f"{decision.ask} → 推す案: {decision.pick}" if decision.pick else decision.ask


def _material_asks(step: Mapping[str, Any], heading: str, name: str) -> str:
    """承認 `name` の材料を章 `heading` に書かせる、AI の指示。"""
    text = contracts.load_text(definition_file(step[need_approval.STEP]["material"])).rstrip("\n")
    return text.format(heading=heading, name=name, order=_ORDERS[name])


def _merged_unmet(job: Job) -> list[str]:
    """マージ済みの PR の残り（記録の `before`）。設計の PR へのリンクの無い設計の承認の行は、その PR の URL で埋める。"""
    before = job.data.get("before")
    return [] if not before else start_conditions.with_design_pr(before["unmet"], pull_url(job.outside.repo, before["pr"]))


def _names_requirement(job: Job, body: str) -> bool:
    """本文が要求の承認を求めていて、まだ承認されていないか、承認の後の直しがまだか（#7077）。Issue の種類・続きの回かによらず
    承認を待つ。設計の PR がマージ済みの Issue は続きの回なので、これを見ないと承認の前に作り始める。"""
    if criteria_marks.requirement_pending(body):
        return True
    return KEY in job.data and any(map(requirement_gate.is_requirement, job.data[KEY]["asked"]))


def _review_alone(job: Job, step: Mapping[str, Any], body: str) -> None:
    """要求の承認の材料をまとめない見直し。人へ問うことは、1 つずつ `decide:` の行にする。
    元の Issue の承認を引き継いだ Issue は、承認した内容に無い決めることを見逃さないよう、いつも見直す（#7253）。"""
    if not (inherited_approval.KEY in job.data or _needs_review(step, body)):
        job.skip()
        return
    rows = criteria_edits.editable_rows(body)
    edits, questions = sorted_answer(rows, _ask_review(job, step, rows))
    _write_review(job, body, edits, _not_asked(body, questions))


def _review_for_approval(job: Job, step: Mapping[str, Any], body: str, changed: Optional[str]) -> None:
    """要求の承認が必要な Issue の見直し（#7075）。人へ問うことは、承認の材料の「決めること」にまとめ、要求の承認の行 1 つで待つ。

    承認の後は、決めることが無ければ見直さずに進み、あれば決まったとおりに条件を直して進む。直す間に新しい決めることが出れば、もう一度承認を求める。
    `changed` は、承認の後に要求の意味が変わった理由（変わっていなければ None）で、あれば前の承認を数えずに取り直す（#7076）。"""
    waiting, approved = requirement_gate.open_condition(body), changed is None and requirement_gate.is_approved(body)
    if waiting is not None and requirement_gate.material_of(body) is not None:
        raise _waiting([waiting])
    if approved and not requirement_gate.material_decisions(body):
        job.skip()
        return
    rows = criteria_edits.editable_rows(body)
    asks = _material_asks(step, requirement_gate.HEADING, requirement_gate.NAME)
    answer = _ask_review(job, step, rows, f"\n\n{asks}" + ("" if approved else _design_note(job, body)))
    edits, decisions = _for_approval(rows, answer, body if approved else None)
    if approved and not decisions:
        _write_review(job, body, edits, [])
        requirement_snapshot.keep_snapshot(job)  # 承認で決まったとおりに直した条件を、承認した要求とする
        return
    if answer.get("material") is None:
        raise Failed("AI の回答に要求の承認の材料（material）が無いので、承認を求められない")
    material = requirement_gate.render_material(answer["material"], decisions, changed)
    _write_review(job, body, edits, [requirement_gate.next_condition(body)], material)


def _design_note(job: Job, body: str) -> str:
    """要求の承認の材料にする設計の PR の中身（#7077）。設計の PR が無い Issue なら空。"""
    design = criteria_marks.requirement_design(body)
    if design is None:
        return ""
    text = job.outside.design_text(design)
    return f"\n\n# 材料の設計の PR {design}\n\n" + ("PR が見つからないので、Issue の本文だけで材料をまとめる" if text is None else text)


def _for_approval(
    rows: Sequence[str], answer: Mapping[str, Any], decided: Optional[str], heading: str = requirement_gate.HEADING
) -> tuple[list[Edit], list[Decision]]:
    """AI の回答を、本文へ当てる直しと、章 `heading` を材料にする承認で人が決めることに分ける。`decided` は、決めることが承認された本文（承認の前なら None）。
    承認された決めることは、もう一度質問せずに、直しなら当てる。"""
    edits, changes = split_edits(rows, answer)
    material = answer.get("material")
    given = [] if material is None else material["to_decide"]
    asks = {_change_ask(change): change for change in changes}
    found = [
        *(Decision(ask, "変える", change.why) for ask, change in asks.items()),
        *(Decision(*(one_line(d[k]) for k in ("ask", "pick", "why"))) for d in given),
        *(Decision(one_line(q["ask"]), "", one_line(q["why"])) for q in answer["questions"]),
    ]
    settled = {d.ask for d in found if decided is not None and requirement_gate.already_decided(decided, d.ask, heading)}
    return [*edits, *(change for ask, change in asks.items() if ask in settled)], [d for d in found if d.ask not in settled]


def _ask_review(job: Job, step: Mapping[str, Any], rows: Sequence[str], approval: str = "") -> dict[str, Any]:
    """条件 `rows` を AI に見直させた回答。`approval` は要求の承認の材料を求める指示で、不要なら空。"""
    listed = "\n".join(f"{i}. {text}" for i, text in enumerate(rows, start=1)) or "（無い）"
    prompt = job.prompt(step, rows=listed, note=criteria_edits.NOTE_HEADING, approval=approval)
    answer, spent, account = job.outside.decide(prompt, job.main, step, definition_file(step["schema"]))
    job.charge(spent, account)
    return answer


def _write_review(job: Job, body: str, edits: Sequence[Edit], questions: Sequence[str], material: str = "") -> None:
    """直し・人へ問う行・承認の材料を本文 `body` に書いて記録に残す。問う行があれば、回答を待って止まる。"""
    if edits or questions or material:
        job.outside.revise_criteria(job.number, edits, questions, material)
    if material and not job.data.get(design_ahead.UNASKED):
        requirement_snapshot.keep_snapshot(job)
    job.save(**{KEY: {"edits": len(edits), "asked": questions}})
    job.say(f"受け入れ条件を見直した: 直した所 {len(edits)} 件・人へ問うこと {len(questions)} 件")
    if questions:
        raise _waiting(job, body, questions)


def _needs_review(step: Mapping[str, Any], body: str) -> bool:
    if UNCLEAR not in step or criteria_edits.outnumbered(leftover.authored_text(body)):
        return True
    return any(word in text for text in criteria_edits.editable_rows(body) for word in step[UNCLEAR])


def split_edits(rows: Sequence[str], answer: Mapping[str, Any]) -> tuple[list[Edit], list[Edit]]:
    """AI の回答の直しを、意味を変えないものと変えるものに分ける。`rows` は AI に見せた条件の文。
    一覧に無い番号の直しと、文の変わらない直しは捨てる。"""
    kept: list[Edit] = []
    changing: list[Edit] = []
    for given in answer["edits"]:
        row, new, why = given["row"], one_line(given["text"]), one_line(given["why"])
        if row is not None and (row > len(rows) or rows[row - 1] == new):
            continue
        (changing if given["changes_meaning"] else kept).append(Edit(None if row is None else rows[row - 1], new, why))
    return kept, changing


def _change_ask(edit: Edit) -> str:
    """意味を変える直しを人へ問う文。"""
    return f"受け入れ条件に「{edit.new}」を足すか" if edit.old is None else f"受け入れ条件「{edit.old}」を「{edit.new}」に変えるか"


def sorted_answer(rows: Sequence[str], answer: Mapping[str, Any]) -> tuple[list[Edit], list[str]]:
    """AI の回答を、本文へ当てる直しと、人へ問う `decide:` の行の文に分ける（`split_edits`）。"""
    edits, changes = split_edits(rows, answer)
    questions = [_decide_line(_change_ask(change), change.why) for change in changes]
    questions += [_decide_line(one_line(q["ask"]), one_line(q["why"])) for q in answer["questions"]]
    return edits, questions


def _decide_line(ask: str, why: str) -> str:
    return start_conditions.same_text(f"{start_conditions.DECIDE}: {ask}（理由: {why}）")


def _not_asked(body: str, questions: Sequence[str]) -> list[str]:
    """`questions` のうち、本文の `## 着手の条件` にまだ無いもの（回答の済んだ行は、後ろに回答者と時刻が続く）。"""
    known = [start_conditions.same_point(c["text"]) for c in start_conditions.read_conditions(body)]
    return [q for q in dict.fromkeys(questions) if not any(k.startswith(start_conditions.same_point(q)) for k in known)]


def _refuse_unanswered(job: Job, body: str, questions: Sequence[str]) -> None:
    """前の回で問うた `questions` に回答の無いものが残れば、AI を呼ばずに待ちへ戻る。"""
    waiting = {c["text"] for c in start_conditions.read_conditions(body) if not c["checked"]}
    if left := [q for q in questions if q in waiting]:
        raise _waiting(job, body, left)


def _waiting(job: Job, body: str, questions: Sequence[str]) -> Failed:
    reason = f"{claims.ADDED_WAITS}: {' / '.join(questions)}"
    condition_route.keep_route(job, reason, questions, body)
    return Failed(reason)
