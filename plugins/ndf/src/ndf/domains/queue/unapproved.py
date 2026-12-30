"""Issue の承認が無いために止まった `ndf run`（止まりの記録の種類 `issue_approval`。#7680）を、計画が待たせて、承認の後に続きを起動する。

実装の失敗ではないので、止まり（`stuck`）と別の項目 `UNAPPROVED` に置き、失敗の回数にも、判断の AI の材料にも入れない。
続けるのは、このマシンの質問に回答が届いたときと、題と本文のために止まったものが、流してよい内容に戻ったか別の内容に変わったとき（#7597）。
別の内容は、続きを起動した `ndf run` が、止まった工程の前で確かめ直す。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Optional

from ndf.domains.queue import holds
from ndf.domains.queue.failures import drop_repeated
from ndf.domains.queue.shape import (
    AGAIN,
    UNAPPROVED,
    drop_row,
    issue_name,
    locked_issues,
    person_held,
    replace_row,
    unapproved_issues,
    waiting_issues,
)

# 承認待ちの行の、止まった後に始めて見た題と本文の識別値の項目
SEEN = "seen_content"

if TYPE_CHECKING:
    from ndf.domains.queue.world import World


def put_unapproved(entry: dict[str, Any], number: int, step: Optional[str], reason: Optional[str]) -> None:
    """Issue `number` を承認待ちに置く。計画が前の理由で持っていた止まりと、流すのをやめた種類からは外す。"""
    entry.setdefault(UNAPPROVED, [])  # 前の形の計画の途中の周には項目が無い
    drop_row(entry, "stuck", number)
    drop_repeated(entry, {number})
    replace_row(entry, UNAPPROVED, {"issue": number, "step": step, "reason": reason})


def resume_approved(world: World, main: str, entry: dict[str, Any]) -> None:
    """承認が済んだ Issue を、止まった工程の続きを起動するものへ移す。ほかの理由で待たせている間は移さない。"""
    held = person_held(entry) | holds.holding(entry) | waiting_issues(entry) | set(locked_issues(entry))
    for number in sorted(unapproved_issues(entry) - held):
        try:
            approved = world.issue_approved(main, number) or _is_changed_back(world, main, entry, number)
        except Exception as exc:  # noqa: BLE001 ファイル: 質問の記録が読めなくても計画は止めず、次の周で読み直す
            print(f"{issue_name(entry, number)} の承認の回答を読めない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            continue
        if approved:
            drop_row(entry, UNAPPROVED, number)
            entry["running"].append(number)
            entry[AGAIN].append(number)


def _is_changed_back(world: World, main: str, entry: Mapping[str, Any], number: int) -> bool:
    """題と本文のために止まった Issue が、流してよい内容に戻ったか、止まった後に別の内容へ変わったか。始めに見た内容を行に残して比べる。"""
    seen = world.stopped_content(main, number)
    if seen is None:
        return False
    is_settled, content = seen
    row = next(r for r in entry[UNAPPROVED] if r["issue"] == number)
    return is_settled or str(row.setdefault(SEEN, content)) != content
