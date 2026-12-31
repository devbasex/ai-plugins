"""流してよい範囲のうち、担当者（#7113）と必要な理由（#7104）で決まる分と、範囲の外にある理由の文。

だれが作成した Issue も範囲には入る。本人のほかの人が書いた内容は、計画に入れる前の検証（`admission`。#7597）が、確かめか本人の承認が
済むまで待たせる。作成した人やラベルで範囲を絞る設定は無い（#7752）。

設定 `queue.assignee` が `me` なら、NDF が使っている管理先の利用者（本人）が担当者に含まれる Issue だけを範囲に入れる。対応する PR の
担当者が違っても、いなくても、Issue の担当者だけで決める。本人を読めない管理先では絞らず、そのことを `Inside.unread` で返す。

サブリポジトリ（`core/sub_repository`）では、本文に必要な理由の行（`need_reason`）がある Issue だけを範囲に入れる（#7104）。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.adapters.github import Authored, GitHub
from ndf.domains.queue.scope import ALL, ME, OUTSIDE_WHY, is_issue
from ndf.domains.run import issue_admission, need_reason
from ndf.domains.run.trackers import Tracker, scope_covers

# GitHub Actions の `github.token` で作成した Issue の作成者
ACTIONS_BOT = "github-actions[bot]"
# 開いている Issue が流してよい範囲の外にある理由（計画の `outside_why` のキー）→ 人が読む文（#6134）
NO_ASSIGNEE, OTHER_ASSIGNEE = "no_assignee", "other_assignee"
OTHER_SCOPE, NO_REASON = "scope", "no_reason"
# 計画に入れる前の検証（`admission`。#7597）で待たせている理由
WAITS_CHECK, WAITS_APPROVAL, REJECTED = "waits_check", "waits_approval", "rejected"
WHYS = {
    OTHER_SCOPE: "人が決めた範囲に合わない",
    NO_ASSIGNEE: "担当者がいない",
    OTHER_ASSIGNEE: "ほかの人が担当している",
    NO_REASON: "サブリポジトリで流す必要な理由（要望か、メインの Issue の番号）の行が本文に無い",
    WAITS_CHECK: "本人のほかの人が書いた内容の確かめを待っている",
    WAITS_APPROVAL: issue_admission.WAITS_PERSON,
    REJECTED: "本人が流さないと決めた（却下した）",
}


class Inside(NamedTuple):
    """流してよい範囲の読み取り。`numbers` は範囲の中の開いている Issue、
    `outside` は範囲の外の開いている Issue の番号を、外にある理由（`WHYS` のキー）ごとに分けたもの。範囲も担当者も絞っていなければ一覧を読まず、どちらも空。
    `unread` は、担当者で絞る設定なのに本人を読めず、絞らなかったか。`filtered` は、管理先の対象の抽出条件（`issues.redmine.filter`。#7178）で一覧を絞ったか。"""

    numbers: list[int]
    outside: dict[str, list[int]]
    unread: bool = False
    filtered: bool = False
    needs_reason: bool = False


def outside_texts(entry: Mapping[str, Any], numbers: Iterable[int]) -> dict[int, str]:
    """流してよい範囲の外の Issue `numbers` → 範囲の外にあることと、計画が読んだその理由の文。
    廃止した理由のキー（#7752）は、計画が範囲を読み直すまで残るので、文を付けない（#7816）。"""
    found = entry[OUTSIDE_WHY] if OUTSIDE_WHY in entry else {}  # 前の形の計画の途中の周には項目が無い
    whys = {n: f"（{WHYS[why]}）" for why, outside in found.items() if why in WHYS for n in outside}
    return {n: f"流してよい範囲の外{whys[n] if n in whys else ''}" for n in numbers}


def written_by_trusted(hub: GitHub, row: Mapping[str, Any]) -> bool:
    """REST の Issue を、書き込み権限のある人か、この token の利用者（`ndf supervisor` 自身）が作成したか。"""
    authored = Authored.from_rest(dict(row))
    return hub.trusts(authored) or 0 < authored.author_id == hub.viewer().account_id


def holders(row: Mapping[str, Any]) -> list[int]:
    """Issue の一覧の 1 件の担当者の利用者 ID。いなければ空。"""
    return [a["id"] for a in row["assignees"]]


def is_free(row: Mapping[str, Any], me: Optional[int]) -> bool:
    """Issue か PR に担当者がいないか、本人 `me`（読めなければ None）が担当者に含まれるか。"""
    held = holders(row)
    return not held or me in held


def _assignee_faults(rows: Sequence[Mapping[str, Any]], me: int) -> dict[int, str]:
    """`rows` のうち、利用者 ID `me` が担当者に含まれない Issue → 範囲の外にある理由。"""
    held = {r["number"]: holders(r) for r in rows}
    return {n: OTHER_ASSIGNEE if ids else NO_ASSIGNEE for n, ids in held.items() if me not in ids}


def open_notice(issues: Tracker, rows: Sequence[Mapping[str, Any]], title: str) -> Optional[int]:
    """開いている Issue の一覧 `rows` のうち、題が `title` で、起票の代わりに使える（`Tracker.is_mine`）か GitHub Actions のワークフローが
    作成したものの番号。定期の回の失敗を知らせるワークフローと二重に起票しないため（#6819）。"""
    same = (r for r in rows if is_issue(r) and r["title"] == title)
    return next((r["number"] for r in same if issues.is_mine(r) or r["user"]["login"] == ACTIONS_BOT), None)


def _by_fault(numbers: Iterable[int], faults: Mapping[int, str]) -> dict[str, list[int]]:
    """範囲の外の Issue `numbers` を、外にある理由ごとに分ける。`faults` に無いものは、人が決めた範囲の外である。"""
    outside: dict[str, list[int]] = {}
    for number in sorted(numbers):
        outside.setdefault(faults[number] if number in faults else OTHER_SCOPE, []).append(number)
    return outside


def read_inside(
    open_rows: Callable[[], Sequence[Mapping[str, Any]]],
    scope: Optional[Mapping[str, str]],
    assignee: str = ALL,
    my_id: Callable[[], Optional[int]] = lambda: None,
) -> Inside:
    """開いている Issue の一覧（REST の行の形。`open_rows`）から、人が決めた範囲 `scope` と担当者の両方を満たす、流してよい範囲の中の Issue を選ぶ。
    `assignee` は設定 `queue.assignee` の値、`my_id` は本人の利用者 ID を読む口（管理先の `my_id`）。
    外にある理由は、範囲・担当者の順に最初に当たったものにする。担当者のための数を、担当者を付ければ流れる Issue の数にするため。"""
    me = my_id() if assignee == ME else None
    unread = assignee == ME and me is None
    if scope is None and me is None:
        return Inside([], {}, unread)
    opened = [r for r in open_rows() if is_issue(r)]
    rows = [r for r in opened if scope is None or scope_covers(scope, r)]
    faults = {} if me is None else _assignee_faults(rows, me)
    inside = {r["number"] for r in rows} - set(faults)
    return Inside(sorted(inside), _by_fault({r["number"] for r in opened} - inside, faults), unread)


def require_reason(found: Inside, open_rows: Sequence[Mapping[str, Any]]) -> Inside:
    """サブリポジトリの流してよい範囲: `found`（`read_inside`）の外でない開いている Issue のうち、本文に必要な理由のあるもの（#7104）。
    `open_rows` は開いている Issue の一覧。ほかの理由で外にある Issue の理由は変えない。"""
    left = {n for numbers in found.outside.values() for n in numbers}
    rows = [r for r in open_rows if is_issue(r) and r["number"] not in left]
    lacking = sorted(r["number"] for r in rows if need_reason.reason_of(r["body"]) is None)
    inside = sorted({r["number"] for r in rows} - set(lacking))
    return found._replace(numbers=inside, outside={**found.outside, **({NO_REASON: lacking} if lacking else {})}, needs_reason=True)
