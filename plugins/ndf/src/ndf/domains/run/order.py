"""マージの順番: 衝突を何度も解いた PR がマージされるまで、変えたファイルの重なるほかの Issue のマージを待たせる（#5828）。

並行して流すと、変えるファイルの多い PR ほど小さな PR に追い越され続け、衝突の上限で止まる。
衝突を `HOLD_AFTER` 回解いた PR は、記録（`record`）の `hold` に実際に変えたファイル・pid・時刻を書く。
ほかの Issue（別のプロセスの `ndf run` も同じ記録の保存先を読む）はマージの前にこれを読み、変えたファイルが重なれば待つ。
重ならない PR は待たない。待つのは順番を付け直すためだけで、止めない・失敗にしない（上限の時間を過ぎたら知らせて進む）。
押さえた PR どうしは、先に押さえた方を先にマージする。押さえは、その Issue が進行中（`running`）でプロセスが生きているときだけ効く。

デフォルトブランチの CI が落ちている間は、`ndf queue` が記録の保存先の `merge-hold.json` に止める求め（pid・直す Issue・理由）を書く（#5894）。
直す Issue のほかの `ndf run` は、マージの前にこれを読み、求めが消えるまで待つ（上限で進まない）。求めは書いたプロセスが生きているときだけ効く。
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

import psutil

from ndf.adapters.git import Git
from ndf.core.plan.files import write_json
from ndf.domains.run import halt, record
from ndf.domains.run.flow import RUNNING, Halted, Job, now

# マージの順番を押さえる、解いた衝突の回数
HOLD_AFTER = 2
# デフォルトブランチの CI が落ちている間の、マージを止める求め（記録の保存先の中）
BASE_HOLD = "merge-hold.json"


def pr_files(job: Job) -> list[str]:
    """作業場所の HEAD がマージ先から変えたファイル。"""
    return Git(job.tree).changed_files(f"{job.data['remote']}/{job.data['base']}", "HEAD")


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
    for data in record.read_all(job.folder).values():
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


# --- デフォルトブランチの CI が落ちている間のマージの止め（#5894） ------------------------------


def hold_merges(folder: Path, fix: Optional[int], reason: str) -> None:
    """直す Issue `fix` のほかのマージを止める求めを書く（書いたこのプロセスが生きている間だけ効く）。"""
    write_json(folder / BASE_HOLD, {"pid": os.getpid(), "fix": fix, "reason": reason})


def lift_merges(folder: Path) -> None:
    (folder / BASE_HOLD).unlink(missing_ok=True)


def merges_held(folder: Path, number: int) -> Optional[str]:
    """Issue `number` のマージを止める理由。止めなければ None（求めは置き換えで書くので、書きかけを読まない）。"""
    path = folder / BASE_HOLD
    if not path.is_file():
        return None
    held = json.loads(path.read_text(encoding="utf-8"))
    if not psutil.pid_exists(int(held["pid"])) or held["fix"] == number:
        return None
    return str(held["reason"])


def wait_base(job: Job, interval: float) -> None:
    """マージを止める求めが消えるまで待つ。上限で進まない。待つ間も `ndf run --stop` の求めで止まる。"""
    told = None
    while (reason := merges_held(job.folder, job.number)) is not None:
        if halt.requested(job.folder, job.number):
            raise Halted()
        if reason != told:
            job.say(f"{reason} → マージを止めて待つ")
            told = reason
        time.sleep(interval)
