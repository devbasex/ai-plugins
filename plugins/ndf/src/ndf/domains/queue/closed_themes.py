"""`ndf supervisor` がテーマの済みを数えるために読む、閉じた Issue の写し（#7231）。

開いている Issue は `open_list.OpenList` の写しを使い、閉じたものだけをここが持つ。起動した後の最初の 1 回は `queue.theme-history` の秒だけ
さかのぼって読み、後は前回の最新の `updated_at` からの差分を読む。本文は残さず、テーマを決めるのに使う値（`themes.theme_row`）だけを残す。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from ndf.contracts import limits
from ndf.domains.queue.open_list import newest_stamp
from ndf.domains.queue.scope import is_issue
from ndf.domains.queue.themes import theme_row
from ndf.domains.run.trackers import Tracker

HISTORY = "queue.theme-history"


class ClosedThemes:
    """1 つのリポジトリの、閉じた Issue のテーマの行の写し。"""

    def __init__(self) -> None:
        self._rows: dict[int, dict[str, Any]] = {}
        self._since: Optional[str] = None

    def rows(self, issues: Tracker, opened: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """閉じた Issue と、開いている Issue と PR の一覧 `opened` の Issue の、テーマの行。"""
        first = datetime.now(timezone.utc) - timedelta(seconds=limits.seconds(HISTORY))
        since = self._since or first.isoformat(timespec="seconds").replace("+00:00", "Z")
        changed = issues.changed_rows(since)
        self._rows.update({r["number"]: theme_row(r, issues.repo) for r in changed if is_issue(r) and r["state"] == "closed"})
        self._since = newest_stamp(changed, since)
        # 開き直した Issue は、開いている一覧の行を使う
        return [*{**self._rows, **{r["number"]: theme_row(r, issues.repo) for r in opened if is_issue(r)}}.values()]
