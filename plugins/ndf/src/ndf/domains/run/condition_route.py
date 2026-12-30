"""要求の承認か設計の承認の条件待ちで止まった Issue の、停止理由の道筋（`approval_route`。#7649）。

この 2 つは承認の材料を持たず、Issue の本文の行への回答を待つ。止まりの理由と組にして記録に残し、理由が変われば出さない。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ndf.core import approval_route
from ndf.domains.run import criteria_marks, design_first, design_gate, destination, flow, need_approval, requirement_gate
from ndf.domains.run.flow import Job

# 道筋と、それを出す止まりの理由を残す記録の項目
KEPT = "condition_route"


def keep_route(job: Job, reason: str, rows: Sequence[str], body: str) -> None:
    """理由 `reason` で止まる前に、待つ行 `rows` に要求の承認か設計の承認があれば、その道筋を記録に残す。`body` は Issue の本文。"""
    if any(map(criteria_marks.mentions_design, rows)):
        route = approval_route.named_route(design_gate.NAME)
    elif any(map(requirement_gate.is_requirement, rows)):
        route = _requirement_route(job, body)
    else:
        return
    job.save(**{KEPT: {"reason": reason, approval_route.KEY: route}})


def route_item(data: Mapping[str, Any]) -> dict[str, Any]:
    """記録 `data` の Issue の行に足す `route`。要求の承認か設計の承認を待っていなければ空。"""
    kept, state = data.get(KEPT), flow.issue_result(data)
    if state == flow.STOPPED and kept is not None and kept["reason"] == data.get("reason"):
        return {approval_route.KEY: kept[approval_route.KEY]}
    if state == flow.PARTIAL and any(map(criteria_marks.mentions_design, data["unmet"])):  # 設計の PR をマージした後
        return {approval_route.KEY: approval_route.named_route(design_gate.NAME)}
    return {}


def _requirement_route(job: Job, body: str) -> dict[str, Any]:
    named = criteria_marks.requirement_named(body) or criteria_marks.requirement_design(body) is not None
    judged = job.data.get(need_approval.KEY)
    if named or judged is None or not judged["needed"]:
        return approval_route.named_route(requirement_gate.NAME)
    return approval_route.requirement_route(destination.base_phase(job), job.feature(design_first.KEY))
