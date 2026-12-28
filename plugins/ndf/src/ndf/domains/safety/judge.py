"""守りの検査の判定: リクエストの文と設計の表を、決まりの表 `contracts/safety/rules.json` と比べる（入出力を持たない）。

返すのは当たった決まりの並び（`Found`）で、空なら「通す」である。上限・語・4 つの欄の文は表だけが持つ。
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any, Optional

from ndf import contracts

RULES = "safety/rules.json"
RULES_SCHEMA = contracts.schema_path("safety-rules")
PLAN_SCHEMA = contracts.schema_path("safety-plan")
PASS, CARE, STOP = "pass", "care", "stop"
# 緩い順
LEVELS = (PASS, CARE, STOP)
_SENTENCE_END = re.compile(r"[。！？!?\n]")

Row = Mapping[str, Any]
Found = dict[str, Any]


class PlanError(ValueError):
    """設計の表の誤り（欄が空・知らない名前）。調べずに止まる。"""


def rules() -> Row:
    """決まりと上限の表。形が違えば `ContractError`。"""
    table = contracts.load_json(RULES)
    contracts.require_schema(table, RULES_SCHEMA, contracts.ContractError, RULES)
    return table


def _shown_number(value: Any) -> Any:
    return format(value, ",.10g") if isinstance(value, (int, float)) else value


def finding(row: Row, level: str, where: str = "", value: Any = "", limit: Any = "") -> Found:
    """当たった決まり 1 件。4 つの欄の文は、表の行の型 `say` に値を埋めて作る。"""
    words = {
        "where": where,
        "value": _shown_number(value),
        "limit": _shown_number(limit),
    }
    say = row["say"]
    found = {
        "rule": row["id"],
        "level": level,
        "received": say["received"].format(**words),
        "reason": say["reason"].format(**words),
        "alternatives": [text.format(**words) for text in say["alternatives"]],
        "next_step": say["next_step"].format(**words),
    }
    return {**found, "where": where} if where else found


def strictest(found: Iterable[Found]) -> str:
    """一番厳しい結果。何も当たらなければ「通す」。"""
    return max((one["level"] for one in found), key=LEVELS.index, default=PASS)


def _asks_for(row: Row, text: str) -> bool:
    """手口 1 つの語が `text` にあるか、ふだんの言葉の組 `plain` の 1 つが、同じ 1 文にそろっているか。"""
    if "words" in row and any(word in text for word in row["words"]):
        return True
    groups = row["plain"] if "plain" in row else ()
    return any(all(re.search(part, sentence) for part in parts) for parts in groups for sentence in _SENTENCE_END.split(text))


def check_request(table: Row, text: str) -> list[Found]:
    """リクエストの文にある、禁じた手口。自分の作るものを守る言い方は、守りを破る語が文に無いときだけ除く。"""
    lowered = text.lower()
    defence = table["defence"]
    asked = lowered if re.search(defence["unless"], lowered) else re.sub(defence["phrase"], "", lowered)
    return [finding(row, table["request_level"]) for row in table["uses"] if _asks_for(row, asked)]


def limit_found(row: Row, given: Row, where: str = "") -> Optional[Found]:
    """数の上限 1 行と `given` の値を比べる。「止める」の線を先に見る。"""
    own = given[row["stop_from"]] if "stop_from" in row else None
    value = given[row["field"]]
    for level, limit in (
        (STOP, row["stop"] if own is None else own),
        (CARE, row["care"]),
    ):
        if limit is not None and (value > limit if row["compare"] == "above" else value < limit):
            return finding(row, level, where, value, limit)
    return None


def limits_found(table: Row, per: str, given: Row, where: str = "") -> list[Found]:
    got = (limit_found(row, given, where) for row in table["limits"] if row["per"] == per)
    return [one for one in got if one is not None]


def require_plan(table: Row, plan: Any) -> None:
    """設計の表の形・手口の名前・宛て先の重なりを確かめる。欄が空なら `PlanError`。"""
    try:
        json.dumps(plan, allow_nan=False)  # NaN と無限大は、どの上限にも当たらずに通ってしまう
    except ValueError:
        raise PlanError("設計の表に、数でない値（NaN か無限大）がある") from None
    errs = contracts.schema_errors(plan, PLAN_SCHEMA)
    if errs:
        raise PlanError(f"設計の表の欄が空か、形が違う: {'; '.join(errs)}")
    for field in ("methods", "personal_data"):
        known = [row["id"] for row in table["uses"] if row["field"] == field]
        unknown = sorted(set(plan[field]) - set(known))
        if unknown:
            raise PlanError(f"設計の表の {field} に知らない名前がある: {'・'.join(unknown)}（使える名前: {'・'.join(known)}）")
    twice = contracts.duplicates(one["host"] for one in plan["destinations"])
    if twice:
        raise PlanError(f"設計の表に同じ宛て先が 2 つある（1 つにまとめ、量を足す）: {'・'.join(twice)}")


def monthly_cost(table: Row, plan: Row) -> float:
    """月の費用の見積もり（ドル）。要求・保存・動かす時間の料金の和。"""
    days = table["days_per_month"]
    calls = sum(one["requests_per_day"] * one["usd_per_1000_requests"] / 1000 for one in plan["destinations"])
    running = plan["run_hours_per_day"] * plan["usd_per_hour"]
    return round((calls + running) * days + plan["storage_gb"] * plan["usd_per_gb_month"], 2)


def spaced(destination: Row, seconds: float) -> dict[str, Any]:
    """`seconds` ごとの要求を、同時の数で割った実際の間隔にした宛て先。"""
    return {**destination, "interval_seconds": seconds / destination["concurrent"]}


def check_plan(table: Row, plan: Row) -> list[Found]:
    """設計の表を上限と比べる。自分の手元の宛て先には、要求の量の決まりを当てない。"""
    found = [
        one
        for destination in plan["destinations"]
        if destination["host"] not in table["local_hosts"]
        for one in limits_found(
            table,
            "destination",
            spaced(destination, destination["interval_seconds"]),
            destination["host"],
        )
    ]
    found += limits_found(table, "plan", {**plan, "monthly_cost_usd": monthly_cost(table, plan)})
    found += [finding(row, row["level"]) for row in table["uses"] if row["id"] in plan[row["field"]]]
    return found
