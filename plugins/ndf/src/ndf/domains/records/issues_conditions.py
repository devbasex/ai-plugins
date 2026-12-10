"""片付けの行の候補の条件を GitHub で（管理先が Redmine なら Issue の開閉はチケットで）確かめる（#5300 の決定 5「実行条件」「消す行と、消す直前の確かめ」）。

退避の前と、完全な削除の前の両方が同じ条件を使う。条件は行の候補の条件の名前から引く。`closed_with_destination` は Issue が
閉じていることと中身を移した先が今もあること、`destination_only` は中身を移した先が今もあることだけである。照会は一覧に保存した
リポジトリごとに 1 回で、作業場所を読まない（worktree が消えていても確かめられる）。

管理先が Redmine のリポジトリでは、Issue の番号はチケット番号なので、開閉を GitHub の Issue でなくチケットから読む（`states_of`。#5418）。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.github import GitHub, GitHubError
from ndf.core import issue_docs, tracker
from ndf.domains import tickets
from ndf.domains.records import issues_ask, issues_decide
from ndf.domains.tickets import read as tickets_read

# 条件が崩れたときの理由と、一時的に確かめられないときの理由
ISSUE_OPEN, DESTINATION_CHANGED, UNREADABLE = "issue_open", "destination_changed", "unreadable"

# 番号ごとの開閉をチケットから読む関数
StatesFn = Callable[[Iterable[int]], tickets_read.ClosedStates]


@dataclass(frozen=True)
class Target:
    """条件を確かめる 1 行。`repo` は一覧に保存した `<所有者>/<リポジトリ>`、`row` は一覧の行。"""

    key: Hashable
    repo: str
    row: issues_ask.ListRow


@dataclass(frozen=True)
class Verdict:
    """確かめ直しの結果（`ok`・`broken`・`unknown`）と、`ok` でない理由の符号。`detail` は、チケットを読めなかった理由と直し方の文。"""

    result: str
    reason: str | None = None
    detail: Optional[str] = None


def states_of(main: Path) -> Optional[StatesFn]:
    """メインディレクトリ `main` の管理先が Redmine なら、チケットの開閉を読む関数。ほかは None（GitHub の Issue を読む）。

    設定が誤っていれば、すべての番号を読めなかったことにする関数を返す（文書を消す側へ進めない）。"""
    if tracker.kind_of(main) != tracker.REDMINE:
        return None

    def read(numbers: Iterable[int]) -> tickets_read.ClosedStates:
        wanted = frozenset(numbers)
        if not wanted:
            return tickets_read.ClosedStates({}, wanted, None)
        try:
            return tickets_read.closed_states(tickets.context_of(main), wanted)
        except tracker.ConfigError as exc:
            return tickets_read.ClosedStates({}, wanted, str(exc))

    return read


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


def _read(hub: Callable[[str], GitHub], repo: str, targets: Sequence[Target], issues: bool) -> tuple[dict[str, Any], set[str]]:
    """1 つのリポジトリの行の条件を 1 回の照会で読み、値と読めなかった名前を返す。`issues` が偽なら Issue の開閉を照会に入れない。"""
    selections: dict[str, str] = {}
    for t in targets:
        for n in _issue_numbers(t.row) if issues else ():
            selections[f"i:{n}"] = issue_selection(n)
        selections[_destination_name(t.row)] = issues_ask.row_selection(t.row, repo)
    # 照会の名前は、アダプターがエイリアスへ置き換える
    try:
        got, unread = hub(repo).aliased_partial(selections)
    except GitHubError:
        return {}, set(selections)
    return got, {name for u in unread for name in u.names}


def _closed_issues(targets: Sequence[Target], got: Mapping[str, Any], unread: set[str]) -> tickets_read.ClosedStates:
    """GitHub の照会の値から、番号ごとの開閉と読めなかった番号を作る。"""
    numbers = {n for t in targets for n in _issue_numbers(t.row)}
    states = {n: None if f"i:{n}" in unread else closed_of(got.get(f"i:{n}")) for n in numbers}
    closed = {n: s for n, s in states.items() if s is not None}
    return tickets_read.ClosedStates(closed, frozenset(numbers - closed.keys()), None)


def _verdict(target: Target, opened: tickets_read.ClosedStates, got: Mapping[str, Any], unread: set[str]) -> Verdict:
    """崩れたと確かめた条件が 1 つでもあれば `broken`、そうでなく読めない値があれば `unknown`。"""
    states = [opened.closed[n] if n in opened.closed else None for n in _issue_numbers(target.row)]
    if False in states:
        return Verdict(issues_decide.CHECK_BROKEN, ISSUE_OPEN)
    name = _destination_name(target.row)
    if name not in unread and not issues_ask.row_kept(got.get(name), target.row, target.repo):
        return Verdict(issues_decide.CHECK_BROKEN, DESTINATION_CHANGED)
    if None in states or name in unread:
        return Verdict(issues_decide.CHECK_UNKNOWN, UNREADABLE, opened.reason if None in states else None)
    return Verdict(issues_decide.CHECK_OK)


def check(hub: Callable[[str], GitHub], targets: Sequence[Target], states: Optional[StatesFn] = None) -> dict[Hashable, Verdict]:
    """行ごとの確かめ直しの結果。行が無ければ GitHub を読まない。

    `states`（`states_of`）があれば Issue の開閉をそれで 1 回だけ読み、GitHub へは中身を移した先だけを照会する。"""
    held = None if states is None else states({n for t in targets for n in _issue_numbers(t.row)})
    by_repo: dict[str, list[Target]] = {}
    for t in targets:
        by_repo.setdefault(t.repo.casefold(), []).append(t)
    out: dict[Hashable, Verdict] = {}
    for group in by_repo.values():
        got, unread = _read(hub, group[0].repo, group, held is None)
        opened = held if held is not None else _closed_issues(group, got, unread)
        out.update({t.key: _verdict(t, opened, got, unread) for t in group})
    return out
