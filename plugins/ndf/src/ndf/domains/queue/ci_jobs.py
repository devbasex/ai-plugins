"""CI の時間の見張り（`ci_time`。#6484）が読む、デフォルトブランチの最近の実行のジョブの所要時間と、ワークフローの `timeout-minutes`。

`World.ci_jobs` が GitHub から読んだ実行・ジョブ・ワークフローの本文を、ジョブごとの行（`workflow`・`job`・`seconds`・`conclusion`・`limit`）にする。
"""

from __future__ import annotations

import functools
import statistics
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, Optional

from ruamel.yaml import YAML

from ndf.adapters.ci import FAILING, PASSING
from ndf.contracts import facts
from ndf.domains.project.protect import workflow_doc

# 中央値を取る直近の回数
RUNS = 5
# `timeout-minutes` を書かないジョブの上限（GitHub Actions の既定）
DEFAULT_MINUTES = 360
TIMEOUT_KEY = "timeout-minutes"
EXPRESSION = "${{"
# 取り消しとして読む結論（表は contracts/domains/ci-outcomes.json）
CANCELLED = frozenset(facts.ids(facts.CI_OUTCOMES, outcome="cancelled"))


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


def _no_file(_path: str) -> Optional[str]:
    return None


def job_minutes(text: Optional[str], name: str, read: Callable[[str], Optional[str]] = _no_file) -> Optional[int]:
    """ワークフローの本文 `text` から、実行のジョブの名前 `name` に当たるジョブの `timeout-minutes`。書かなければ既定の値。
    当たるジョブが無いか、上限が式で決まらなければ None。

    `uses: ./<パス>` で同じリポジトリのワークフローを呼ぶジョブの下のジョブ（`<呼ぶ側の名前> / <名前>`）は、`read` で読んだ呼ばれる側の本文から引く（#6819）。"""
    doc = workflow_doc(YAML(typ="safe"), text) if text is not None else {}
    jobs = doc["jobs"] if isinstance(doc.get("jobs"), dict) else {}
    for key, job in jobs.items():
        spec = job if isinstance(job, dict) else {}
        label = str(spec["name"]) if "name" in spec else str(key)
        called = str(spec["uses"]) if "uses" in spec else ""
        if called.startswith("./") and name.startswith(f"{label} / "):
            return job_minutes(read(called.removeprefix("./")), name.removeprefix(f"{label} / "), read)
        if _names_job(label, name):
            minutes = spec[TIMEOUT_KEY] if TIMEOUT_KEY in spec else DEFAULT_MINUTES
            return minutes if isinstance(minutes, int) and not isinstance(minutes, bool) else None
    return None


def job_rows(
    run: Mapping[str, Any], jobs: Sequence[Mapping[str, Any]], text: Optional[str], read: Callable[[str], Optional[str]] = _no_file
) -> list[dict[str, Any]]:
    """実行 `run` のジョブ `jobs`（`GET /actions/runs/<id>/jobs` の行）を、所要の秒と上限の分の行にする。ワークフローの本文は `text`、そこから呼ぶワークフローの本文は `read` で読む。
    動かなかった（時刻が無い・所要が 0 秒の `skipped`・ランナーが付かないまま終わった）ジョブと、上限の決まらないジョブは外す。
    ランナーが付かないジョブの `started_at` は作られた時刻で、ランナーの待機を所要に数えてしまう（#6805）。
    上限に達する前に取り消されたジョブも外す。所要は途中までで、通ったか落ちたかも分からない。"""
    rows = []
    for job in jobs:
        limit = job_minutes(text, str(job["name"]), read)
        # `runner_name` は、ランナーが付かなければ null（古い行は項目を持たない）
        if limit is None or not job["started_at"] or not job["completed_at"] or not job["conclusion"] or not job.get("runner_name"):
            continue
        seconds = (datetime.fromisoformat(job["completed_at"]) - datetime.fromisoformat(job["started_at"])).total_seconds()
        if job["conclusion"] in CANCELLED and seconds < limit * 60:
            continue
        if seconds > 0:
            rows.append({"workflow": run["name"], "job": job["name"], "seconds": seconds, "conclusion": job["conclusion"], "limit": limit})
    return rows


def read_job_rows(hub: Any, runs: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """新しい順の実行 `runs`（`github_actions.branch_runs`）のうちワークフローごとに直近の実行の、ジョブの行（新しい順。`job_rows`）。
    上限は最新の実行のコミットのワークフローから読む。`hub` は `github.GitHub`（CI の時間の見張りと課題発見の材料が使う）。"""
    rows: list[dict[str, Any]] = []

    @functools.cache
    def read(path: str) -> Optional[str]:
        text: Optional[str] = hub.files_at([runs[0]["head_sha"]], path)[0][0]
        return text

    for run in recent_runs(runs):
        rows += job_rows(run, hub.run_jobs(run["id"]), read(str(run["path"]).partition("@")[0]), read)
    return rows


def _timed_out(row: Mapping[str, Any]) -> bool:
    return row["conclusion"] not in PASSING and row["seconds"] >= int(row["limit"]) * 60


def slow_jobs(rows: Sequence[Mapping[str, Any]], ratio: float, count: int = RUNS) -> list[dict[str, Any]]:
    """新しい順のジョブの行（`ci_jobs.job_rows`）から、直近 `count` 回の中央値が上限の `ratio` を超えるか、時間切れの回があるジョブ。
    時間切れ（`timeouts`）と失敗（`failures`）は分けて数える。"""
    grouped: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for row in rows:
        grouped.setdefault((row["workflow"], row["job"]), []).append(row)
    found = []
    for (workflow, job), got in grouped.items():
        recent = got[:count]
        limit = int(recent[0]["limit"])
        median = statistics.median(r["seconds"] for r in recent)
        timeouts = sum(1 for r in recent if _timed_out(r))
        failures = sum(1 for r in recent if r["conclusion"] in FAILING and not _timed_out(r))
        if median > limit * 60 * ratio or timeouts:
            found.append(
                {
                    "workflow": workflow,
                    "job": job,
                    "median": median,
                    "limit": limit,
                    "runs": len(recent),
                    "timeouts": timeouts,
                    "failures": failures,
                }
            )
    return found
