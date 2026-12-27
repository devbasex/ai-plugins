"""`ndf run` の受け入れ条件の見直しの工程が、要求の承認が必要な Issue かを見分ける（#7075）。

必要なのは、新しい機能・使い勝手の変更・オーナーの要望だけである。次の順に決め、AI が選んだ結果は記録の `KEY` に残す。

1. 本文の受け入れ条件か着手の条件に要求の承認の行があれば必要
2. 設計の承認が済んだ Issue（同じ判断を 2 度問わない。済んでいないものは、先に要求の承認へ置き換わる。`design_move`）・課題発見が起票した Issue・リリースの承認で付いた変更要求の直しの Issue（人が直す所を決めた。#7280）・リファクタリングの Issue は、AI に聞かずに不要
3. 承認済みの Issue から分けた Issue は、元の Issue の承認を引き継いで不要（`inherited_approval`。#7253）
4. ほかは、読むだけの AI が Issue の種類（`need_approval.schema.json` の `kind`）を選ぶ。工程の定義の `approval.kinds` の種類なら必要

AI が失敗したら工程の失敗として止まり、見分けないまま先へ進まない。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from ndf.domains.run import criteria_marks, discovered, inherited_approval, refactoring, release_change, requirement_gate
from ndf.domains.run.flow import Job, definition_file

# 見分けの結果を残す記録の項目: `needed`・`kind`・`reason`
KEY = requirement_gate.FEATURE
# 工程の定義の、見分ける AI の指示・回答の形・時間の上限・要求の承認が必要な Issue の種類（`kinds`）
STEP = "approval"
_DISCOVERED = re.compile(rf"^{re.escape(discovered.HEADING.split('{')[0])}", re.MULTILINE)
_RELEASE_CHANGE = re.compile(rf"^{re.escape(release_change.HEADING)}", re.MULTILINE)


def need_approval(job: Job, step: Mapping[str, Any], issue: Mapping[str, Any]) -> bool:
    """工程 `step` の Issue `issue`（`title`・`body`）に、要求の承認が必要か。"""
    body = issue["body"]
    if criteria_marks.has_requirement(body):
        return True
    if criteria_marks.has_design(body) or _DISCOVERED.search(body) or refactoring.is_refactoring(issue["title"]):
        return False
    if _RELEASE_CHANGE.search(body):
        return False
    if KEY not in job.data:
        if inherited_approval.inherits(job, body):
            return False
        asks = {**step, **step[STEP]}
        answer, spent, account = job.outside.decide(job.prompt(asks), job.main, asks, definition_file(asks["schema"]))
        job.charge(spent, account)
        needed = answer["kind"] in asks["kinds"]
        job.save(**{KEY: {"needed": needed, "kind": answer["kind"], "reason": answer["reason"]}})
        job.say(f"要求の承認は{'必要' if needed else '不要'}: {answer['reason']}")
    return bool(job.data[KEY]["needed"])
