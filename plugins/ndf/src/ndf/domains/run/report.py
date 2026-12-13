"""`ndf run` の記録（`.ndf/run/<番号>.json`）から、Issue ごとの時間と費用を集計する（`ndf run --report`。#5768）。

着手からマージまでの時間は、最初の工程の始まりから、工程の定義の `lead_until` の工程（マージ）が通った時まで。まだ通っていなければ None。
工程ごとの時間は、同じ工程（直す工程も）を行った時間の合計。時間はすべて秒。
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ndf.domains.run import flow


def _seconds(start: str, end: str) -> int:
    return int((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds())


def row(data: Mapping[str, Any], until: str) -> dict[str, Any]:
    """1 つの Issue の記録を集計した 1 行。`until` は着手からマージまでの終わりにする工程。"""
    times = [t for t in data["times"] if t["end"]]
    steps: Counter[str] = Counter()
    for t in times:
        steps[t["step"]] += _seconds(t["start"], t["end"])
    merged = [t for t in times if t["step"] == until and t["ok"]]
    lead = _seconds(data["times"][0]["start"], merged[-1]["end"]) if merged else None
    return {
        "kind": "issue",
        "name": f"#{data['issue']}",
        "result": data.get("status"),
        "pr": data.get("pr"),
        "lead_seconds": lead,
        "steps": dict(steps),
        "usd": data["usd"],
        "repairs": data["repairs"],
    }


def rows(folder: Path, until: str, numbers: Sequence[int] = ()) -> list[dict[str, Any]]:
    """`folder` の記録を Issue の番号の順に集計する。`numbers` を渡せばその Issue だけ。"""
    found = sorted((int(p.stem), p) for p in folder.glob("*.json") if p.stem.isdigit())
    wanted = set(numbers)
    return [row(flow.read(p, n), until) for n, p in found if not wanted or n in wanted]


def medians(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """マージまで終わった Issue の、着手からマージまでの時間と費用の中央値。"""
    done = [i for i in items if i["lead_seconds"] is not None]
    if not done:
        return {"merged": 0, "lead_seconds_median": None, "usd_median": None}
    return {
        "merged": len(done),
        "lead_seconds_median": statistics.median(i["lead_seconds"] for i in done),
        "usd_median": round(statistics.median(i["usd"] for i in done), 4),
    }


def minutes(seconds: Optional[float]) -> str:
    return "-" if seconds is None else f"{seconds / 60:.1f} 分"


def release_note(items: Sequence[Mapping[str, Any]], pulls: Sequence[int]) -> str:
    """リリースの PR の本文に載せる、そのリリースに入った Issue（PR の番号で選ぶ）の時間と費用の中央値。入った Issue が無ければ空。"""
    got = medians([i for i in items if i["pr"] in set(pulls)])
    if not got["merged"]:
        return ""
    return (
        f"## ndf run の実測\n\n{got['merged']} 件の Issue: 着手からマージまでの中央値 {minutes(got['lead_seconds_median'])}、"
        f"費用の中央値 ${got['usd_median']}"
    )


COLUMNS = (
    ("Issue", "name"),
    ("結果", "result"),
    ("PR", "pr"),
    ("着手からマージ", lambda r: minutes(r["lead_seconds"])),
    ("費用（USD）", "usd"),
    ("直した回数", "repairs"),
    ("工程ごと（分）", lambda r: " ".join(f"{k}={v / 60:.1f}" for k, v in r["steps"].items())),
)
