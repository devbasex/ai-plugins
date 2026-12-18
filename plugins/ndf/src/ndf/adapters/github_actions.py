"""GitHub Actions の実行の読み取り（`ndf supervisor` が、コミットに対する定時の実行を見分けるのに使う。#6094。ブランチの終わった実行。#6484）と、落ちたジョブの再実行（#6362）。

`adapters/github.py` の `GitHub` の REST の 1 回の要求（`rest`）で送り、子のプロセスは起動しない。
"""

from __future__ import annotations

from ndf.adapters.github import GitHub
from ndf.adapters.github_pulls import PER_PAGE


def commit_runs(hub: GitHub, sha: str) -> list[dict]:
    """コミット `sha` に対する、workflow と起動のイベントを問わない実行（`event`・`check_suite_id` を持つ。最初の 1 ページ 100 件。#6094）。"""
    body = hub.rest("GET", f"/repos/{hub.repo}/actions/runs", params={"head_sha": sha, "per_page": PER_PAGE})
    return list(body["workflow_runs"])


def rerun_failed_jobs(hub: GitHub, run_id: int) -> None:
    """実行 `run_id` の落ちたジョブと、それに続くジョブだけを再実行する（`gh run rerun <ID> --failed` と同じ）。実行が終わっていなければ `GitHubError`。"""
    hub.rest("POST", f"/repos/{hub.repo}/actions/runs/{int(run_id)}/rerun-failed-jobs")


def branch_runs(hub: GitHub, branch: str) -> list[dict]:
    """ブランチ `branch` の終わった実行（新しい順。`workflow_id`・`name`・`path`・`head_sha` を持つ。最初の 1 ページ 100 件。#6484）。"""
    params = {"branch": branch, "status": "completed", "per_page": PER_PAGE}
    return list(hub.rest("GET", f"/repos/{hub.repo}/actions/runs", params=params)["workflow_runs"])
