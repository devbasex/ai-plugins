"""`ndf run` が着手のときに、設計書か画面モックを先に作るかを判定する（#7261）。基準は `GUIDELINE` の 1 つだけである。

フィーチャートグル `features.design_first` が On のとき、受け入れ条件の見直しの工程（`criteria_review`）の始めに判定する。
その工程の無いモード（`light`・`hotfix`）では判定しない。

- 本文に判定（`design_first`）があれば、AI に聞かずに従う。無ければ、読むだけの AI が基準に当てて選び、本文に 1 行残す
- 従う判定は記録の `KEY` に残す。SSOT は本文で、実装を始める（作業場所を作る）前まで読み直して、人の書き換えに合わせる。
  実装を始めた後は変えないので、記録は「この実装がどの判定で進んだか」になる
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional

from ndf import identity
from ndf.domains.run import design_first
from ndf.domains.run.design_first import Verdict
from ndf.domains.run.flow import Job, definition_file
from ndf.domains.run.outside import NO_COMMENTS, Failed

FEATURE = "design_first"
# 従う判定を残す記録の項目: `first`・`makes`・`why`（`design_first.Verdict`）
KEY = FEATURE
# 工程の定義の、判定する AI の指示・回答の形・時間の上限
STEP = "design_first"
GUIDELINE = "skills/design/references/design-first.md"


def judge_first(job: Job, step: Mapping[str, Any]) -> None:
    """先に作るかの判定を本文から読み、無ければ AI に判定させて本文に残す。実装を始めた後と、マージ済みの PR の続きの回では行わない。"""
    if _coding_begun(job) or job.data.get("before") or not job.feature(FEATURE):
        return
    verdict = _verdict_in_issue(job)
    if verdict is None:
        verdict = _ask_verdict(job, {**step, **step[STEP]})
        job.outside.note_in_issue(job.number, design_first.HEADING, design_first.verdict_line(verdict))
    _keep_verdict(job, verdict)


def reread(job: Job) -> None:
    """実装を始める直前に、判定した Issue の本文を読み直す。判定が消されていれば、前に読んだ判定のまま進む。"""
    if KEY not in job.data or _coding_begun(job) or not job.feature(FEATURE):
        return
    verdict = _verdict_in_issue(job)
    if verdict is not None:
        _keep_verdict(job, verdict)


def _coding_begun(job: Job) -> bool:
    return bool(job.data.get("worktree"))


def _verdict_in_issue(job: Job) -> Optional[Verdict]:
    try:
        return design_first.verdict_of(job.outside.issue(job.number)["body"].removesuffix(NO_COMMENTS))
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
