"""CI の時間の見張り（`ci_time`。#6484）が読む、デフォルトブランチの最近の実行のジョブの所要時間と、ワークフローの `timeout-minutes`。

`World.ci_jobs` が GitHub から読んだ実行・ジョブ・ワークフローの本文を、ジョブごとの行（`workflow`・`job`・`seconds`・`conclusion`・`limit`）にする。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Optional

from ruamel.yaml import YAML

from ndf.domains.project.protect import workflow_doc

# 中央値を取る直近の回数
RUNS = 5
# `timeout-minutes` を書かないジョブの上限（GitHub Actions の既定）
DEFAULT_MINUTES = 360
TIMEOUT_KEY = "timeout-minutes"
EXPRESSION = "${{"


def recent_runs(runs: Sequence[Mapping[str, Any]], count: int = RUNS) -> list[Mapping[str, Any]]:
    """新しい順の実行 `runs` から、ワークフローごとに新しい `count` 回を取る。"""
    kept: Counter[Any] = Counter()
    picked = []
    for run in runs:
        kept[run["workflow_id"]] += 1
        if kept[run["workflow_id"]] <= count:
            picked.append(run)
    return picked


def _names_job(label: str, name: str) -> bool:
    """ワークフローのジョブの名前 `label` が、実行のジョブの名前 `name` に当たるか。マトリクス（`<名前> (<値>)`）と、名前の式より前の一致も当てる。"""
    head = label.split(EXPRESSION, 1)[0]
    return name == label or name.startswith(f"{label} (") or (EXPRESSION in label and bool(head) and name.startswith(head))


def job_minutes(text: Optional[str], name: str) -> Optional[int]:
    """ワークフローの本文 `text` から、実行のジョブの名前 `name` に当たるジョブの `timeout-minutes`。書かなければ既定の値。
    当たるジョブが無いか、上限が式で決まらなければ None。"""
    doc = workflow_doc(YAML(typ="safe"), text) if text is not None else {}
    jobs = doc["jobs"] if isinstance(doc.get("jobs"), dict) else {}
    for key, job in jobs.items():
        spec = job if isinstance(job, dict) else {}
        if _names_job(str(spec["name"]) if "name" in spec else str(key), name):
            minutes = spec[TIMEOUT_KEY] if TIMEOUT_KEY in spec else DEFAULT_MINUTES
            return minutes if isinstance(minutes, int) and not isinstance(minutes, bool) else None
    return None


def job_rows(run: Mapping[str, Any], jobs: Sequence[Mapping[str, Any]], text: Optional[str]) -> list[dict[str, Any]]:
    """実行 `run` のジョブ `jobs`（`GET /actions/runs/<id>/jobs` の行）を、所要の秒と上限の分の行にする。ワークフローの本文は `text`。
    動かなかった（時刻が無い・所要が 0 秒の `skipped`）ジョブと、上限の決まらないジョブは外す。"""
    rows = []
    for job in jobs:
        limit = job_minutes(text, str(job["name"]))
        if limit is None or not job["started_at"] or not job["completed_at"] or not job["conclusion"]:
            continue
        seconds = (datetime.fromisoformat(job["completed_at"]) - datetime.fromisoformat(job["started_at"])).total_seconds()
        if seconds > 0:
            rows.append({"workflow": run["name"], "job": job["name"], "seconds": seconds, "conclusion": job["conclusion"], "limit": limit})
    return rows
