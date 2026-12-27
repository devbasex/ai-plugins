"""デフォルトブランチの先頭の CI の失敗を、マージを止めるものと止めないものに分ける（#6094）。ジョブの準備（ランナーの用意・サービスの
コンテナのイメージの取得）だけで落ちたかを見分け、落ちたジョブを流し直す（#6660）。GitHub の読み書きだけを持ち、何回まで流し直すか・
マージを止めるかは `base_guard.guard_repo` が決める。

テストのステップに入って落ちたジョブが 1 つでもあれば流し直さない。テストの失敗を流し直しで隠さないためである。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.adapters import ci, github_actions
from ndf.adapters.github import GitHub
from ndf.domains.project import measure_ci
from ndf.domains.queue.shape import LOOSE

# GitHub Actions がジョブの手順の前に置く、準備のステップの名前（ランナーの用意・サービスのコンテナのイメージの取得）
SETUP_STEPS = frozenset({"Set up job", "Initialize containers"})
# 定期実行の起動のイベント
SCHEDULE = "schedule"


def _failed_in_setup(job: Mapping[str, Any]) -> bool:
    """ジョブ（`GET /actions/jobs/<id>` の本文）が、手順に入る前の準備のステップで落ちたか。ステップが 1 つも無ければ準備の前で落ちた。"""
    steps = job["steps"]
    fallen = next((s for s in steps if s["conclusion"] == "failure"), None)
    return not steps or (fallen is not None and fallen["name"] in SETUP_STEPS)


def setup_only(jobs: Sequence[Mapping[str, Any]]) -> bool:
    """落ちたジョブ `jobs` がすべて準備のステップで落ちたか。空なら偽（見分けられない）。"""
    return bool(jobs) and all(_failed_in_setup(j) for j in jobs)


def rerun_setup_failures(hub: GitHub, commit: str, names: Sequence[str]) -> Optional[bool]:
    """コミット `commit` の落ちたチェック `names` がすべて準備のステップで落ちていれば、属する実行の落ちたジョブを流し直して真。
    テストのステップで落ちたジョブがある・GitHub Actions の実行でないチェックがあれば偽。実行がまだ動いていれば、頼まずに None（終わってから頼む）。"""
    failed = [c for c in ci.latest(hub.check_runs(commit)) if c.failed and c.name in names]
    if not setup_only([hub.job(c.job) for c in failed]):
        return False
    suites = {c.suite for c in failed}
    runs = [r for r in github_actions.commit_runs(hub, commit) if r["check_suite_id"] in suites]
    if len(runs) < len(suites):
        return False
    if any(r["status"] != "completed" for r in runs):  # 動いている間は GitHub が流し直しを断る
        return None
    for run in runs:
        github_actions.rerun_failed_jobs(hub, run["id"])
    return True


def read_base_ci(hub: GitHub, branch: str, head: str) -> Optional[dict[str, Any]]:
    """デフォルトブランチ `branch` の先頭 `head` の落ちたチェックを、マージを止めるものと止めないもの（`World.base_ci`）に分ける。落ちていなければ None。"""
    failed = [c for c in ci.latest(hub.check_runs(head)) if c.failed]
    if not failed:
        return None
    required = set(measure_ci.required_contexts(hub.branch_rules(branch)))
    scheduled = {r["check_suite_id"] for r in github_actions.commit_runs(hub, head) if r["event"] == SCHEDULE}
    holding = [c.name for c in failed if c.name in required and c.suite not in scheduled]
    return {"branch": branch, "commit": head, "failed": holding, LOOSE: [c.name for c in failed if c.name not in holding]}


def checks_done(hub: GitHub, commit: str) -> bool:
    """コミット `commit` のチェックがすべて終わったか。"""
    return all(c.state == ci.State.DONE for c in ci.latest(hub.check_runs(commit)))
