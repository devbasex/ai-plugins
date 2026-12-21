#!/usr/bin/env python3
"""工程の効き目の評価の、AI を呼ばない段を進める（#6826。設計は docs/ndf/detail/pipeline-benchmark.md）。

問題を選ぶ・試しの実費から全体の費用を見積もる・結果を表にする、の 3 つだけを行う。問題の一覧を取る段・解かせる段・採点の段は
`pipeline_benchmark_run.py` にある。

    python3 experimental/ndf/pipeline_benchmark.py select --instances <問題の一覧.jsonl> --after <YYYY-MM-DD> --count <数> --seed <種>
    python3 experimental/ndf/pipeline_benchmark.py estimate --results <結果.jsonl> --count <数> [--ask .ndf/ask.json]
    python3 experimental/ndf/pipeline_benchmark.py report --results <結果.jsonl>

- 問題の一覧: 1 行 1 問の JSON。`instance_id` と `created_at`（ISO 8601）を持つ
- 結果: 1 行が 1 問 × 1 つの比べる形。`instance_id`・`form`（`FORMS` のどれか）・`resolved`（真偽）・`usd`・`seconds`・
  `failure`（解けなかった問題だけ。`FAILURES` のどれか）を持つ

`estimate` は、見積もりが `.ndf/ask.json` の `cost.threshold_usd`（無ければ 0）を超えると終了コード 3 で終わる。
全体を流す前に `ndf-ask:cost` で承認を受ける合図である。
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from collections import Counter
from datetime import date, datetime
from pathlib import Path

# 比べる形（設計の「比べる形」）。並びは表の行の順。
FORMS = {
    "single": "1 回で書かせる（工程なし）",
    "light": "ndf run の light のモード",
    "standard": "ndf run の standard のモード",
}

# 解けなかった問題の分類（設計の「落ちた問題の分類」）。
LEAK = "leak"
FAILURES = {
    "no_patch": "差分が出ない",
    "patch_failed": "差分が当たらない",
    "tests_failed": "採点のテストが落ちる",
    "stopped": "工程が止まった（人の判断待ち・上限）",
    "harness_error": "採点の環境の誤り",
    LEAK: "答えを見た疑い（無効）",
}

NEEDS_APPROVAL = 3
Z95 = 1.96


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def select(instances: list[dict], after: date, count: int, seed: int) -> list[str]:
    """`after` より後に作られた問題から、`seed` で `count` 問を選ぶ。同じ入力からはいつも同じ問題が返る。"""
    pool = sorted(i["instance_id"] for i in instances if datetime.fromisoformat(i["created_at"]).date() > after)
    if count > len(pool):
        raise ValueError(f"選べる問題が {len(pool)} 問しかない（{count} 問を求めた）")
    return sorted(random.Random(seed).sample(pool, count))


def threshold_usd(ask: Path) -> float:
    """`.ndf/ask.json` の `cost.threshold_usd`。ファイルか値が無ければ 0（docs の asking.md の既定）。"""
    if not ask.is_file():
        return 0.0
    value = json.loads(ask.read_text(encoding="utf-8")).get("cost", {}).get("threshold_usd", 0)
    return float(value)


def _by_form(results: list[dict]) -> dict[str, list[dict]]:
    unknown = {r["form"] for r in results} - FORMS.keys()
    if unknown:
        raise ValueError(f"比べる形に無い値: {sorted(unknown)}")
    return {f: [r for r in results if r["form"] == f] for f in FORMS if any(r["form"] == f for r in results)}


def estimate(results: list[dict], count: int, threshold: float) -> dict:
    """試しの 1 問の実費（中央値と最大）に `count` を掛けて、全体の費用を比べる形ごとに見積もる。"""
    forms = {
        f: {
            "trial": len(rows),
            "median_usd": statistics.median(r["usd"] for r in rows),
            "max_usd": max(r["usd"] for r in rows),
        }
        for f, rows in _by_form(results).items()
    }
    total = sum(v["median_usd"] for v in forms.values()) * count
    upper = sum(v["max_usd"] for v in forms.values()) * count
    return {
        "count": count,
        "forms": forms,
        "total_usd": round(total, 2),
        "upper_usd": round(upper, 2),
        "threshold_usd": threshold,
        "needs_approval": total > threshold,
    }


def wilson(k: int, n: int) -> tuple[float, float]:
    """解けた割合の 95% の幅（Wilson の区間）。件数が少ないほど広い。"""
    p = k / n
    center = (p + Z95**2 / (2 * n)) / (1 + Z95**2 / n)
    half = Z95 * math.sqrt(p * (1 - p) / n + Z95**2 / (4 * n * n)) / (1 + Z95**2 / n)
    return max(0.0, center - half), min(1.0, center + half)


def report(results: list[dict]) -> str:
    """比べる形ごとの点・幅・費用・時間と、落ちた問題の分類の Markdown の表。答えを見た疑いの行は、分類にだけ数えて点・費用・時間から外す。"""
    groups = _by_form(results)
    unknown = {r["failure"] for r in results if not r["resolved"]} - FAILURES.keys()
    if unknown:
        raise ValueError(f"落ちた問題の分類に無い値: {sorted(unknown)}")
    lines = [
        "| 比べる形 | 問題 | 解けた | 割合 | 95% の幅 | 費用の計（USD） | 1 問の費用の中央値（USD） | 1 問の時間の中央値（秒） |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for f, group in groups.items():
        rows = [r for r in group if r["failure"] != LEAK]
        if not rows:  # 全部が無効なら、割合も中央値も無い
            lines.append(f"| {FORMS[f]} | 0 | 0 | — | — | — | — | — |")
            continue
        n, k = len(rows), sum(1 for r in rows if r["resolved"])
        lo, hi = wilson(k, n)
        lines.append(
            f"| {FORMS[f]} | {n} | {k} | {k / n:.0%} | {lo:.0%}〜{hi:.0%} | {sum(r['usd'] for r in rows):.2f} | "
            f"{statistics.median(r['usd'] for r in rows):.2f} | {statistics.median(r['seconds'] for r in rows):.0f} |"
        )
    lines += ["", "| 比べる形 | " + " | ".join(FAILURES.values()) + " |", "| --- |" + " --- |" * len(FAILURES)]
    for f, rows in groups.items():
        c = Counter(r["failure"] for r in rows if not r["resolved"])
        lines.append(f"| {FORMS[f]} | " + " | ".join(str(c[k]) for k in FAILURES) + " |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select", help="問題を無作為に選ぶ")
    s.add_argument("--instances", type=Path, required=True)
    s.add_argument("--after", type=date.fromisoformat, required=True, help="この日より後に作られた問題だけを選ぶ")
    s.add_argument("--count", type=int, required=True)
    s.add_argument("--seed", type=int, required=True)
    e = sub.add_parser("estimate", help="試しの実費から全体の費用を見積もる")
    e.add_argument("--results", type=Path, required=True)
    e.add_argument("--count", type=int, required=True)
    e.add_argument("--ask", type=Path, default=Path(".ndf/ask.json"))
    r = sub.add_parser("report", help="結果を表にする")
    r.add_argument("--results", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "select":
        print("\n".join(select(read_jsonl(a.instances), a.after, a.count, a.seed)))
        return 0
    if a.cmd == "estimate":
        out = estimate(read_jsonl(a.results), a.count, threshold_usd(a.ask))
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return NEEDS_APPROVAL if out["needs_approval"] else 0
    sys.stdout.write(report(read_jsonl(a.results)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
