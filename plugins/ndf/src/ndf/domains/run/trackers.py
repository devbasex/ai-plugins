"""Issue の管理先のアダプターを選ぶ所（#6347）。`ndf run` と `ndf supervisor` は、ここで得た `Tracker` の口だけで Issue・チケットを読み書きする。

管理先の判定は `core/tracker.kind_of`（`.ndf/project.json` の `issues.primary`）を、ここで 1 回だけ読む。値ごとのアダプターは `ADAPTERS` の表に
並べ、表に無い値（未設定・`github`）は GitHub Issues にする。ほかの管理先（`markdown` など）は、同じ口のアダプターを 1 つ書いて表へ足す。
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf.adapters import github
from ndf.adapters.redmine import RedmineError
from ndf.core import tracker
from ndf.domains import tickets
from ndf.domains.run.criteria_edits import Edit
from ndf.domains.run.issue_history import Authorship, Comment, Histories
from ndf.domains.run.issues import GitHubIssues, Naming, Ref, Waiter
from ndf.domains.run.issues_redmine import RedmineIssues
from ndf.domains.tickets import ticket_filter

# 管理先の読み書きの失敗（GitHub・Redmine・チケットの設定とコピー・ロック）。管理先によらず、失敗を記録して続ける所が捕まえる
FAILURES = (github.GitHubError, RedmineError, tracker.WriteError, tracker.ConfigError, tracker.CopyUnavailable, OSError)


class Tracker(Protocol):
    """Issue の管理先の口。`GitHubIssues`・`RedmineIssues` が同じ名前で持つ。"""

    closes_on_merge: bool

    @property
    def repo(self) -> str: ...

    def link(self, number: int) -> str: ...

    def ref(self, number: int) -> str: ...

    def referenced(self, shown: str) -> bool: ...

    def issue(self, number: int) -> dict[str, Any]: ...

    def body(self, number: int) -> str: ...

    def authorship(self, number: int, texts: bool) -> Authorship: ...

    def written_comments(self, number: int) -> list[Comment]: ...

    def is_closed(self, number: int) -> bool: ...

    def reopened_since(self, number: int, since: str) -> bool: ...

    def start_settled(self, number: int, body: Optional[str] = None) -> bool: ...

    def is_operation(self, number: int) -> bool: ...

    def approval_required(self, number: int, body: Optional[str] = None) -> Optional[str]: ...

    def closing_numbers(self, body: str) -> list[int]: ...

    def file(
        self, title: str, text: str, after: str, reusable: Callable[[dict[str, Any]], bool] = ..., labels: Sequence[str] = ...
    ) -> str: ...

    def create(self, title: str, text: str, labels: Sequence[str] = ()) -> dict[str, Any]: ...

    def refile(self, number: int, title: str, text: str) -> None: ...

    def comment(self, number: int, text: str) -> None: ...

    def append(self, number: int, section: str) -> None: ...

    def put_in_body(self, number: int, heading: str, section: str) -> None: ...

    def put_steps(self, number: int, section: str) -> None: ...

    def check_criteria(self, number: int, done: Mapping[str, str]) -> None: ...

    def revise_criteria(self, number: int, edits: Sequence[Edit], questions: Sequence[str], material: str = "") -> None: ...

    def close(self, number: int, note: str) -> None: ...

    def close_with_note(self, number: int, note: str) -> None: ...

    def turn_away(self, number: int, note: str) -> None: ...

    def reopen(self, number: int) -> bool: ...

    def wait_on(self, number: int, unmet: Sequence[str]) -> None: ...

    def unlabel_waiting(self, number: int) -> None: ...

    def require_approval(self, number: int) -> None: ...

    def add_criterion(self, number: int, text: str) -> None: ...

    def mark_running(self, number: int, who: str, on: bool) -> None: ...

    def issue_id(self, number: int, repo: Optional[str] = None) -> int: ...

    def add_blocker(self, number: int, blocker_id: int) -> None: ...

    def remove_blocker(self, number: int, blocker_id: int) -> None: ...

    def naming_issues(self, number: int) -> list[Naming]: ...

    def waiters(self, number: int) -> list[Waiter]: ...

    def wait_also(self, waiter: Waiter, numbers: Sequence[int]) -> None: ...

    def share_parent(self, number: int, others: Sequence[int]) -> None: ...

    def open_rows(self) -> list[dict[str, Any]]: ...

    def changed_rows(self, since: str) -> list[dict[str, Any]]: ...

    @property
    def target_filter(self) -> Optional[ticket_filter.TicketFilter]: ...

    def left_target(self, numbers: Collection[int], since: str) -> set[int]: ...

    def outside_target(self, number: int) -> bool: ...

    def waiting_rows(self) -> list[dict[str, Any]]: ...

    def labeled_rows(self, name: str) -> list[dict[str, Any]]: ...

    def rows_of(self, numbers: Sequence[int]) -> dict[int, dict[str, Any]]: ...

    def condition_states(self, refs: Sequence[Ref], queries: Sequence[str]) -> tuple[dict[Ref, bool], dict[str, int]]: ...

    def hold_states(self, refs: Sequence[tuple[str, int]]) -> dict[tuple[str, int], dict[str, bool]]: ...

    def issue_facts(self, numbers: Sequence[int]) -> list[dict[str, Any]]: ...

    def updated_at(self, number: int) -> str: ...

    def trust_source(self) -> Optional[github.GitHub]: ...

    def my_id(self) -> Optional[int]: ...

    def is_mine(self, row: Mapping[str, Any]) -> bool: ...

    def my_login(self) -> str: ...

    def assignees(self, number: int) -> list[dict[str, Any]]: ...

    def assign_me(self, number: int) -> None: ...

    def set_milestone(self, number: int, name: str) -> None: ...

    def add_label(self, number: int, name: str) -> None: ...


def put_in_scope(issues: Tracker, number: int, kind: str, name: str) -> None:
    """Issue `number` に、流してよい範囲（設定 `queue.scope` の `<kind>:<name>`）のマイルストーンかラベルを付ける。"""
    if kind == "milestone":
        issues.set_milestone(number, name)
    else:
        issues.add_label(number, name)


def milestone_title(issue: Mapping[str, Any]) -> Optional[str]:
    """Issue の一覧の 1 件のマイルストーンの題。無ければ None。"""
    found = issue.get("milestone")
    return None if found is None else str(found["title"])


def scope_covers(scope: Mapping[str, str], issue: Mapping[str, Any]) -> bool:
    """Issue の一覧の 1 件が範囲の中か。"""
    if scope["kind"] == "milestone":
        return milestone_title(issue) == scope["name"]
    return scope["name"] in [label["name"] for label in issue["labels"]]


def _redmine(main: Path, code: GitHubIssues) -> Tracker:
    return RedmineIssues(tickets.context_of(main), tickets.ticket_io(main), main, code)


# `issues.primary` の値 → アダプターを作る関数（メインディレクトリ・コードのリポジトリの Issue の操作）
ADAPTERS: dict[str, Callable[[Path, GitHubIssues], Tracker]] = {tracker.REDMINE: _redmine}


def closed_tickets(main: Path, hub: Callable[[], github.GitHub]) -> Optional[Callable[[Iterable[int]], set[int]]]:
    """片付け（`worktree.sweep`）に渡す、Redmine のチケットのうち閉じた番号を返す関数。読めなければ閉じていないとみなして残す。
    管理先が GitHub なら、片付けが自分で読むので None。"""
    if tracker.kind_of(main) != tracker.REDMINE:
        return None

    def closed(numbers: Iterable[int]) -> set[int]:
        try:
            return {f["issue"] for f in open_tracker(main, hub).issue_facts(sorted(numbers)) if f["closed"]}
        except FAILURES as exc:
            print(f"チケットが閉じたかを読めないので、作業場所を片付けずに残す: {exc}", file=sys.stderr, flush=True)
            return set()

    return closed


def open_tracker(
    main: Path, hub: Callable[[], github.GitHub], repo: Optional[str] = None, histories: Optional[Histories] = None
) -> Tracker:
    """メインディレクトリ `main` の Issue の管理先のアダプター。`hub` はコードのリポジトリの GitHub を作る（GitHub Issues なら Issue もそこ。
    初めて読み書きするときに呼ぶ）。`repo` はコードのリポジトリ（省けば `hub` から読む）、`histories` は作り直しても使い回す編集の履歴の覚え。"""
    code = GitHubIssues(hub, repo, histories)
    kind = tracker.kind_of(main)
    return code if kind not in ADAPTERS else ADAPTERS[kind](main, code)
