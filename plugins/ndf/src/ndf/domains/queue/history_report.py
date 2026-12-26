"""計画の履歴（`history`）と `ndf run` の記録から、NDF のバージョンと処理の種類ごとの回数・失敗・所要・使用量を出す（`ndf supervisor --report`。#6642）。

- 回数は、判断と利用の記録の突き合わせなら終わりの行、ほかの処理なら起動の行を数える。所要は終わりの行の秒で、起動に失敗した行も失敗に数える
- `ndf run` の工程は種類 `run.<工程>` で数える。記録は流し直すたびに前の回の工程を引き継ぐので、Issue・工程・始まりの時刻が同じものを 1 回と数える。
  終わっていない工程と、することが無くて省いた工程は数えない。人の承認を待って止まった工程は失敗に数えない
- 工程ごとの使用量を残していない記録（この集計より前のバージョンが書いた分）は、Issue の合計との差を種類 `run.unsplit`（回数 0）に出す
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.core import places
from ndf.domains.queue import history
from ndf.domains.run import flow, record, report, spend

UNSPLIT = "unsplit"


class Done(NamedTuple):
    """数える処理 1 件。`counted` は回数に入れるか（子の終わりの行は起動の行で数えたので入れない）。"""

    at: str
    version: Optional[str]
    kind: str
    counted: bool
    failed: bool
    seconds: Optional[float]
    usage: Optional[Mapping[str, Any]]
    error: Optional[str] = None


def plan_parts(rows: Iterable[Mapping[str, Any]]) -> list[Done]:
    """計画の履歴の行。"""
    return [
        Done(
            r["at"],
            r["version"],
            r["kind"],
            r["event"] == (history.END if r["kind"] in history.END_ONLY else history.LAUNCH),
            not r["ok"],
            r["seconds"] if r["event"] == history.END else None,
            r["usage"],
            r["error"],
        )
        for r in rows
    ]


def run_parts(turns: Sequence[Mapping[str, Any]]) -> list[Done]:
    """1 つの Issue の回ごとの記録 `turns`（回の順）の工程。回をまたいで引き継いだ工程は 1 回だけ数える。"""
    steps = {(t["step"], t["start"]): t for data in turns for t in data["times"]}
    ended = [t for t in steps.values() if t["end"]]
    out = [
        Done(
            t["end"],
            t.get("version"),
            f"{history.RUN}.{t['step']}",
            True,
            not t["ok"] and not flow.set_aside(t),
            (datetime.fromisoformat(t["end"]) - datetime.fromisoformat(t["start"])).total_seconds(),
            t.get(flow.STEP_SPENT),
        )
        for t in ended
        if not t.get("skipped")
    ]
    left = _unsplit({**flow.first_record(0), **turns[-1]}, [t[flow.STEP_SPENT] for t in steps.values() if flow.STEP_SPENT in t])
    if ended and left is not None:
        last = max(ended, key=lambda t: datetime.fromisoformat(t["end"]))
        out.append(Done(last["end"], last.get("version"), f"{history.RUN}.{UNSPLIT}", False, False, None, left))
    return out


def _unsplit(data: Mapping[str, Any], split: Sequence[Mapping[str, Any]]) -> Optional[dict[str, Any]]:
    """Issue の使用量の合計 `data` のうち、工程ごとに残した分 `split` に入っていない分。無ければ None。"""
    whole, known = spend.summed([data[spend.TOKENS]]), spend.total(split)
    tokens = {k: max(whole[k] - known[spend.TOKENS][k], 0) for k in whole}
    usd, paid = (round(max(data[k] - known[k], 0.0), 4) for k in (spend.USD, spend.PAID))
    # 工程ごとの額は 1 回ごとに丸めるので、丸めの差だけなら出さない
    return {spend.USD: usd, spend.PAID: paid, spend.TOKENS: tokens} if any(tokens.values()) or usd >= 0.01 else None


def _group(parts: Sequence[Done]) -> dict[str, Any]:
    seconds = [p.seconds for p in parts if p.seconds is not None]
    errors = [p for p in parts if p.error]
    return {
        "count": sum(p.counted for p in parts),
        "failed": sum(p.failed for p in parts),
        "seconds": round(sum(seconds), 1) if seconds else None,
        "seconds_median": round(statistics.median(seconds), 1) if seconds else None,
        **spend.total(p.usage for p in parts if p.usage is not None),
        "last_error": max(errors, key=lambda p: datetime.fromisoformat(p.at)).error if errors else None,
    }


def rows_by_kind(parts: Iterable[Done]) -> list[dict[str, Any]]:
    """期間の全体の、処理の種類ごとの集計。"""
    groups: dict[str, list[Done]] = {}
    for p in parts:
        groups.setdefault(p.kind, []).append(p)
    return [{"name": kind, **_group(found)} for kind, found in sorted(groups.items())]


def rows_by_version(parts: Iterable[Done]) -> list[dict[str, Any]]:
    """バージョンと処理の種類ごとの集計（結果の items の行）。バージョンを記録していなければ `version` は None。"""
    groups: dict[Optional[str], list[Done]] = {}
    for p in parts:
        groups.setdefault(p.version, []).append(p)
    return [
        {"kind": "process", "version": v, **row}
        for v, found in sorted(groups.items(), key=lambda g: str(g[0]))
        for row in rows_by_kind(found)
    ]


def run_parts_since(repo: Path, since: datetime) -> list[Done]:
    """リポジトリ `repo` の `ndf run` の記録の、`since` から後に終わった工程。"""
    runs = record.issue_turns(places.resolve("ndf-run", repo))
    return [p for turns in runs.values() for p in run_parts(turns) if datetime.fromisoformat(p.at) >= since]


def collect(folder: Path, repos: Iterable[str], since: datetime) -> list[Done]:
    """`since` から後に終わった（起動した）処理。`folder` は計画の保存先、`repos` は `ndf run` の記録も読むリポジトリ（無くなったものは飛ばす）。"""
    rows = history.read(folder, since)
    parts = plan_parts(rows)
    for repo in sorted({*repos, *(r["repo"] for r in rows)}):
        if Path(repo).is_dir():
            parts += run_parts_since(Path(repo), since)
    return parts


COLUMNS = (
    ("バージョン", "version"),
    ("処理", "name"),
    ("回数", "count"),
    ("失敗", "failed"),
    ("所要の合計", lambda r: report.minutes(r["seconds"])),
    ("所要の中央値", lambda r: report.minutes(r["seconds_median"])),
    *report.USED_COLUMNS,
    ("最後の失敗", "last_error"),
)
