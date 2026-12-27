"""`ndf run` が着手のときに、設計書か画面モックを先に作るかを判定する（#7261）。基準は `GUIDELINE` の 1 つだけである。

フィーチャートグル `features.design_first` が On のとき、受け入れ条件の見直しの工程（`criteria_review`）の始めに判定する。
その工程の無いモード（`light`・`hotfix`）では判定しない。

- 本文に判定（`design_first`）があれば、AI に聞かずに従う。無ければ、読むだけの AI が基準に当てて選び、本文に 1 行残す
- 従う判定は記録の `KEY` に残す。SSOT は本文で、実装を始める（作業場所を作る）前まで読み直して、人の書き換えに合わせる。
  実装を始めた後は変えないので、記録は「この実装がどの判定で進んだか」になる
- マージ済みの PR の続きの回では、本文の判定を読むだけで、無くても AI に聞かない。判定の前に要求の承認が済んだ Issue と、
  元の Issue の承認を引き継ぐ Issue（`inherited_approval`。#7253）も、承認したとおりに進める
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf import identity
from ndf.domains.run import approved_design, criteria_marks, design_ahead, design_first, flow, inherited_approval, requirement_gate
from ndf.domains.run.design_first import Verdict
from ndf.domains.run.flow import Job, definition_file
from ndf.domains.run.outside import NO_COMMENTS, Failed

FEATURE = design_first.KEY
KEY = design_first.KEY
# 工程の定義の、判定する AI の指示・回答の形・時間の上限
STEP = design_first.KEY
GUIDELINE = "skills/design/references/design-first.md"


class VerdictChanged(flow.Edited):
    """実装を始める前に、先に作るかの判定が変わった。求める承認を決め直すため、受け入れ条件の見直しの工程へ戻る。"""

    back_to = "review_criteria"

    def __reduce__(self) -> tuple[Any, ...]:
        return (VerdictChanged, (self.reason,))  # 工程の失敗として記録へ書き、回復で読み戻す


def judge_first(job: Job, step: Mapping[str, Any]) -> None:
    """先に作るかの判定を本文から読み、無ければ AI に判定させて本文に残す。実装を始めた後は行わない。"""
    if _coding_begun(job) or not job.feature(FEATURE):
        return
    body = job.outside.issue(job.number)["body"].removesuffix(NO_COMMENTS)
    verdict = _read_verdict(body)
    if verdict is None:
        if job.data.get("before") or requirement_gate.is_approved(body) or inherited_approval.inherits(job, body):
            return
        verdict = _ask_verdict(job, {**step, **step[STEP]})
        job.outside.note_in_issue(job.number, design_first.HEADING, design_first.verdict_line(verdict))
    _keep_verdict(job, verdict)


def reread(job: Job) -> None:
    """実装を始める直前に、判定した Issue の本文を読み直す。判定が消されていれば、前に読んだ判定のまま進む。
    先に作るかが変わっていれば、求める承認も変わるので、受け入れ条件の見直しの工程へ戻す。"""
    if KEY not in job.data or _coding_begun(job) or not job.feature(FEATURE):
        return
    verdict = _read_verdict(job.outside.issue(job.number)["body"].removesuffix(NO_COMMENTS))
    if verdict is None:
        return
    before = job.data[KEY]["first"]
    _keep_verdict(job, verdict)
    if verdict.first != before:
        raise VerdictChanged("先に作るかの判定が、実装を始める前に書き換えられた")


def follows_first(job: Job, body: str, left: Sequence[str]) -> bool:
    """先に作る Issue として進めるか。`left` はマージ済みの PR の残り。判定が無くても、設計の PR の承認を
    待っているか、設計に「変更要求」の回答があるか（#7377）、承認した設計の記録があれば、先に作った Issue である。"""
    if KEY in job.data:
        return bool(job.data[KEY]["first"])
    if not job.feature(FEATURE) or requirement_gate.is_approved(body):
        return False
    waiting = design_ahead.design_stage(body, left, bool(job.data.get("before"))) is design_ahead.Stage.WAIT
    return waiting or criteria_marks.redesign_of(body) is not None or approved_design.approved_of(body) is not None


def _coding_begun(job: Job) -> bool:
    return bool(job.data.get("worktree"))


def _read_verdict(body: str) -> Optional[Verdict]:
    try:
        return design_first.verdict_of(body)
    except design_first.UnreadableVerdict as exc:
        made = design_first.verdict_line(Verdict(True, tuple(design_first.MAKES.values()), "理由"))
        no = design_first.verdict_line(Verdict(False, (), "理由"))
        raise Failed(f"Issue の本文の `{design_first.HEADING}` を読めない: {exc}。`{made}` か `{no}` の 1 行に直す") from exc


def _ask_verdict(job: Job, asks: Mapping[str, Any]) -> Verdict:
    guideline = (identity.load().root / GUIDELINE).read_text(encoding="utf-8").strip()
    answer, spent, account = job.outside.decide(job.prompt(asks, guideline=guideline), job.main, asks, definition_file(asks["schema"]))
    job.charge(spent, account)
    return design_first.from_answer(answer)


def _keep_verdict(job: Job, verdict: Verdict) -> None:
    """判定 `verdict` に従うと記録に残す。前と同じなら何もしない。"""
    kept = {"first": verdict.first, "makes": list(verdict.makes), "why": verdict.why}
    if job.data.get(KEY) != kept:
        job.save(**{KEY: kept})
        job.say(f"先に作るかの判定: {design_first.verdict_line(verdict).removeprefix('- ')}")
