"""流してよい範囲のうち、Issue の作成者（#6000）と担当者（#7113）で決まる分。

公開リポジトリではだれでも Issue を作成できるので、設定 `queue.authors` が既定（`auto`）なら、書き込み権限のある人が作成した Issue だけを
範囲に入れる。ほかの人の Issue は、オーナーグループのメンバー（組織の owner。組織の無いリポジトリでは admin）が流してよいラベル
（`queue.go_label`）を付け、その後に本文と題が変わっていなければ入る（#6134）。

- `ndf supervisor` 自身（GitHub の token の利用者。GitHub App でもよい）が作成した Issue は、範囲に入る
- ほかの bot が作成した Issue は、外の人の Issue と同じく、流してよいラベルが無ければ入らない。bot の本文には外の人の文が入りうるため

設定 `queue.assignee` が `me` なら、NDF が使っている管理先の利用者（本人）が担当者に含まれる Issue だけを範囲に入れる。対応する PR の
担当者が違っても、いなくても、Issue の担当者だけで決める。本人を読めない管理先では絞らず、そのことを `Inside.unread` で返す。

サブリポジトリ（`core/sub_repository`）では、本文に必要な理由の行（`need_reason`）がある Issue だけを範囲に入れる（#7104）。
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.adapters import publish
from ndf.adapters.github import Authored, GitHub
from ndf.domains.queue.scope import ALL, ME, OUTSIDE_WHY, is_issue
from ndf.domains.run import issue_admission, need_reason
from ndf.domains.run.trackers import scope_covers

# 設定の `queue.authors` の値（だれが作成した Issue を流してよいか）。AUTO は公開リポジトリなら WRITE、ほかは `scope.ALL`
AUTO, WRITE = "auto", "write"
# GitHub Actions の `github.token` で作成した Issue の作成者
ACTIONS_BOT = "github-actions[bot]"
# 開いている Issue が流してよい範囲の外にある理由（計画の `outside_why` のキー）→ 人が読む文（#6134）
OTHER_SCOPE, NO_LABEL, NOT_OWNER, CHANGED = "scope", "no_label", "not_owner", "changed"
NO_ASSIGNEE, OTHER_ASSIGNEE = "no_assignee", "other_assignee"
NO_REASON = "no_reason"
# 計画に入れる前の検証（`admission`。#7597）で待たせている理由
WAITS_CHECK, WAITS_APPROVAL, REJECTED = "waits_check", "waits_approval", "rejected"
WHYS = {
    OTHER_SCOPE: "人が決めた範囲に合わない",
    NO_LABEL: "流してよいラベルが無い",
    NOT_OWNER: "流してよいラベルを付けた人が、オーナーグループのメンバーと確かめられない",
    CHANGED: "流してよいラベルを付けた後に本文か題が変わった",
    NO_ASSIGNEE: "担当者がいない",
    OTHER_ASSIGNEE: "ほかの人が担当している",
    NO_REASON: "サブリポジトリで流す必要な理由（要望か、メインの Issue の番号）の行が本文に無い",
    WAITS_CHECK: "本人のほかの人が書いた内容の確かめを待っている",
    WAITS_APPROVAL: issue_admission.WAITS_PERSON,
    REJECTED: "本人が流さないと決めた（却下した）",
}
# 流してよいラベルの付いた Issue の、本文を最後に変えた時刻・ラベルを付けた出来事・最後に題を変えた出来事
_LABEL_FIELDS = (
    "edited: lastEditedAt labeled: timelineItems(last: 100, itemTypes: [LABELED_EVENT]) {"
    " nodes { ... on LabeledEvent { at: createdAt label { name } actor { login } } } }"
    " renamed: timelineItems(last: 1, itemTypes: [RENAMED_TITLE_EVENT]) { nodes { ... on RenamedTitleEvent { at: createdAt } } }"
)


class Inside(NamedTuple):
    """流してよい範囲の読み取り。`authors` は効いている値（WRITE か ALL）、`numbers` は範囲の中の開いている Issue、
    `outside` は範囲の外の開いている Issue の番号を、外にある理由（`WHYS` のキー）ごとに分けたもの。範囲も作成者も担当者も絞っていなければ一覧を読まず、どちらも空。
    `unread` は、担当者で絞る設定なのに本人を読めず、絞らなかったか。`filtered` は、管理先の対象の抽出条件（`issues.redmine.filter`。#7178）で一覧を絞ったか。"""

    authors: str
    numbers: list[int]
    outside: dict[str, list[int]]
    unread: bool = False
    filtered: bool = False
    needs_reason: bool = False


def outside_texts(entry: Mapping[str, Any], numbers: Iterable[int]) -> dict[int, str]:
    """流してよい範囲の外の Issue `numbers` → 範囲の外にあることと、計画が読んだその理由の文。"""
    found = entry[OUTSIDE_WHY] if OUTSIDE_WHY in entry else {}  # 前の形の計画の途中の周には項目が無い
    whys = {n: f"（{WHYS[why]}）" for why, outside in found.items() for n in outside}
    return {n: f"流してよい範囲の外{whys[n] if n in whys else ''}" for n in numbers}


def authors_rule(hub: GitHub, limits: Mapping[str, Any]) -> str:
    """設定 `limits`（`.ndf/release.json` の `queue`）とリポジトリの公開範囲から、効いている値。公開範囲を読めなければ公開とみなす。"""
    wanted = str(limits["authors"])
    if wanted != AUTO:
        return wanted
    return WRITE if publish.Publisher(hub, accounts=frozenset()).exposed() else ALL


def written_by_trusted(hub: GitHub, row: Mapping[str, Any]) -> bool:
    """REST の Issue を、書き込み権限のある人か、この token の利用者（`ndf supervisor` 自身）が作成したか。"""
    authored = Authored.from_rest(dict(row))
    return hub.trusts(authored) or 0 < authored.author_id == hub.viewer().account_id


def label_fault(node: Mapping[str, Any], label: str, is_owner: Callable[[str], bool]) -> Optional[str]:
    """`_LABEL_FIELDS` で読んだ Issue の流してよいラベルが効かない理由（`WHYS` のキー）。効くなら None。

    効くのは、最後に `label` を付けたのがオーナーグループのメンバーで、その後に本文も題も変わっていないとき。
    時刻は秒までなので、同じ秒の変更は後とみなす。"""
    marks = [e for e in node["labeled"]["nodes"] if e["label"]["name"] == label] if node else []
    if not marks:
        return NO_LABEL
    if marks[-1]["actor"] is None or not is_owner(marks[-1]["actor"]["login"]):
        return NOT_OWNER
    changed = [e["at"] for e in node["renamed"]["nodes"]] + ([node["edited"]] if node["edited"] else [])
    return None if all(at < marks[-1]["at"] for at in changed) else CHANGED


def _author_faults(hub: GitHub, rows: Sequence[Mapping[str, Any]], label: str) -> dict[int, str]:
    """`rows` のうち、書き込み権限のある人も `ndf supervisor` 自身も作成しておらず（`written_by_trusted`）、流してよいラベル `label` も
    効かない Issue → 範囲の外にある理由。"""
    others = [r for r in rows if not written_by_trusted(hub, r)]
    marked = [r["number"] for r in others if label in [m["name"] for m in r["labels"]]]
    nodes = hub.nodes(marked, "issue", _LABEL_FIELDS) if marked else {}
    is_owner = functools.cache(hub.in_owner_group)
    faults = {r["number"]: label_fault(nodes[r["number"]], label, is_owner) if r["number"] in nodes else NO_LABEL for r in others}
    return {n: why for n, why in faults.items() if why is not None}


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


def effective_rule(hub: Optional[GitHub], limits: Mapping[str, Any]) -> str:
    """効いている値。作成者を確かめる GitHub `hub` が無い管理先（Redmine。#6347）では作成者で絞らない（`ALL`）。"""
    return ALL if hub is None else authors_rule(hub, limits)


def reusable(hub: Optional[GitHub], limits: Mapping[str, Any]) -> Callable[[dict[str, Any]], bool]:
    """同じ題の Issue を起票の代わりに使ってよいか。作成者で絞るリポジトリでは、外の人が作成した Issue を使わない（#6000）。"""
    rule = effective_rule(hub, limits)
    return lambda row: rule != WRITE or (hub is not None and written_by_trusted(hub, row))


def open_notice(hub: Optional[GitHub], limits: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], title: str) -> Optional[int]:
    """開いている Issue の一覧 `rows` のうち、題が `title` で、起票の代わりに使える（`reusable`）か GitHub Actions のワークフローが作成したものの番号。

    定期の回の失敗を知らせるワークフローと二重に起票しないため（#6819）。流してよい範囲（`read_inside`）には、ワークフローの Issue を入れない。"""
    usable = reusable(hub, limits)
    same = (r for r in rows if is_issue(r) and r["title"] == title)
    return next((r["number"] for r in same if usable(dict(r)) or r["user"]["login"] == ACTIONS_BOT), None)


def _outside_faults(hub: Optional[GitHub], rows: Sequence[Mapping[str, Any]], label: str, me: Optional[int]) -> dict[int, str]:
    """人が決めた範囲の Issue `rows` のうち、作成者か担当者で外にあるもの → 理由。両方に当たれば作成者の理由を採る。
    `hub` が None なら作成者を、`me` が None なら担当者を問わない。"""
    by_assignee = {} if me is None else _assignee_faults(rows, me)
    by_author = {} if hub is None else _author_faults(hub, rows, label)
    return {**by_assignee, **by_author}


def _by_fault(numbers: Iterable[int], faults: Mapping[int, str]) -> dict[str, list[int]]:
    """範囲の外の Issue `numbers` を、外にある理由ごとに分ける。`faults` に無いものは、人が決めた範囲の外である。"""
    outside: dict[str, list[int]] = {}
    for number in sorted(numbers):
        outside.setdefault(faults[number] if number in faults else OTHER_SCOPE, []).append(number)
    return outside


def read_inside(
    hub: Optional[GitHub],
    open_rows: Callable[[], Sequence[Mapping[str, Any]]],
    scope: Optional[Mapping[str, str]],
    limits: Mapping[str, Any],
    assignee: str = ALL,
    my_id: Callable[[], Optional[int]] = lambda: None,
) -> Inside:
    """開いている Issue の一覧（REST の行の形。`open_rows`）から、人が決めた範囲 `scope`・作成者・担当者のすべてを満たす、流してよい範囲の中の Issue を選ぶ。
    `hub` は作成者を確かめる GitHub（管理先の `trust_source`）、`assignee` は設定 `queue.assignee` の値、`my_id` は本人の利用者 ID を読む口（管理先の `my_id`）。
    外にある理由は、範囲・作成者・担当者の順に最初に当たったものにする。担当者のための数を、担当者を付ければ流れる Issue の数にするため。"""
    rule = effective_rule(hub, limits)
    me = my_id() if assignee == ME else None
    unread = assignee == ME and me is None
    if scope is None and rule == ALL and me is None:
        return Inside(rule, [], {}, unread)
    opened = [r for r in open_rows() if is_issue(r)]
    rows = [r for r in opened if scope is None or scope_covers(scope, r)]
    faults = _outside_faults(hub if rule == WRITE else None, rows, limits["go_label"], me)
    inside = {r["number"] for r in rows} - set(faults)
    return Inside(rule, sorted(inside), _by_fault({r["number"] for r in opened} - inside, faults), unread)


def require_reason(found: Inside, open_rows: Sequence[Mapping[str, Any]]) -> Inside:
    """サブリポジトリの流してよい範囲: `found`（`read_inside`）の外でない開いている Issue のうち、本文に必要な理由のあるもの（#7104）。
    `open_rows` は開いている Issue の一覧。ほかの理由で外にある Issue の理由は変えない。"""
    left = {n for numbers in found.outside.values() for n in numbers}
    rows = [r for r in open_rows if is_issue(r) and r["number"] not in left]
    lacking = sorted(r["number"] for r in rows if need_reason.reason_of(r["body"]) is None)
    inside = sorted({r["number"] for r in rows} - set(lacking))
    return found._replace(numbers=inside, outside={**found.outside, **({NO_REASON: lacking} if lacking else {})}, needs_reason=True)
