"""A/B テスト（設定 `run.talk`・`queue.judge_talk` の `ab`）の群の割り当てと、群を途中でやめる条件の判定（#6567）。

判断だけの関数で、ファイルも通信も使わない（上限の設定だけは読む）。設計は docs/ndf/detail/secretary.md の「A/B テストの計画」。

- **`ndf run` の割り当て（`run_arm`）:** Issue ごと。モードごとに、着手した順に `fresh` → `resume` → `secretary` を回す。
  何番目かは、同じモードで群を割り当てた Issue の記録の数で決める。割り当てた群は呼び手が記録の `arm` に残し、流し直しでも替えない
- **`ndf supervisor` の判断の割り当て（`judge_arm`）:** リポジトリごとの会話のキーに、UTC の日ごとに群を回す
- **途中でやめる条件（`stops`）:** 判定に必要な数（上限の設定 `run.talk-ab` の `count`）以上の Issue を持つ群で、次のどれかに当たったら
  その群をやめる: 直す回数の上限で止まった Issue の割合が `fresh` より `capped_rate` 以上高い・Issue ごとの費用の中央値が `fresh` の `usd_median` 倍を超える・
  `fresh` に戻した呼び出しの割合が `fallback_rate` を超える。やめた群に当たる割り当ては `fresh` にする

Issue ごとの測る数（`measures`）と群ごとの集計（`arm_summary`）は、`ndf run --report` の群ごとの列と途中でやめる条件の判定が同じものを読む。
"""

from __future__ import annotations

import statistics
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import date
from typing import Any, Optional

from ndf.contracts import limits
from ndf.domains.run import talks
from ndf.domains.run.talk_form_decide import ARMS, FRESH

# 群を途中でやめる条件の上限の設定
LIMIT = "run.talk-ab"
# 記録の項目: 割り当てた群・割り当てたときのモード・直す回数の上限で止まったか
ARM, ARM_MODE, CAPPED = "arm", "arm_mode", "repair_capped"


def run_arm(records: Iterable[Mapping[str, Any]], mode: Optional[str], stopped: Collection[str] = ()) -> str:
    """モード `mode` で着手した Issue の群。`records` はほかの Issue の記録で、同じモードで群を割り当てた数で回す。"""
    started = sum(1 for d in records if d.get(ARM) is not None and d.get(ARM_MODE) == mode)
    return _arm_or_fresh(ARMS[started % len(ARMS)], stopped)


def judge_arm(day: date, stopped: Collection[str] = ()) -> str:
    """UTC の日 `day` の判断の群。"""
    return _arm_or_fresh(ARMS[day.toordinal() % len(ARMS)], stopped)


def _arm_or_fresh(arm: str, stopped: Collection[str]) -> str:
    """やめた群（`stopped`）なら `fresh`、ほかは `arm`。"""
    return FRESH if arm in stopped else arm


def measures(data: Mapping[str, Any]) -> dict[str, Any]:
    """Issue の記録 `data` の、群ごとに比べる数: 群・直す回数の上限で止まったか・会話のキーを持つ呼び出しの数・そのうち `fresh` に戻した数。
    群を割り当てていない記録の群は None。"""
    calls = data[talks.CALLS] if talks.CALLS in data else []  # 会話のキーを記録する前の記録には項目が無い
    return {"arm": data.get(ARM), "capped": bool(data.get(CAPPED)), "calls": len(calls), "fallbacks": talks.fallback_count(calls)}


def by_arm(items: Iterable[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    """測る数と `usd` を持つ行 `items` を、群ごとに分ける（群の無い行は数えない）。群の順は `ARMS`。"""
    found: dict[str, list[Mapping[str, Any]]] = {arm: [] for arm in ARMS}
    for i in items:
        if i["arm"] in found:
            found[i["arm"]].append(i)
    return {arm: g for arm, g in found.items() if g}


def arm_summary(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """1 つの群の行 `rows` の、Issue の数・直す回数の上限で止まった割合・費用の中央値・戻した割合。"""
    calls = sum(r["calls"] for r in rows)
    return {
        "issues": len(rows),
        "capped_rate": round(sum(1 for r in rows if r["capped"]) / len(rows), 4),
        "usd_median": round(statistics.median(r["usd"] for r in rows), 4),
        "fallback_rate": round(sum(r["fallbacks"] for r in rows) / calls, 4) if calls else None,
    }


def stops(items: Iterable[Mapping[str, Any]]) -> list[dict[str, str]]:
    """途中でやめる群と理由（`arm`・`reason`）。`fresh` はやめない。費用と止まった割合は `fresh` の行が無ければ比べない。"""
    bounds = limits.policy(LIMIT).ratios
    assert bounds is not None  # 方針のファイルが必ず持つ
    least = limits.value(LIMIT, "count")
    found = by_arm(items)
    base = arm_summary(found[FRESH]) if FRESH in found else None
    out: list[dict[str, str]] = []
    for arm, rows in found.items():
        if arm == FRESH or len(rows) < least:
            continue
        reason = _stop_reason(arm_summary(rows), base, bounds)
        if reason is not None:
            out.append({"arm": arm, "reason": reason})
    return out


def _stop_reason(got: Mapping[str, Any], base: Optional[Mapping[str, Any]], bounds: Mapping[str, float]) -> Optional[str]:
    """群の集計 `got` が、`fresh` の集計 `base` と上限 `bounds` に照らしてやめる条件に当たれば、その理由の文。"""
    if base is not None and got["capped_rate"] - base["capped_rate"] >= bounds["capped_rate"]:
        return f"直す回数の上限で止まった割合 {got['capped_rate']:.0%} が fresh の {base['capped_rate']:.0%} より {bounds['capped_rate']:.0%} 以上高い"
    if base is not None and got["usd_median"] > base["usd_median"] * bounds["usd_median"]:
        return f"費用の中央値 ${got['usd_median']:.2f} が fresh の ${base['usd_median']:.2f} の {bounds['usd_median']} 倍を超える"
    if got["fallback_rate"] is not None and got["fallback_rate"] > bounds["fallback_rate"]:
        return f"fresh に戻した呼び出しの割合 {got['fallback_rate']:.0%} が {bounds['fallback_rate']:.0%} を超える"
    return None
