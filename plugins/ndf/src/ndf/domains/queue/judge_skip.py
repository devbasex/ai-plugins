"""`ndf supervisor` の判断のうち、AI を呼ばずに決まるものを、材料と前の判断から決める（#7473・#7501）。Issue・AI に触れない。

- 判断する材料の要約値（`summary_of`）が前の判断と同じなら、AI を呼ばずに今の計画のまま続ける（`same_as_before`）
- 流せる候補が 1 件以下で、閉じる判断・要望・リリースの材料に変化が無ければ、順番を決めることが無いので、キューの中身をここで決める（`settled_queue`）
- 計画が起票したリファクタリングの Issue と人が順を決めた Issue は、決まった規則で先頭に並べ、AI には残りの順番だけを問う（`settled_lead`）
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional

from ndf.domains.queue import admission_rows, debt_first, queue_order, start_waits, theme_files, themes, trigger
from ndf.domains.queue.events import STOCKTAKE
from ndf.domains.queue.judge_diff import content_mark, without_noise
from ndf.domains.queue.judge_materials import ENVIRONMENTS, MERGED_PULLS
from ndf.domains.queue.judge_needs import NEEDS, RELEASE_MATERIALS, STOP_MET, may_release
from ndf.domains.queue.pairs import PAIRS
from ndf.domains.queue.shape import (
    ANSWERS,
    APPROVALS,
    ESCALATED,
    HOLDS,
    RELEASE_ANSWER,
    RELEASE_ASK,
    RELEASE_RUN,
    RELEASE_STOP,
    REPEATED,
    STOCKTAKE_PENDING,
    THEMES,
    VERIFYING,
    WAITS,
    debt_issues,
)
from ndf.domains.queue.wish_runs import issue_numbers

# 計画の `last` に残す、前の判断の材料の要約値（項目 → 指紋）と、そのとき流せた候補の番号
SUMMARY, CANDIDATES = "summary", "candidates"
# 材料の `plan` の、スクリプトが並べ終えた先頭の組
LEAD = "lead"
_RELEASE = "to_release"


def _runnable_rows(materials: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """材料の Issue のうち、キューへ入れれば流せるもの。条件待ち・確かめ待ち・流している・人へ問うている・承認を待つ・止めた・子を持つ Issue は、
    入れても流れない。"""
    plan = materials["plan"]
    rows = (*plan[WAITS], *materials[VERIFYING], *plan["asks"], *plan[APPROVALS], *plan[ANSWERS])
    still = {row["issue"] for row in rows} | set(plan["running"]) | {n for row in plan[REPEATED] for n in row["issues"]}
    still |= {row.get("issue") for row in plan[ESCALATED]}
    return [i for i in materials["issues"] if i["number"] not in still and not i["sub_issues"]["total"]]


def candidate_numbers(materials: Mapping[str, Any]) -> list[int]:
    """流せる候補の番号。"""
    return [row["number"] for row in _runnable_rows(materials)]


def summary_of(materials: Mapping[str, Any]) -> dict[str, str]:
    """判断する材料の要約値（項目 → 指紋）。時刻・使用量・測った量のような揺れる値と、本文（変わったかは材料に付いたかで分かる）は入れない。"""
    told = without_noise(materials)
    plan = told["plan"]
    humans = [[w["issue"], c["text"]] for w in plan[WAITS] for c in start_waits.human_work_of(w)]
    release = [
        STOP_MET in told,
        *(told[key] for key in RELEASE_MATERIALS),
        *(plan[key] for key in (RELEASE_RUN, RELEASE_ASK, RELEASE_ANSWER, RELEASE_STOP)),
    ]
    parts = {
        "candidates": [{k: v for k, v in row.items() if k != "body"} for row in _runnable_rows(told)],
        "decide": [[w["issue"], c["text"]] for w in plan[WAITS] for c in start_waits.decisions_of(w)],
        "human": [humans, told[ENVIRONMENTS]] if humans else [],
        "to_settle": [plan["stuck"], plan[ESCALATED], plan[REPEATED], told["ndf_faults"]],
        "waiting": [plan[APPROVALS], plan[HOLDS], told[VERIFYING], told["foreign"]],
        STOCKTAKE_PENDING: plan[STOCKTAKE_PENDING],
        "themes": told[THEMES],
        admission_rows.MATERIAL: told[admission_rows.MATERIAL] if admission_rows.MATERIAL in told else [],
        _RELEASE: release if may_release(materials) else None,
    }
    return {key: content_mark(value) for key, value in parts.items()}


def same_as_before(materials: Mapping[str, Any], last: Optional[Mapping[str, Any]]) -> bool:
    """判断する材料が前の判断 `last` と同じで、AI に問うことが無いか。

    要望・棚卸し・番号を挙げた出来事（同じ理由でもう一度止まったことなど）・本文の変わった Issue・まだ問うていないテーマと対があれば偽。"""
    if last is None or SUMMARY not in last or materials[STOCKTAKE] or materials["wishes"]:
        return False
    unasked = materials[themes.UNKNOWN] or materials[theme_files.UNKNOWN] or materials.get(PAIRS)
    edited = any(row["body"] is not None for row in materials["issues"])
    named = any(map(issue_numbers, materials["reasons"]))
    return not (unasked or edited or named) and bool(summary_of(materials) == last[SUMMARY])


def _runs_unasked(row: Mapping[str, Any], materials: Mapping[str, Any], last: Mapping[str, Any]) -> bool:
    """ただ 1 件の候補 `row` を、AI に問わずに流してよいか。マージした PR が番号を挙げていれば、済んだかの判断が必要である。
    キューに無いのに、前に流したか前の判断が候補として見ていれば、流さない理由があったとみて AI に問う。"""
    number = row["number"]
    if any(number in issue_numbers(f"{p['title']} {p['body']}") for p in materials[MERGED_PULLS]):
        return False
    return number in materials["plan"]["queue"] or ("run" not in row and CANDIDATES in last and number not in last[CANDIDATES])


def _asks_more(materials: Mapping[str, Any], told: Mapping[str, Any], last: Mapping[str, Any], candidates: set[int]) -> bool:
    """流せる候補 `candidates` の順番のほかに、AI へ問うことがあるか。引数は `settled_queue` と同じ。

    候補のほかの Issue・条件待ち・確かめ待ちの行が 1 つでも変わっていれば、閉じる・依存を足すなどの判断が必要になり得る。候補のテーマは
    順番に効かないので、次に AI を呼ぶ判断まで問わない。"""
    others = [row for row in told["issues"] if row["number"] not in candidates]
    unasked = set(told[themes.UNKNOWN]) - candidates
    changed = (others, told[VERIFYING], told["plan"][WAITS], told["plan"]["stuck"], told.get(PAIRS), unasked)
    released = may_release(materials) and (SUMMARY not in last or summary_of(materials)[_RELEASE] != last[SUMMARY][_RELEASE])
    checks = admission_rows.MATERIAL  # 確かめ待ちの Issue が変われば、流すかを AI が選ぶ（#7597）
    if summary_of(materials)[checks] != (last[SUMMARY].get(checks) if SUMMARY in last else None) and materials.get(checks):
        return True
    return any(changed) or released or any(NEEDS[name](told) for name in ("stocktake_left", "clashes"))


def settled_queue(materials: Mapping[str, Any], told: Mapping[str, Any], last: Optional[Mapping[str, Any]]) -> Optional[list[int]]:
    """流せる候補が 1 件以下で、順番のほかに AI へ問うことも無いときのキュー（0 件なら空）。AI の判断が必要なら None。

    `told` は材料 `materials` のうち前の判断 `last` から変わった分。"""
    if last is None or materials[STOCKTAKE] or materials["wishes"] or not trigger.only_queue(materials["reasons"]):
        return None
    rows = _runnable_rows(materials)
    if len(rows) > 1 or _asks_more(materials, told, last, {row["number"] for row in rows}):
        return None
    return [row["number"] for row in rows] if all(_runs_unasked(row, materials, last) for row in rows) else None


def settled_lead(entry: Mapping[str, Any], materials: Mapping[str, Any]) -> list[int]:
    """AI に順番を問わない先頭の組: 計画が起票した流せるリファクタリングの Issue までの組（`debt_first.split_queue`）と、続く人が順を決めた Issue。
    要望があれば、順の頼みを読んで決めるので空にする。"""
    if materials["wishes"]:
        return []
    debts = debt_issues(entry)
    added = [n for n in candidate_numbers(materials) if n in debts and n not in entry["queue"]]
    head, rest = debt_first.split_queue({**entry, "queue": [*entry["queue"], *added]})
    return [*head, *queue_order.order_head(entry, rest)]


def with_lead(answer: Mapping[str, Any], lead: list[int]) -> dict[str, Any]:
    """判断の回答のキューの前に、先頭の組 `lead` を置いた回答。"""
    return {**answer, "queue": [*lead, *(n for n in answer["queue"] if n not in lead)]} if lead else dict(answer)
