#!/usr/bin/env python3
"""必須のチェックごとの所要時間の中央値を、Pull Request と merge queue に分けて遅い順に出す（#6066）。読むだけで、何も書かない。

    python3 experimental/ndf/required_check_seconds.py [--branch main] [--runs 25]

ワークフローごとに、成功した直近の実行を `--runs` 件ずつ読む。必須のチェックの名前はブランチの保護の規則から読む。

- 終わるまで: ワークフローの実行が始まってから、そのチェックが終わるまで（`needs` の先のジョブと runner の待ちを含む）。マージの待ちを決める値
- ジョブだけ: そのチェックのジョブが動いた秒

省いたテスト（文書だけの PR など）の実行も含む。変更の前後は同じ件数で比べる。
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

EVENTS = ("pull_request", "merge_group")


def api(path: str):
    return json.loads(subprocess.run(["gh", "api", path], capture_output=True, text=True, check=True).stdout)


def seconds(start: str, end: str) -> float:
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()


def rows(pairs: Iterable[tuple[dict, dict]], required: set[str]) -> list[tuple[str, int, float, float]]:
    """（実行, ジョブ）の組から、必須のチェックの（名前, 件数, 終わるまでの中央値, ジョブだけの中央値）を遅い順に返す。"""
    total, own = defaultdict(list), defaultdict(list)
    for run, job in pairs:
        if job["name"] in required and job["conclusion"] == "success":
            total[job["name"]].append(seconds(run["run_started_at"], job["completed_at"]))
            own[job["name"]].append(seconds(job["started_at"], job["completed_at"]))
    found = [(n, len(v), statistics.median(v), statistics.median(own[n])) for n, v in total.items()]
    return sorted(found, key=lambda r: -r[2])


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--branch", default="main")
    p.add_argument("--runs", type=int, default=25)
    a = p.parse_args()
    repo = "repos/{owner}/{repo}"  # gh が今のリポジトリへ置き換える
    rules = api(f"{repo}/rules/branches/{a.branch}")
    required = {c["context"] for r in rules if r["type"] == "required_status_checks" for c in r["parameters"]["required_status_checks"]}
    workflows = [w["id"] for w in api(f"{repo}/actions/workflows?per_page=100")["workflows"] if w["path"].startswith(".github/")]
    with ThreadPoolExecutor(8) as pool:
        for event in EVENTS:
            paths = [f"{repo}/actions/workflows/{w}/runs?event={event}&status=success&per_page={a.runs}" for w in workflows]
            runs = [r for got in pool.map(api, paths) for r in got["workflow_runs"]]
            jobs = pool.map(api, [f"{repo}/actions/runs/{r['id']}/jobs?per_page=100" for r in runs])
            print(f"{event}\n終わるまで  ジョブだけ  件数  チェック（秒の中央値）")
            for name, n, total, own in rows([(r, j) for r, got in zip(runs, jobs) for j in got["jobs"]], required):
                print(f"{total:>8.0f}  {own:>8.0f}  {n:>4}  {name}")


if __name__ == "__main__":
    main()
