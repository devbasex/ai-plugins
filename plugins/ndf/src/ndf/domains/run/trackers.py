"""Issue の管理先のアダプターを選ぶ所（#6347）。`ndf run` と `ndf supervisor` は、ここで得た `Tracker` の口だけで Issue・チケットを読み書きする。

管理先の判定は `core/tracker.kind_of`（`.ndf/project.json` の `issues.primary`）を、ここで 1 回だけ読む。値ごとのアダプターは `ADAPTERS` の表に
並べ、表に無い値（未設定・`github`）は GitHub Issues にする。ほかの管理先（`markdown` など）は、同じ口のアダプターを 1 つ書いて表へ足す。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf.adapters import github
from ndf.core import tracker
from ndf.domains import tickets
from ndf.domains.run.issues import GitHubIssues, Ref
from ndf.domains.run.issues_redmine import RedmineIssues


class Tracker(Protocol):
    """Issue の管理先の口。`GitHubIssues`・`RedmineIssues` が同じ名前で持つ。"""

    closes_on_merge: bool

    @property
    def repo(self) -> str: ...

    def link(self, number: int) -> str: ...

    def ref(self, number: int) -> str: ...

    def issue(self, number: int) -> dict[str, Any]: ...

    def body(self, number: int) -> str: ...

    def is_closed(self, number: int) -> bool: ...

    def start_settled(self, number: int) -> bool: ...

    def approval_required(self, number: int) -> Optional[str]: ...

    def file(self, title: str, text: str, after: str, reusable: Callable[[dict[str, Any]], bool] = ...) -> str: ...

    def append(self, number: int, section: str) -> None: ...

    def put_in_body(self, number: int, heading: str, section: str) -> None: ...

    def check_criteria(self, number: int, done: Mapping[str, str]) -> None: ...

    def close(self, number: int, note: str) -> None: ...

    def reopen(self, number: int) -> bool: ...

    def wait_on(self, number: int, unmet: Sequence[str]) -> None: ...

    def unlabel_waiting(self, number: int) -> None: ...

    def require_approval(self, number: int) -> None: ...

    def mark_running(self, number: int, who: str, on: bool) -> None: ...

    def issue_id(self, number: int) -> int: ...

    def add_blocker(self, number: int, blocker_id: int) -> None: ...

    def remove_blocker(self, number: int, blocker_id: int) -> None: ...

    def open_rows(self) -> list[dict[str, Any]]: ...

    def changed_rows(self, since: str) -> list[dict[str, Any]]: ...

    def waiting_rows(self) -> list[dict[str, Any]]: ...

    def condition_states(self, refs: Sequence[Ref], queries: Sequence[str]) -> tuple[dict[Ref, bool], dict[str, int]]: ...

    def issue_facts(self, numbers: Sequence[int]) -> list[dict[str, Any]]: ...

    def trust_source(self) -> Optional[github.GitHub]: ...

    def set_milestone(self, number: int, name: str) -> None: ...

    def add_label(self, number: int, name: str) -> None: ...


def _redmine(main: Path, code: GitHubIssues) -> Tracker:
    return RedmineIssues(tickets.context_of(main), tickets.ticket_io(main), main, code)


# `issues.primary` の値 → アダプターを作る関数（メインディレクトリ・コードのリポジトリの Issue の操作）
ADAPTERS: dict[str, Callable[[Path, GitHubIssues], Tracker]] = {tracker.REDMINE: _redmine}


def open_tracker(main: Path, hub: Callable[[], github.GitHub], repo: Optional[str] = None) -> Tracker:
    """メインディレクトリ `main` の Issue の管理先のアダプター。`hub` はコードのリポジトリの GitHub を作る（GitHub Issues なら Issue もそこ。
    初めて読み書きするときに呼ぶ）。`repo` はコードのリポジトリ（省けば `hub` から読む）。"""
    code = GitHubIssues(hub, repo)
    kind = tracker.kind_of(main)
    return code if kind not in ADAPTERS else ADAPTERS[kind](main, code)
