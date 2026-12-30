"""担当者のいない Issue のうち、計画が今流せるものを本人に付ける（`ndf supervisor --take-ready`。#7118）。

棚卸しの終わりに行う。人が棚卸しを流すときは Skill `backlog-refinement` の手順が打ち、計画が流すときは棚卸しの子プロセス
（`stocktake_run`）が呼ぶ。付けられなくても棚卸しを止めず、理由を返す。本人を読めない管理先では付けない。
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import result
from ndf.core.issue_body import blocking_start
from ndf.core.sub_repository import is_sub_repository
from ndf.domains.backlog import actions
from ndf.domains.backlog.actions_decide import DECISION_LABEL
from ndf.domains.queue import authors, judge_materials, start_waits
from ndf.domains.queue.scope import is_issue, scope_of
from ndf.domains.release import ndf_settings
from ndf.domains.run.start_conditions import LABEL as WAITING_LABEL
from ndf.domains.run.trackers import Tracker

OPTION = "--take-ready"
NOT_ASSIGNED = "本人を管理先から読めないので、担当者のいない Issue を本人に付けていない"


class Assigned(NamedTuple):
    """本人に付けた Issue の番号と、知らせる文（付けられなかった理由。無ければ None）。"""

    numbers: list[int]
    note: Optional[str] = None


def _startable(row: Mapping[str, Any]) -> bool:
    """開いている Issue の一覧の 1 件が、待つものも子の Issue も無く、今流せるか。流している Issue は `ndf run` が担当者を付けるので除く。"""
    names = {label["name"] for label in row["labels"]}
    waits = names & {WAITING_LABEL, DECISION_LABEL} or blocking_start(row["body"]) or judge_materials.open_blockers(row)
    return not (waits or judge_materials.sub_issues(row)["total"] or start_waits.running_of(row))


def _ready_numbers(tracker: Tracker, main: Path, env: Mapping[str, str], skip: Collection[int]) -> list[int]:
    """担当者のいない Issue のうち、着手の条件が揃い、計画が流してよい範囲（`queue.scope`・`queue.authors`・サブリポジトリの必要な理由）にあるもの。"""
    rows = [r for r in tracker.open_rows() if is_issue(r) and not authors.holders(r) and r["number"] not in skip and _startable(r)]
    inside = authors.read_inside(tracker.trust_source(), lambda: rows, scope_of(str(main), env), ndf_settings.load(main).queue)
    if is_sub_repository(main, env):
        inside = authors.require_reason(inside, rows)
    outside = {n for numbers in inside.outside.values() for n in numbers}
    return sorted(r["number"] for r in rows if r["number"] not in outside)


def take_one(tracker: Tracker, me: int, number: int) -> Optional[bool]:
    """担当者のいない Issue か PR に本人 `me` を付け、付いたかを読んで返す。もう担当者がいれば変えずに None。"""
    if tracker.assignees(number):
        return None
    tracker.assign_me(number)
    return me in [a["id"] for a in tracker.assignees(number)]


def take_ready(
    tracker: Tracker,
    main: Path,
    env: Mapping[str, str],
    skip: Collection[int] = (),
    held: Callable[[Collection[int]], Collection[int]] = lambda _ready: (),
) -> Assigned:
    """担当者のいない、実行できる Issue を本人に付ける。`skip` は、この回の棚卸しが人の判断待ちにした番号。`held` は、付けようとする番号のうち
    付けないもの（確かめ待ちの Issue。#7674）を返す。

    付ける直前に担当者を読み直し、その間にほかの人が付いた Issue は変えない。付いたかは、付けた後に読んで確かめる。"""
    me = tracker.my_id()
    if me is None:
        return Assigned([], NOT_ASSIGNED)
    taken: set[int] = set()

    def take(row: dict[str, Any]) -> Optional[str]:
        got = take_one(tracker, me, row["number"])
        if got is None:
            taken.add(row["number"])
        return "担当者に本人が付かなかった" if got is False else None

    ready = _ready_numbers(tracker, main, env, skip)
    waiting = held(ready)
    done, failed = actions.each_number([{"number": n} for n in ready if n not in waiting], take)
    why = "・".join(f"{tracker.ref(f['number'])}（{f['error']}）" for f in failed)
    return Assigned([n for n in done if n not in taken], f"本人に付けられなかった Issue: {why}" if failed else None)


def take_result(tool: str, tracker: Tracker, main: Path, env: Mapping[str, str], skip: Collection[int]) -> dict[str, Any]:
    """`ndf supervisor --take-ready` の結果 JSON。管理先を読めなければ理由を返して止まる。"""
    try:
        got = take_ready(tracker, main, env, skip)
    except actions.ERRORS as exc:
        return result.stopped(tool, "precondition", f"担当者のいない Issue を読めない: {exc}")
    summary = f"担当者のいない実行できる Issue {len(got.numbers)} 件を本人に付けた" + "".join(f" {tracker.ref(n)}" for n in got.numbers)
    return result.result(tool, result.OK, summary, metrics={"assigned": got.numbers}, warnings=[got.note] if got.note else [])
