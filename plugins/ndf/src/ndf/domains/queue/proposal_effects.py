"""Vision への提案から作ったものの効き目を、`ndf run` の記録などの材料の数値で決める（#7962。設計は issues/7895/design.md の「効き目を測る」）。

数値は提案の時と同じ関数（`proposal_run.RealOutside.measured_now`）で集め、AI を呼ばない。ここは集めた値から決めるだけで、Issue と提案の台帳へは
`verify_results.apply_result` が、環境での確かめの行と同じに書く。値が無い・マージした Issue が少ない・期待する値を数で比べられないときは
「測れなかった」とし、効き目が無かったとは扱わない。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional

from ndf.domains.queue import proposal_run, verify_results
from ndf.domains.queue.proposal_ledger import Proposal
from ndf.domains.queue.proposal_materials import METRICS, goal_of, plain_number
from ndf.domains.run import report

# 確かめの結果の行に書く、どこで確かめたか
BY = "AI を呼ばずに `ndf run` の記録などから測った"


def measured_answer(proposal: Optional[Proposal], metrics: Mapping[str, float], merged: int) -> dict[str, Any]:
    """提案 `proposal`（提案の台帳に無ければ None）の効き目の、`verify_results.apply_result` に渡す回答。`metrics` は直近の数値、
    `merged` はその間にマージした Issue の数。`measured_text` は提案の台帳と知らせにも書く文、`value` は測った値。"""
    if proposal is None:
        return _effect_answer(verify_results.UNMEASURED, "この Issue の提案が提案の台帳に無い")
    measure = proposal.measure
    metric, now, to = measure["metric"], measure["now"], measure["to"]
    value, goal = metrics.get(metric), goal_of(now, to)
    if value is None:
        return _effect_answer(verify_results.UNMEASURED, f"{METRICS[metric] if metric in METRICS else metric} の値が直近の開発の記録に無い")
    days = proposal_run.measured_days()
    text = f"{METRICS[metric]}: 提案の時 {now} → {days} 日後 {plain_number(value)}（期待する値 {to}）。直近 {days} 日にマージした Issue は {merged} 件"
    if report.is_few(merged):
        return _effect_answer(verify_results.UNMEASURED, f"{text}で、比べるには少ない", value)
    if goal is None:
        return _effect_answer(verify_results.UNMEASURED, f"{text}。期待する値を数で比べられない", value)
    return _effect_answer(verify_results.PASSED if goal.met_by(value) else verify_results.FAILED, text, value)


def _effect_answer(result: str, text: str, value: Optional[float] = None) -> dict[str, Any]:
    return {"result": result, "evidence": text, "reason": text, "shots": [], "watch": [], "measured_text": text, "value": value}
