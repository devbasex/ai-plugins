"""実装の途中で、承認した設計に「変更要求」が届いた Issue を、設計を直す回へ戻す（#7602）。

工程を始める前（`redesign_first`）と、マージの順番が来た後（`steps.merge`）に Issue の本文を読み直し、最後の回答が「変更要求」なら
（`criteria_marks.redesign_of`）、始めようとした工程を行わずに受け入れ条件の見直しの工程へ戻る。見直しの工程が、設計だけを直す回にする。
"""

from __future__ import annotations

import functools
from collections.abc import Mapping
from typing import Any, Optional

from ndf.domains.run import claims, criteria_marks, design_ahead, requirement_snapshot
from ndf.domains.run.flow import Action, Edited, Job

# 本文を読み直さない工程: 見直しの工程は自分で読み、マージの後の工程は設計へ戻せない
_UNWATCHED = frozenset({requirement_snapshot.REVIEW, "deploy", "wrap_up"})
# 記録の項目: 見直しの工程の無いモード（`light`・`hotfix`）で、始めから設計を直している回の、直す設計の PR
REDESIGNING = "redesigning"


class DesignRejected(Edited):
    """実装を始めた後に、承認した設計へ「変更要求」が届いた。"""

    back_to = requirement_snapshot.REVIEW

    def __reduce__(self) -> tuple[Any, ...]:
        return (DesignRejected, (self.reason,))  # 工程の失敗として記録へ書き、回復で読み戻す


def redesign_first(action: Action) -> Action:
    """工程の実装 `action` を、設計に「変更要求」が届いていれば行わない形にする。失敗を直す呼び出しでは読み直さない。"""
    if action.__name__ in _UNWATCHED:
        return action

    @functools.wraps(action)
    def act(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
        if failure is not None or not back_to_design(job):
            action(job, step, failure)

    return act


def back_to_design(job: Job) -> bool:
    """実装の途中で設計に「変更要求」が届いていれば、設計を直す回へ戻す（`requirement_snapshot.review_again`）。真なら、呼び手は工程を終える。
    設計を直している回と、PR がもうマージされた Issue は戻さない。本文を読めなければ、知らせて今までどおり進む。"""
    if job.data.get(design_ahead.DRAWING):
        return False
    failure = "設計への変更要求が届いたかを読めないので、今までどおり進む"
    design = claims.call_or_say(job, failure, lambda: criteria_marks.redesign_of(job.outside.issue(job.number)["body"]))
    if design is None or design == job.data.get(REDESIGNING):
        return False
    if "title" not in job.data and not requirement_snapshot.reviews(job.data["mode"]):
        job.save(**{REDESIGNING: design})  # まだ何も書いていないので、この回の AI が変更要求を読んで設計を直す（`leftover.redesign_text`）
        return False
    if claims.own_pull_merged(job, job.outside):
        return False
    job.data.pop(requirement_snapshot.REVIEW_KEPT, None)  # 残すと、設計の承認の材料を作り直さない
    reason = f"実装の途中で、承認した設計 {design} に変更要求が届いた。実装の変更は取り消し、設計だけを直す"
    requirement_snapshot.review_again(job, DesignRejected(reason))
    return True
