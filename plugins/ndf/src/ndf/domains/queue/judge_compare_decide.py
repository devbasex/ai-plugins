"""判断の AI の比べ方（設定 `queue.judge_talk` の `compare`）の、比べた判断の数え方・回答の違い・集計（#7567）。

判断だけの関数で、ファイルも通信も使わない。設計は docs/ndf/detail/secretary.md の「A/B テストの計画」。

- **比べた判断（`compared`）:** `fresh` が回答し、比べる形の全部の記録がそろった判断。形が失敗しても記録があれば数える（失敗も比べる結果である）。
  飛ばした判断と、途中で落ちて記録がそろわない判断は数えない。常駐の会話が指示を受けられなかった判断（`unreceived`）も、比べていないので
  数えず、外した数を出す（#7810）
- **対の差（`compare_metrics`）:** 同じ判断の、形の値から `fresh` の値を引いた差の平均と信頼限界と、使った対の数。失敗した呼び出しと、選んだ形で
  呼べずに `fresh` に戻した呼び出しは、その形の値でないので差に入れず、件数だけを出す
"""

from __future__ import annotations

import json
import re
import statistics
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.domains.run.talk_form_decide import FRESH, RESUME, SECRETARY

# `fresh` の指示に、範囲外の Issueの共通ルール（#7568）を足した形
RULES = "fresh_rules"
# 比べる形 → 呼び出しの形（`talk_form_decide`）。`fresh` は計画が使う回答
FORMS: Mapping[str, str] = {FRESH: FRESH, RESUME: RESUME, SECRETARY: SECRETARY, RULES: FRESH}
OTHERS = tuple(arm for arm in FORMS if arm != FRESH)
# 対の差を出す値: 新しく読んだトークン・キャッシュの読み・秒・採点の点
METRICS = ("new_tokens", "cache_read_tokens", "seconds", "score")
# 信頼限界の水準。`fresh` と 3 つの形を同時に比べるので、全体の誤りを 5% に抑えるよう分ける（ボンフェローニの補正）
CONFIDENCE = 1 - 0.05 / len(OTHERS)
# 信頼限界を出す対の数の下限（これより少ないと t 分布の近似が合わない）
LEAST = 10
# 回答のうち、書くたびに変わる説明の文の項目。回答の違いに数えない
PROSE = frozenset({"reason", "evidence", "text", "title", "body", "note", "question"})
# 並びに意味のある項目。ほかの一覧は並びの違いを回答の違いに数えない
ORDERED = frozenset({"queue", "policy_order"})
# 呼び出しの記録の、常駐の会話が指示を受けられなかったかの項目（#7810）
UNRECEIVED = "unreceived"
# 項目 `UNRECEIVED` が無い前のバージョンの記録で、指示を受けられなかったと扱う失敗の理由。前のバージョンは、確認の画面で止まったのを時間の上限の失敗として残した。
# 理由は指示 ID の `:` で切れて「…が 300 秒で指示 supervisor」と残る（`judge_compare._keep_call`）
OLD_UNRECEIVED = re.compile(r"が [\d.]+ 秒で指示 |が時間の上限までに指示を受けられる状態にならない")

# 比べた判断を数えるのに使う、呼び出しの記録の項目
COUNTED_BY = ("judgment", "arm", "error", UNRECEIVED)


class Estimate(NamedTuple):
    """対の差の推定: 使った対の数・差の平均・信頼限界の下と上（対が少なければ None）。"""

    count: int
    mean: Optional[float]
    low: Optional[float]
    high: Optional[float]


def by_judgment(rows: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Mapping[str, Any]]]:
    """呼び出しの記録 `rows` を、判断の ID → 比べる形 → 記録にまとめる（飛ばした判断の行は除く）。"""
    found: dict[str, dict[str, Mapping[str, Any]]] = {}
    for r in rows:
        if r.get("skipped") is None:
            found.setdefault(r["judgment"], {})[r["arm"]] = r
    return found


def _never_received(row: Mapping[str, Any]) -> bool:
    """常駐の会話の記録 `row` が、指示を受けられなかった失敗か。"""
    if UNRECEIVED in row:
        return bool(row[UNRECEIVED])
    return row["error"] is not None and OLD_UNRECEIVED.search(row["error"]) is not None


def unreceived(rows: Iterable[Mapping[str, Any]]) -> set[str]:
    """常駐の会話が指示を受けられなかった判断の ID。"""
    return {j for j, arms in by_judgment(rows).items() if SECRETARY in arms and _never_received(arms[SECRETARY])}


def compared(rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Mapping[str, Any]]]:
    """比べた判断だけの、判断の ID → 比べる形 → 記録。"""
    left_out = unreceived(rows)
    return {
        j: arms for j, arms in by_judgment(rows).items() if set(arms) == set(FORMS) and arms[FRESH]["error"] is None and j not in left_out
    }


def add_counts(kept: Optional[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """前に数えた値 `kept` に、その後に増えた記録 `rows` を足した、比べた判断の数と、比べる形ごとの数・失敗の数（#7865）。

    記録がそろわない判断の行は、数えるのに使う項目だけを `pending` に残し、次に増えた分と合わせて数える。"""
    before = {"done": 0, "arms": {arm: {"count": 0, "failed": 0} for arm in FORMS}, "pending": []} if kept is None else kept
    waiting = [*before["pending"], *rows]
    found = compared(waiting)
    return {
        "done": before["done"] + len(found),
        "arms": {
            arm: {
                "count": had["count"] + len(found),
                "failed": had["failed"] + sum(arms[arm]["error"] is not None for arms in found.values()),
            }
            for arm, had in before["arms"].items()
        },
        "pending": [
            {k: r[k] for k in COUNTED_BY if k in r}
            for arms in by_judgment(waiting).values()
            if set(arms) != set(FORMS)
            for r in arms.values()
        ],
    }


def own_answer(row: Mapping[str, Any]) -> bool:
    """呼び出しの記録 `row` が、その形で回答したものか（失敗・`fresh` に戻したものでない）。"""
    return row["error"] is None and row["form"] == FORMS[row["arm"]]


def _canonical(value: Any) -> str:
    """キーの順にそろえた JSON の文。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _without_prose(value: Any, key: Optional[str] = None) -> Any:
    """回答 `value` から説明の文を除き、並びに意味の無い一覧をそろえたもの。"""
    if isinstance(value, Mapping):
        return {k: _without_prose(v, k) for k, v in value.items() if k not in PROSE}
    if isinstance(value, list):
        items = [_without_prose(v) for v in value]
        return items if key in ORDERED else sorted(items, key=_canonical)
    return value


def differs(answers: Collection[Mapping[str, Any]]) -> bool:
    """回答 `answers` の決めた中身が 1 つでも違うか。説明の文の違いは数えない。"""
    return len({_canonical(_without_prose(a)) for a in answers}) > 1


def _t_quantile(probability: float, freedom: int) -> float:
    """自由度 `freedom` の t 分布の分位点（正規分布の分位点からのコーニッシュ・フィッシャー展開の 3 項。`LEAST` 以上の対で使う）。"""
    z = statistics.NormalDist().inv_cdf(probability)
    terms = ((z**3 + z) / 4, (5 * z**5 + 16 * z**3 + 3 * z) / 96, (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / 384)
    return z + sum(term / freedom**n for n, term in enumerate(terms, 1))


def paired_estimate(diffs: Sequence[float]) -> Estimate:
    """対の差 `diffs` の平均と、水準 `CONFIDENCE` の信頼限界（対の t 検定と同じ）。"""
    count = len(diffs)
    if not count:
        return Estimate(0, None, None, None)
    mean = statistics.fmean(diffs)
    if count < LEAST:
        return Estimate(count, round(mean, 4), None, None)
    half = _t_quantile(1 - (1 - CONFIDENCE) / 2, count - 1) * statistics.stdev(diffs) / count**0.5
    return Estimate(count, round(mean, 4), round(mean - half, 4), round(mean + half, 4))


def compare_metrics(rows: Sequence[Mapping[str, Any]], grades: Mapping[str, Mapping[str, float]], target: int) -> dict[str, Any]:
    """比べた数と、比べる形ごとの集計。`grades` は判断の ID → 比べる形 → 採点の点。"""
    found = compared(rows)
    scored = {
        j: {arm: {**row, "score": grades[j].get(arm) if j in grades else None} for arm, row in arms.items()} for j, arms in found.items()
    }
    return {
        "target": target,
        "compared": len(found),
        "skipped": dict(Counter(r["skipped"] for r in rows if r.get("skipped") is not None)),
        "unreceived": len(unreceived(rows)),
        "confidence": round(CONFIDENCE, 4),
        "arms": [_arm_summary(arm, list(scored.values())) for arm in FORMS] if found else [],
    }


def _arm_summary(arm: str, judgments: Sequence[Mapping[str, Mapping[str, Any]]]) -> dict[str, Any]:
    """比べる形 `arm` の、失敗・戻した理由・会話を新しく始めた理由の件数と、値ごとの平均・`fresh` との対の差。"""
    rows = [arms[arm] for arms in judgments]
    good = [r for r in rows if own_answer(r)]
    return {
        "arm": arm,
        "calls": len(rows),
        "failed": sum(r["error"] is not None for r in rows),
        "back_to_fresh": dict(Counter(r["back_to_fresh"] for r in rows if r["back_to_fresh"])),
        "restarted": dict(Counter(r["restarted"] for r in rows if r["restarted"])),
        "means": {m: round(statistics.fmean(v), 4) if (v := [r[m] for r in good if r[m] is not None]) else None for m in METRICS},
        "diffs": None if arm == FRESH else {m: paired_estimate(_diffs(arm, m, judgments))._asdict() for m in METRICS},
    }


def _diffs(arm: str, metric: str, judgments: Sequence[Mapping[str, Mapping[str, Any]]]) -> list[float]:
    """同じ判断の、形 `arm` の値から `fresh` の値を引いた差。どちらかの値が無い判断は除く。"""
    pairs = [(arms[arm][metric], arms[FRESH][metric]) for arms in judgments if own_answer(arms[arm])]
    return [mine - base for mine, base in pairs if mine is not None and base is not None]
