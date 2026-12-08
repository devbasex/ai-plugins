"""片付けの行の候補の条件を GitHub で確かめる（#5300 の決定 5「実行条件」「消す行と、消す直前の確かめ」）。

退避の前と、完全な削除の前の両方が同じ条件を使う。条件は行の候補の条件の名前から引く。`closed_with_destination` は Issue が
閉じていることと中身を移した先が今もあること、`destination_only` は中身を移した先が今もあることだけである。照会は一覧に保存した
リポジトリごとに 1 回で、作業場所を読まない（worktree が消えていても確かめられる）。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ndf.adapters.github import GitHub, GitHubError
from ndf.core import issue_docs
from ndf.domains.records import issues_ask, issues_decide

# 条件が崩れたときの理由と、一時的に確かめられないときの理由
ISSUE_OPEN, DESTINATION_CHANGED, UNREADABLE = "issue_open", "destination_changed", "unreadable"


@dataclass(frozen=True)
class Target:
    """条件を確かめる 1 行。`repo` は一覧に保存した `<所有者>/<リポジトリ>`、`row` は一覧の行。"""

    key: Hashable
    repo: str
    row: issues_ask.ListRow


@dataclass(frozen=True)
class Verdict:
    """確かめ直しの結果（`ok`・`broken`・`unknown`）と、`ok` でない理由。"""

    result: str
    reason: str | None = None


def issue_selection(number: int) -> str:
    return f"issue(number: {number}) {{ state }}"


def closed_of(node: Any) -> bool | None:
    """`issue_selection` の値が閉じた Issue か。状態を読めなければ None。"""
    if not isinstance(node, dict) or not isinstance(node.get("state"), str):
        return None
    return node["state"].upper() == "CLOSED"


def _issue_numbers(row: issues_ask.ListRow) -> list[int]:
    """開閉を確かめる Issue の番号（候補の条件が開閉を見ない行は空）。"""
    if row.condition != issues_decide.CLOSED_WITH_DESTINATION:
        return []
    return sorted(issue_docs.holding_numbers(row.path))


def _destination_name(row: issues_ask.ListRow) -> str:
    return "d:" + json.dumps([row.destination, row.destination_version], sort_keys=True)


def _read(hub: Callable[[str], GitHub], repo: str, targets: Sequence[Target]) -> tuple[dict[str, Any], set[str]]:
    """1 つのリポジトリの行の条件を 1 回の照会で読み、値と読めなかった名前を返す。"""
    selections: dict[str, str] = {}
    for t in targets:
        for n in _issue_numbers(t.row):
            selections[f"i:{n}"] = issue_selection(n)
        selections[_destination_name(t.row)] = issues_ask.row_selection(t.row, repo)
    # 照会の名前は、アダプターがエイリアスへ置き換える
    try:
        got, unread = hub(repo).aliased_partial(selections)
    except GitHubError:
        return {}, set(selections)
    return got, {name for u in unread for name in u.names}


def _verdict(target: Target, got: Mapping[str, Any], unread: set[str]) -> Verdict:
    """崩れたと確かめた条件が 1 つでもあれば `broken`、そうでなく読めない値があれば `unknown`。"""
    states = [None if f"i:{n}" in unread else closed_of(got.get(f"i:{n}")) for n in _issue_numbers(target.row)]
    if False in states:
        return Verdict(issues_decide.CHECK_BROKEN, ISSUE_OPEN)
    name = _destination_name(target.row)
    if name not in unread and not issues_ask.row_kept(got.get(name), target.row, target.repo):
        return Verdict(issues_decide.CHECK_BROKEN, DESTINATION_CHANGED)
    if None in states or name in unread:
        return Verdict(issues_decide.CHECK_UNKNOWN, UNREADABLE)
    return Verdict(issues_decide.CHECK_OK)


def check(hub: Callable[[str], GitHub], targets: Sequence[Target]) -> dict[Hashable, Verdict]:
    """行ごとの確かめ直しの結果。行が無ければ GitHub を読まない。"""
    by_repo: dict[str, list[Target]] = {}
    for t in targets:
        by_repo.setdefault(t.repo.casefold(), []).append(t)
    out: dict[Hashable, Verdict] = {}
    for group in by_repo.values():
        got, unread = _read(hub, group[0].repo, group)
        out.update({t.key: _verdict(t, got, unread) for t in group})
    return out
