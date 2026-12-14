"""Issue の操作のうち、`ndf run` と `ndf queue` が使う起票・追記・依存の追加と削除と、閉じているかの読み取り。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ndf.adapters import github


def file_issue(
    hub: github.GitHub, title: str, text: str, after: str, reusable: Callable[[dict[str, Any]], bool] = lambda _found: True
) -> str:
    """`title` の Issue を作り、URL を返す。`after`（ISO 8601）より後に更新された Issue に同じ題で `reusable` なものがあれば作らずにその URL。"""
    for found in hub.pages(f"/repos/{hub.repo}/issues", {"state": "all", "since": after}):
        if found.get("title") == title and reusable(found):
            return str(found["html_url"])
    return str(hub.rest("POST", f"/repos/{hub.repo}/issues", {"title": title, "body": text})["html_url"])


def append_to_body(hub: github.GitHub, number: int, section: str) -> None:
    """Issue の本文の末尾にセクションを足す。"""
    body = hub.issue_body(number).body
    hub.rest("PATCH", f"/repos/{hub.repo}/issues/{int(number)}", {"body": f"{body}\n\n{section}"})


def add_blocker(hub: github.GitHub, number: int, blocker_id: int) -> None:
    """Issue `number` の blocked by に、id が `blocker_id` の Issue を足す。"""
    hub.rest("POST", f"/repos/{hub.repo}/issues/{int(number)}/dependencies/blocked_by", {"issue_id": int(blocker_id)})


def remove_blocker(hub: github.GitHub, number: int, blocker_id: int) -> None:
    """Issue `number` の blocked by から、id が `blocker_id` の Issue を外す。"""
    hub.rest("DELETE", f"/repos/{hub.repo}/issues/{int(number)}/dependencies/blocked_by/{int(blocker_id)}")


def is_closed(hub: github.GitHub, number: int) -> bool:
    """Issue が閉じているか。"""
    return bool(hub.rest("GET", f"/repos/{hub.repo}/issues/{int(number)}")["state"] == "closed")
