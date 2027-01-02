"""健全さの見張りの見るもの `pr-ci-time` と `test-growth`（#7202）の材料: PR の CI の成功した直近の数回の、全体の時間・ジョブと手順の時間・
テストごとの秒。GitHub から読み、AI は呼ばない。

- 1 回は、PR の同じコミットで起動した実行の全部である。同じワークフローが後から起動し直した実行（ラベルや説明の編集など）は数えない
- 成功は、どの実行も流し直さずに通った回だけである。流し直した回は、人が気づくまでの待ちが時間に入る
- テストは、CI が保存した JUnit の成果物（設定の `test.ci.junit_artifacts` の名前）だけから読む。差分に関係するテストだけを流す CI があるので、
  直近の数回のうち、テストの件数が最も多い回を使う
"""

from __future__ import annotations

import functools
import statistics
from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import ci, github, github_actions
from ndf.adapters.github_limits import GitHubError
from ndf.core import json_pointer
from ndf.domains.queue import debt_run
from ndf.domains.queue.ci_jobs import RUNS
from ndf.domains.run import destination
from ndf.testing import junit

# JUnit の成果物の名前の設定の位置
JUNIT = "/test/ci/junit_artifacts"


class Pass(NamedTuple):
    """PR の CI が成功した 1 回。時間は分で、`jobs` と `steps` は名前 → 時間。"""

    commit: str
    minutes: float
    runs: tuple[int, ...]
    jobs: Mapping[str, float]
    steps: Mapping[str, float]


class Seen(NamedTuple):
    """読んだ結果。`tests` はテストの名前 → 秒で、読めなければ空にして `why` に理由を持つ。"""

    passes: tuple[Pass, ...]
    tests: Mapping[str, float]
    why: str


def _minutes(row: Mapping[str, Any]) -> Optional[float]:
    """ジョブか手順の所要の分。動かなかったものは None。"""
    if not row["started_at"] or not row["completed_at"]:
        return None
    took = (datetime.fromisoformat(row["completed_at"]) - datetime.fromisoformat(row["started_at"])).total_seconds() / 60
    return took if took > 0 else None  # 省いたジョブは、始まりと終わりが同じ時刻になる


def _pass_of(hub: github.GitHub, commit: str, runs: Sequence[Mapping[str, Any]]) -> Optional[Pass]:
    """コミット `commit` の実行 `runs` の時間。成功していないか、動いたジョブが無ければ None。"""
    if any(run["conclusion"] not in ci.PASSING or run["run_attempt"] > 1 for run in runs):
        return None
    ordered = sorted(runs, key=lambda run: datetime.fromisoformat(run["created_at"]))
    start = end = datetime.fromisoformat(ordered[0]["created_at"])
    used, jobs, steps = [], dict[str, float](), dict[str, float]()
    for run in ordered:
        if datetime.fromisoformat(run["created_at"]) > end and used:
            break  # 前の実行がすべて終わった後に、別の出来事で起動した
        used.append(int(run["id"]))
        for job in hub.run_jobs(run["id"]):
            took = _minutes(job)
            if took is None:
                continue
            name = f"{run['name']} / {job['name']}"
            jobs[name], end = took, max(end, datetime.fromisoformat(job["completed_at"]))
            steps.update({f"{name} / {s['name']}": m for s in job["steps"] if (m := _minutes(s)) is not None})
    return Pass(commit, (end - start).total_seconds() / 60, tuple(used), jobs, steps) if jobs else None


def recent_passes(hub: github.GitHub) -> tuple[Pass, ...]:
    """PR の CI の成功した直近の `ci_jobs.RUNS` 回（新しい順）。"""

    def found() -> Iterator[Pass]:
        for commit, runs in github_actions.pull_runs(hub).items():
            one = _pass_of(hub, commit, runs)
            if one is not None:
                yield one

    return tuple(one for one, _ in zip(found(), range(RUNS)))


def _pass_tests(hub: github.GitHub, one: Pass, glob: str) -> dict[str, float]:
    """1 回の CI の JUnit の成果物の、テストの名前 → 秒。取得しない大きさなら `JunitError`。"""
    hits = [hit for run in one.runs for hit in ci.junit_hits(hub.run_artifacts(run), glob)]  # noqa: NDF201 上限: 1 つのコミットのワークフローの数
    if big := ci.oversize_reason(hits):
        raise junit.JunitError(big)
    return junit.junit_seconds(xml for hit in hits for xml in junit.xml_members(hub.artifact_zip(int(hit["id"]))))


def read_tests(hub: github.GitHub, passes: Sequence[Pass], glob: Optional[str]) -> tuple[dict[str, float], str]:
    """直近の数回のうち、テストの件数が最も多い回のテスト → 秒と、読めなければその理由。"""
    if not glob:
        return {}, "設定の test.ci.junit_artifacts（JUnit の成果物の名前）が無い"
    most: dict[str, float] = {}
    why = f"PR の CI が、JUnit の成果物（{glob}）にテストの結果を保存していない"
    for one in passes:
        try:
            most = max(most, _pass_tests(hub, one, glob), key=len)
        except (GitHubError, junit.JunitError) as exc:
            why = f"コミット {one.commit[:8]} の JUnit の成果物を読めない: {exc}"
    return most, "" if most else why


@functools.lru_cache(maxsize=1)
def read_pr_ci(main: Path) -> Seen:
    """`main` のリポジトリの PR の CI を読む。1 回の測りの中で 2 つの見るものが使うので、2 度目は読み直さない。"""
    base = debt_run.patrol_base(main)
    hub = github.GitHub(base.git.remote_repo(), github.client())
    passes = recent_passes(hub)
    if not passes:
        return Seen((), {}, "PR で起動した GitHub Actions の実行に、成功した回が無い")
    return Seen(passes, *read_tests(hub, passes, json_pointer.value_of(destination.project_at(main, base.head), JUNIT)))


def longest_medians(rows: Sequence[Mapping[str, float]], most: int) -> dict[str, float]:
    """名前ごとの中央値の、大きい順に `most` 個。"""
    names = {name for row in rows for name in row}
    return largest({name: statistics.median(row[name] for row in rows if name in row) for name in names}, most)


def largest(values: Mapping[str, float], most: int) -> dict[str, float]:
    """値の大きい順（同じなら名前の順）に `most` 個。"""
    return dict(sorted(values.items(), key=lambda row: (-row[1], row[0]))[:most])
