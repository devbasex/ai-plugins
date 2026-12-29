"""質問の対象にする Issue の題・最後に変わった時刻・本文を、`ndf ask` の質問を止めずに読む（#7577）。

人へ問う質問は、対象の実物を読めなくても、読めなかったことを書いて出す。読めない Issue のために工程を止めないためである。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple, Optional

from ndf.domains.run import trackers


class AskedIssue(NamedTuple):
    """質問の対象の Issue。読めなかった題は空、時刻は None、本文は空。`unread` は読めなかった項目と理由（すべて読めたら空）。"""

    title: str = ""
    updated: Optional[str] = None
    body: str = ""
    unread: str = ""


def read_asked(issues: trackers.Tracker, number: int) -> AskedIssue:
    """Issue `number` の今の題・時刻・本文。項目ごとに読み、1 つを読めなくてもほかは返す。"""
    failures: list[str] = []

    def read(name: str, call: Callable[[], str], otherwise: Any = None) -> Any:
        try:
            return call()
        except Exception as exc:  # noqa: BLE001 外部コマンド: Issue のどの読み取りの失敗でも、読めなかったと書いて質問を出す
            failures.append(f"{name}（{type(exc).__name__}: {exc}）")
            return otherwise

    title = read("題", lambda: str(issues.issue_facts([number])[0]["title"]), "")
    updated = read("最後に変わった時刻", lambda: issues.updated_at(number))
    body = read("本文", lambda: issues.body(number), "")
    return AskedIssue(title, updated, body, "・".join(failures))
