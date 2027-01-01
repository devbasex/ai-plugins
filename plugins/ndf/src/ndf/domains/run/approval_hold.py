"""この PR の中身から決まる、マージの前の承認の理由（#7958）。

差分が設定の承認の要る所（`approval.required_paths`）に触れるか、作った AI が残した `decide:` の行がマージの前の判断を求めていれば、
承認を版上げの PR で取る設定でも、承認があるまでマージしない。版上げの承認は、特定のファイルの変更を人が見る承認の代わりにならないためである。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import Git
from ndf.core import approval_route
from ndf.domains.release.record_decide import glob_matches
from ndf.domains.run import approval_text, destination, start_conditions
from ndf.domains.run.flow import Job


class Hold(NamedTuple):
    """承認が要る理由の文（当たったファイルか `decide:` の行を含む）と、停止理由の道筋。

    `of_pull` は、理由がこの PR の中身にあるか。偽なら、人が Issue に付けた指定だけで待つ。"""

    source: str
    route: Mapping[str, Any]
    of_pull: bool = True


def needs_decision(row: str) -> bool:
    """残りの行 `row` が、マージの前の判断を求める `decide:` の行か。設計の承認は、マージした PR の設計を後で承認するので当てない。"""
    found = start_conditions.condition_of(f"- {' '.join(row.split())}")
    decides = found is not None and found["kind"] == start_conditions.DECIDE and "design" not in found
    return decides and approval_text.asks_before_merge(row)


def _touched(job: Job, head: str) -> list[str]:
    """マージ先から `head` までに変えたファイルのうち、承認の要る所に当たるもの。改名は、元のパスも変えたと数える。"""
    patterns = destination.approval_paths(job)
    if not patterns:
        return []
    changed = Git(job.tree).changed_files(f"{job.data['remote']}/{job.data['base']}", head, "--no-renames")
    return [path for path in changed if any(glob_matches(p, path) for p in patterns)]


def hold_of(job: Job) -> Optional[Hold]:
    """この PR の中身から決まる、マージの前に承認が要る理由。無ければ None。"""
    unmet = job.data.get("unmet")
    rows = [" ".join(row.split()) for row in unmet if needs_decision(row)] if unmet else []
    files = _touched(job, "HEAD")
    said = [f"マージの前の判断を求める残りの行「{row}」" for row in rows]
    if not files:
        return Hold("。".join(said), approval_route.asked_route("。".join(said))) if said else None
    source = "。".join([f"差分が承認の要る所（{approval_route.REQUIRED_PATHS}）に触れている: {'、'.join(files)}", *said])
    text = f"差分が承認の要る所のファイル {len(files)} 件に触れているので、どの phase と approval.target でも承認を待つ"
    return Hold(source, approval_route.always_route(approval_route.REQUIRED_PATHS, list(destination.approval_paths(job)), text))


def guarded_files(job: Job, *commits: str) -> list[str]:
    """`commits` のどれかがマージ先から変えた、承認の要る所のファイル。"""
    return sorted({path for commit in commits for path in _touched(job, commit)})
