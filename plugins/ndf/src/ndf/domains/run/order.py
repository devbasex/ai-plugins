"""マージの順番: 衝突を何度も解いた PR がマージされるまで、変えたファイルの重なるほかの Issue のマージを待たせる（#5828）。

並行して流すと、変えるファイルの多い PR ほど小さな PR に追い越され続け、衝突の上限で止まる。
衝突を `HOLD_AFTER` 回解いた PR は、記録（`.ndf/run/<番号>.json`）の `hold` に実際に変えたファイル・pid・時刻を書く。
ほかの Issue（別のプロセスの `ndf run` も同じ記録の保存先を読む）はマージの前にこれを読み、変えたファイルが重なれば待つ。
重ならない PR は待たない。待つのは順番を付け直すためだけで、止めない・失敗にしない（上限の時間を過ぎたら知らせて進む）。
押さえた PR どうしは、先に押さえた方を先にマージする。押さえは、その Issue が進行中（`running`）でプロセスが生きているときだけ効く。
"""

from __future__ import annotations

import os
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import psutil

from ndf.adapters.git import Git
from ndf.core.plan.files import read_json
from ndf.domains.run.flow import RUNNING, Job, now

# マージの順番を押さえる、解いた衝突の回数
HOLD_AFTER = 2


def pr_files(job: Job) -> list[str]:
    """作業場所の HEAD がマージ先から変えたファイル。"""
    return Git(Path(job.data["worktree"])).changed_files(f"{job.data['remote']}/{job.data['base']}", "HEAD")


def claim_turn(job: Job, files: Sequence[str]) -> None:
    """マージの順番を押さえる。押さえ直しても始めの時刻は変えない（順番を保つ）。"""
    held = job.data.get("hold")
    since = held["since"] if held else now()
    job.save(hold={"pid": os.getpid(), "files": sorted(files), "since": since})


def drop_turn(job: Job) -> None:
    job.save(hold=None)


def _live_claims(job: Job) -> list[dict[str, Any]]:
    """ほかの Issue の効いている押さえ（`issue` を足す）。"""
    found = []
    for data in filter(None, map(read_json, job.path.parent.glob("*.json"))):
        held = data.get("hold")
        if held and data.get("issue") != job.number and data.get("status") == RUNNING and psutil.pid_exists(held["pid"]):
            found.append({**held, "issue": data["issue"]})
    return found


def ahead(job: Job, files: Sequence[str]) -> list[int]:
    """先にマージさせる Issue の番号。変えたファイルが重なる押さえ。自分も押さえていれば、先に押さえたものだけ。"""
    mine, touched = job.data.get("hold"), set(files)
    rows = [h for h in _live_claims(job) if touched & set(h["files"])]
    if mine:
        rows = [h for h in rows if (h["since"], h["issue"]) < (mine["since"], job.number)]
    return sorted(h["issue"] for h in rows)


def wait_turn(job: Job, files: Sequence[str], seconds: float, interval: float) -> None:
    """先にマージさせる Issue が無くなるまで待つ。`seconds` を過ぎたら知らせて進む（止めない）。"""
    deadline, told = time.monotonic() + seconds, None
    while True:
        first = ahead(job, files)
        if not first:
            return
        if time.monotonic() >= deadline:
            job.say(f"{seconds:g} 秒待っても {_issue_list(first)} がマージされない → 待たずに進む")
            return
        if first != told:
            job.say(f"変えたファイルが重なり、衝突を何度も解いた {_issue_list(first)} を先にマージさせる → 待つ")
            told = first
        time.sleep(interval)


def _issue_list(numbers: Sequence[int]) -> str:
    return "・".join(f"#{n}" for n in numbers)
