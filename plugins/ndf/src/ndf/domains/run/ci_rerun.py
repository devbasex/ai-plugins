"""直す工程の AI が「CI の再実行で直る失敗」と返したとき、同じ先頭の落ちたジョブだけを再実行して結果を待つ（#6362）。

AI は見分けた理由を返すだけで（回答の `ci_rerun`）、再実行するか・何回までか（上限の設定 `run.ci-rerun`）はここが決める。
再実行の後は、失敗した工程（merge）へ戻って CI を読み直す。まだ落ちていれば、もう一度 AI がその失敗を読む。
再実行した事実と理由は記録の `ci_reruns` に残し、結果の items と PR の本文に載せる。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ndf.adapters import ci, github_actions
from ndf.adapters.git import Git
from ndf.adapters.github import GitHub
from ndf.adapters.secret_lines import redact
from ndf.contracts import limits
from ndf.domains.run import destination, pulse
from ndf.domains.run.flow import RERUN_REASON, Job
from ndf.domains.run.outside import Failed, check_heading
from ndf.testing import means

# 同じ先頭で再実行する回数の上限の、上限の設定の名前
LIMIT = "run.ci-rerun"


def rerun_fallen(job: Job, step: Mapping[str, Any], failure: str, show: Callable[[Job], None]) -> None:
    """記録の `ci_rerun`（AI の見分けた理由）に従って再実行し、終わるまで待つ。`step` は失敗した工程、`failure` は AI が読んだ失敗の記録、
    `show` は記録を PR の本文へ映す処理。

    要求を送った後に一時的な失敗でこの工程をやり直すときは、`ci_rerun` が空なので、二重に送らず待ちから続ける。

    待つ時間の上限は失敗した工程と同じで、再実行の前後の、すべての実行の待ちを合わせて数える。"""
    deadline = time.monotonic() + step["seconds"]
    hub = job.outside.pull_reader()
    if job.data[RERUN_REASON] is not None and not _request(job, hub, step, failure, deadline):
        return
    show(job)
    for run in job.data["ci_reruns"][-1]["runs"]:
        _await_run(hub, run["id"], run["attempt"], step, deadline)


def _rows(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    """記録の再実行した回。まだ再実行していない記録（前のバージョンの記録も）は項目を持たない。"""
    return data["ci_reruns"] if "ci_reruns" in data else []


def _request(job: Job, hub: GitHub, step: Mapping[str, Any], failure: str, deadline: float) -> bool:
    """落ちたジョブの再実行を頼み、記録の `ci_reruns` に残す。AI の読んでいない失敗があれば、頼まずに偽。上限を超えていれば `Failed`。

    先頭に落ちたチェックが無ければ（merge queue の CI だけが落ちた・人が先に再実行した）何も頼まないが、失敗した工程をやり直すので回数には数える。"""
    reason, head, past = job.data[RERUN_REASON], Git(job.tree).rev_parse("HEAD"), _rows(job.data)
    done, most = sum(1 for r in past if r["head"] == head), int(limits.value(LIMIT, "attempts"))
    if done >= most:
        raise Failed(f"同じ先頭 {head[:12]} で CI を {done} 回再実行しても通らない（上限 {most} 回）: {reason}")
    required = means.decide(destination.config_in(job.tree)).required
    runs = _fallen_runs(hub, head, _fallen_required(hub, head, required))
    for run in runs:  # 動いている間は GitHub が再実行を断る
        _await_run(hub, run["id"], run["run_attempt"], step, deadline)
    failed = _fallen_required(hub, head, required)
    unread = [c.name for c in failed if check_heading(c) not in failure]
    if unread:  # 待つ間に落ちたものをまとめて再実行すると、コードの失敗を見えなくする
        job.say(f"AI の読んでいない失敗（{', '.join(unread)}）があるので、再実行せずに CI を読み直す")
        job.save(ci_rerun=None)
        return False
    for run in runs:
        github_actions.rerun_failed_jobs(hub, run["id"])
    sent = [{"id": r["id"], "attempt": r["run_attempt"] + 1, "failed": f"{r['html_url']}/attempts/{r['run_attempt']}"} for r in runs]
    row = {"head": head, "reason": reason, "checks": [c.name for c in failed], "runs": sent}
    job.save(ci_rerun=None, ci_reruns=[*past, row])
    job.say(f"CI の落ちたジョブを再実行する（同じ先頭で {done + 1}/{most} 回目）: {reason}")
    return True


def _fallen_required(hub: GitHub, head: str, required: Sequence[str]) -> list[ci.Check]:
    """コミット `head` の、落ちた必須のチェック（マージの工程が見る失敗と同じ）。"""
    return ci.read(hub.check_runs(head), required, []).failed_other


def _fallen_runs(hub: GitHub, head: str, failed: Sequence[ci.Check]) -> list[dict[str, Any]]:
    """落ちたチェックの属する GitHub Actions の実行。実行に属さないチェック（外部の CI）があれば `Failed`。"""
    suites = {c.suite for c in failed}
    runs = [r for r in github_actions.commit_runs(hub, head) if r["check_suite_id"] in suites] if failed else []
    outside = [c.name for c in failed if c.suite not in {r["check_suite_id"] for r in runs}]
    if outside:
        raise Failed(f"落ちたチェック {', '.join(outside)} は GitHub Actions の実行でないので再実行できない")
    return runs


def _await_run(hub: GitHub, run_id: int, attempt: int, step: Mapping[str, Any], deadline: float) -> None:
    """実行 `run_id` の `attempt` 回目が終わるまで待つ。工程 `step` の締め切り `deadline`（`time.monotonic` の値）までに終わらなければ `Failed`。"""
    while True:
        run = hub.workflow_run(run_id)
        if run["run_attempt"] >= attempt and run["status"] == "completed":
            return
        if time.monotonic() >= deadline:
            raise Failed(f"CI の実行 {run['html_url']} が {step['seconds']:g} 秒のうちに終わらない")
        pulse.seen(("ci-rerun", run_id, run["run_attempt"], run["status"]))
        time.sleep(step["interval"])


def note(data: Mapping[str, Any]) -> str:
    """PR の本文に載せる、CI を再実行した回ごとの落ちたチェック・理由・落ちた回の実行。再実行していなければ空。

    理由は AI の文で秘密を含みうるので、伏せ字の処理（`redact`）を通す。"""
    rows = _rows(data)
    if not rows:
        return ""
    lines = []
    for row in rows:
        where = " ".join(r["failed"] for r in row["runs"])
        names = ", ".join(row["checks"]) or "先頭に落ちたチェックは無い"
        lines.append(f"- {row['head'][:12]}（{names}）{' '.join(redact(line) for line in row['reason'].splitlines())} {where}".rstrip())
    return "\n".join([f"CI の再実行: {len(rows)} 回。一時的な失敗と見分けた理由と、落ちた回の実行:", *lines]) + "\n\n"
