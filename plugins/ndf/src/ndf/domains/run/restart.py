"""`ndf run <番号> --restart`: 止まった実行の作業場所・ブランチ・開いた PR を片付け、記録を新しく始めて最初の工程から流す（#6481）。

工程の途中の作業場所・ブランチ・PR が壊れたとき（AI が誤った方向に進んだ・衝突の解き方を誤った など）に使う。
動いている実行（別のプロセスが進めている。`advance` が断る）と、PR がマージ済みの実行と、即時修正の PR の記録には断り、理由を止まりで返す。
止めるのは `--stop` が持つ。片付けたもの（作業場所・ブランチ・閉じた PR）は結果の items の `restarted` に並べ、Issue の `## 進行` に 1 行残す。
記録は使用量だけを引き継いで始めからに戻す（`flow.reset_record`）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ndf.core import issue_body
from ndf.domains.run import flow, quickfix, steps
from ndf.domains.run.claims import call_or_say


def refused_reason(job: flow.Job) -> Optional[str]:
    """最初からやり直さない理由。やり直せれば None。PR がマージ済みかを読めなければ、読めないことを理由に断る。

    動いている実行は、呼び手（`advance.run_all`）がここより前に断る。"""
    data = job.data
    if quickfix.is_fix(data):
        return "即時修正の PR の記録は最初からやり直さない。`--to-issue` で Issue へ切り替えて流す"
    pr = data.get("pr")
    if pr is None:
        return None
    merged = call_or_say(job, f"PR #{pr} がマージ済みかを読めない", lambda: job.outside.pull_merged(pr))
    if merged is None:
        return f"PR #{pr} がマージ済みかを読めないので最初からやり直さない"
    return f"PR #{pr} がマージ済みなので最初からやり直さない。続きは新しい Issue にする" if merged else None


def start_over(job: flow.Job) -> dict[str, Any]:
    """開いた PR を閉じ、作業場所とブランチ（手元とリモート）を消し、記録を始めからに戻して残す。片付けたものを返し、Issue の `## 進行` に 1 行書く。"""
    data = job.data
    cleared: dict[str, Any] = {"worktree": None, "branch": None, "closed_pr": None}
    pr = data.get("pr")
    if pr is not None and job.outside.pull_open(pr):
        job.outside.close_pull(pr)
        cleared["closed_pr"] = pr
    if data.get("worktree"):
        cleared["worktree"] = data["worktree"] if Path(data["worktree"]).exists() else None
        cleared["branch"] = data["branch"]
        steps.clean_up(job)
    for _ in range(2):  # 落ちたままの前の回があれば、1 回目の保存はその回を前の記録で終えるだけなので、もう一度戻す
        flow.reset_record(job)
        flow.keep(job)
        if "step" not in job.data:
            break
    job.restarted = cleared
    line = issue_body.progress_line(issue_body.RESTARTED, f"{_cleared_text(cleared)}（{flow.now()}）")
    call_or_say(job, "`## 進行` に書けない", lambda: job.outside.add_progress(job.number, line))
    job.say(f"最初の工程からやり直す（{_cleared_text(cleared)}）")
    return cleared


def _cleared_text(cleared: dict[str, Any]) -> str:
    """片付けたものの 1 行の文。"""
    parts = [
        *([f"作業場所 {cleared['worktree']} を消した"] if cleared["worktree"] else []),
        *([f"ブランチ {cleared['branch']} を消した"] if cleared["branch"] else []),
        *([f"PR #{cleared['closed_pr']} を閉じた"] if cleared["closed_pr"] is not None else []),
    ]
    return "・".join(parts) or "片付けるものは無かった"
