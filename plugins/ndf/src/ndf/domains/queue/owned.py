"""計画が受け持つ Issue と、ほかの計画が受け持つ Issue を、サイクルごとに見分ける（#7877）。

ほかの計画が受け持つ Issue は計画の `owned_elsewhere` に置き、着手・続き・質問・人の作業から外す。ほかが実行中の Issue（`locked`）とは分ける。
`locked` は同じファイルを変える Issue を待たせる判定にも使うので、混ぜると、承認を待つだけの Issue が別の Issue の着手まで止めるためである。

サイクルの始めに、次の順で行う。

1. 受け持ち・計画の生存・ロックを 1 回で読み、止まっていた間に期限を過ぎた自分の受け持ちを書き直す（`OwnerOps.owners`）
2. ほかの計画が受け持つ Issue を計画の項目から外す（`leave_others`）。まだ回答の無い質問は取り下げ、届いた回答は Issue に写す
3. 自分のロックを延ばす（`own_locks`）
4. 計画が動いていることを知らせ、理由なく進まない Issue の時計を進め、閉じた Issue の受け持ちを消す（`OwnerOps.tend_owners`）

読めなければ `owners_unread` を立て、その周は新しく始めず、質問も出さない。
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from typing import Any, Protocol

from ndf.core import issue_body
from ndf.domains.ask import files
from ndf.domains.queue import decisions, earlier_asks, holds, pairs, verifications
from ndf.domains.queue.owner_world import Shared
from ndf.domains.queue.referee import WORKTREE_KIND
from ndf.domains.queue.shape import (
    AGAIN,
    ANSWERS,
    APPROVALS,
    CONTINUES,
    CUT,
    ESCALATED,
    LOST_RUNS,
    OWNED,
    OWNERS_UNREAD,
    PATROL,
    TAKEABLE,
    UNAPPROVED,
    UNBLOCK,
    VERIFYING,
    WAITS,
    drop_numbers,
    drop_row,
    drop_rows,
    escalated_rows,
    handed_issues,
    issue_name,
    owned_issues,
    person_held,
    repeated_issues,
    unapproved_issues,
    verify_issues,
    verifying_issues,
    waiting_checks,
    waiting_issues,
)
from ndf.domains.run import owners

Keeping = Callable[[str], AbstractContextManager[None]]


class Outside(Protocol):
    """受け持ちを読み書きする外の口（`OwnerOps`）と、届いた回答を Issue に写す口。"""

    def owners(self, main: str) -> Shared: ...

    def tend_owners(self, main: str, idle: Collection[int], running: Collection[int]) -> None: ...

    def take_owner(self, main: str, number: int) -> bool: ...

    def note_progress(self, main: str, number: int, line: str) -> None: ...


# --- 計画の項目 ----------------------------------------------------------------------------


def observe_owned(world: Outside, main: str, entry: dict[str, Any], keeping: Keeping) -> None:
    """受け持ちを読んで計画へ写し、ほかの計画が受け持つ Issue を計画の項目から外す。`keeping` は、1 件の失敗を理由と一緒に出して続けるもの。"""
    entry[OWNERS_UNREAD] = True
    with keeping("どの計画が受け持つかを読めないので、新しく始めず、質問も出さない"):
        found = world.owners(main)
        entry[OWNERS_UNREAD] = False
        _put_owned(entry, found)
        leave_others(world, main, entry, keeping)


def _put_owned(entry: dict[str, Any], found: Shared) -> None:
    """ほかの計画が受け持つ Issue の行を置き換える。受け持ちが終わったか引き継げるようになった Issue のうち、キューから外していたものは先頭へ戻す。"""
    before = {row["issue"]: row for row in entry[OWNED]} if OWNED in entry else {}  # 前の形の計画の途中の周には項目が無い
    entry[OWNED] = [
        {"issue": n, "machine": machine, "queued": n in before and before[n]["queued"]} for n, machine in sorted(found.elsewhere.items())
    ]
    entry[TAKEABLE] = sorted(found.takeable)
    back = [n for n, row in before.items() if row["queued"] and n not in found.elsewhere and n not in entry["queue"]]
    entry["queue"] = [*back, *entry["queue"]]


def park_owned(entry: dict[str, Any], stopped: Collection[int] = ()) -> None:
    """ほかの計画が受け持つ Issue をキューから外す。外したものと `stopped`（この計画が流していた分）は `queued` に残し、受け持ちが終わったらキューへ戻す。"""
    others = owned_issues(entry)
    if not others:
        return
    moving = {*entry["queue"], *stopped}
    for row in entry[OWNED]:
        row["queued"] = row["queued"] or row["issue"] in moving
    entry["queue"] = [n for n in entry["queue"] if n not in others]


def leave_others(world: Outside, main: str, entry: dict[str, Any], keeping: Keeping) -> None:
    """ほかの計画が受け持つ Issue の続き・質問・人の作業を、計画の項目から外す。動いている `ndf run` は、ロックを延ばせずに自分で止まるので残す。"""
    others = owned_issues(entry)
    if not others:
        return
    waited = {*entry[AGAIN], *(row["issue"] for key in (APPROVALS, ANSWERS) for row in entry[key])}
    entry["running"] = [n for n in entry["running"] if n not in others or n not in entry[AGAIN]]
    park_owned(entry, waited)
    _hand_answers(world, main, entry, others, keeping)
    for key in (AGAIN, PATROL, CUT, UNBLOCK):
        drop_numbers(entry, key, others)
    for key in ("stuck", APPROVALS, CONTINUES, VERIFYING, WAITS, UNAPPROVED, LOST_RUNS):
        drop_rows(entry, key, others)
    entry["asks"] = [a for a in entry["asks"] if a["issue"] not in others or earlier_asks.is_answered(a)]
    entry[ESCALATED] = [e for e in escalated_rows(entry) if e["issue"] not in others or e["kind"] == WORKTREE_KIND]
    with keeping("ほかの計画が受け持つ Issue の質問を取り下げられない"):
        _retract_questions(main, entry, others)


def _hand_answers(world: Outside, main: str, entry: dict[str, Any], others: Collection[int], keeping: Keeping) -> None:
    """ほかの計画が受け持つ Issue に届いた承認の回答を Issue に写す。写せるまで計画に残す。"""
    for row in [a for a in entry[ANSWERS] if a["issue"] in others]:
        with keeping(f"{issue_name(entry, row['issue'])} に届いた承認の回答を Issue に写せない"):
            world.note_progress(main, row["issue"], _answer_line(row))
            drop_row(entry, ANSWERS, row["issue"])


def _answer_line(row: Mapping[str, Any]) -> str:
    said = "承認した" if row["approved"] else f"却下した: {row['reason']}"
    return issue_body.progress_line(issue_body.ORGANIZER_ANSWERED, f"マージの前の承認（前に受け持っていた計画に届いた回答）→ {said}")


def _retract_questions(main: str, entry: Mapping[str, Any], others: Collection[int]) -> None:
    """回答の無い質問と検証リクエストを取り下げる。回答の届いたものは残し、続く反映が Issue に写す。"""
    machines = {row["issue"]: row["machine"] for row in entry[OWNED]}
    for question in decisions.asked(main).values():
        number = decisions.row_of(question)[0]
        if number in others and question["state"] == files.WAITING:
            decisions.drop_decision(main, question["id"], owners.held_text(machines[number]))
    for number in set(verifications.waiting_requests(main)) & set(others):
        verifications.retract_requests(main, number, owners.held_text(machines[number]))


def askable(world: Outside, main: str, entry: dict[str, Any], keys: Sequence[decisions.Key]) -> list[decisions.Key]:
    """決めることの行 `keys` のうち、この計画が人へ聞いてよいもの。前の計画が止まった Issue は、聞く前に引き継ぐ。受け持ちを読めない周は聞かない。"""
    if entry.get(OWNERS_UNREAD):
        return []
    waiting = {key[0] for key in keys} & set(entry[TAKEABLE]) if TAKEABLE in entry else set()
    taken = {number for number in sorted(waiting) if world.take_owner(main, number)}
    if waiting:
        entry[TAKEABLE] = [n for n in entry[TAKEABLE] if n not in taken]
    return [key for key in keys if key[0] not in waiting - taken]


def running_now(entry: Mapping[str, Any]) -> set[int]:
    """`ndf run` が動いている Issue（続きの起動を待つものを除く）。"""
    return set(entry["running"]) - set(entry[AGAIN])


def idle_issues(entry: Mapping[str, Any], asked: Collection[int] = ()) -> set[int]:
    """理由なく進まない Issue: ほかの計画が受け持てば進められるもの。失敗で止まった・始めた後にキューへ戻った・この計画だけの中断や利用上限で
    続きを起動できない・続きの判断を待つもののうち、待つ理由（承認・回答・条件・保留など）の無いもの。`asked` は人への質問が出ている Issue。

    どれにも当たらない状態は、待つ理由があるとみなす（待つ Issue を渡してしまわない）。"""
    halted = {*entry["queue"], *entry[AGAIN], *(row["issue"] for key in ("stuck", CONTINUES) for row in entry[key])} | repeated_issues(
        entry
    )
    reasoned = {row["issue"] for key in (APPROVALS, ANSWERS, "asks") for row in entry[key]} | {*entry["blocked"], *entry[CUT], *asked}
    reasoned |= running_now(entry) | waiting_issues(entry) | verifying_issues(entry) | holds.holding(entry) | person_held(entry)
    reasoned |= set(handed_issues(entry)) | unapproved_issues(entry) | waiting_checks(entry) | verify_issues(entry)
    return halted - reasoned - pairs.held_consumers(entry)


def questioned(main: str, entry: Mapping[str, Any]) -> set[int]:
    """人への質問か検証リクエストが、回答か反映を待っている Issue。止まった Issue が無ければ読まない。"""
    return {*decisions.unsettled_issues(main), *verifications.waiting_requests(main)} if entry["stuck"] else set()
