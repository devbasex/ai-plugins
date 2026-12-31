"""片付けのスクリプト（`sweep`）の判断（純粋な関数）: head のブランチの PR の状態から、ブランチを消すかを決める。

- ブランチが `ndf run` の作業ブランチで、Issue が閉じたと確かめられない: PR の状態によらず残す（`ISSUE_OPEN`。設計の PR をマージした後も
  同じ名前のブランチで続きを流す。#7857）
- PR がマージされた: 消す（`MERGED`）
- PR がマージされずに閉じた: 閉じて `GRACE` たったら消す（`CLOSED`）。それより前は残す（`RECENT`）
- PR が無く、ブランチの Issue（`ndf run` の作業ブランチ）が閉じた: 消す（`ISSUE_CLOSED`。#6751）
- 開いた PR がある・PR が無い（Issue のブランチでない）・閉じた時刻が読めない: 残す

消すと決めても、未コミットの変更か、どこにも push していないコミットがあれば消さない（呼び手が git で確かめる）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional, Sequence

from ndf.domains.worktree.cleanup_decide import KEEP_NO_PR, KEEP_OPEN

# 閉じた PR のブランチを消すまでの日数（GitHub の Restore branch で戻せる間に見直せるよう残す）
GRACE = timedelta(days=14)
# 消す
MERGED = "pr_merged"
CLOSED = "pr_closed_long_ago"
ISSUE_CLOSED = "issue_closed_without_pr"
REMOVES = frozenset({MERGED, CLOSED, ISSUE_CLOSED})
# 残す（開いた PR・PR が無いは片付けの判断と同じ語）
OPEN = KEEP_OPEN
NO_PR = KEEP_NO_PR
ISSUE_OPEN = "issue_open"
RECENT = "closed_recently"


@dataclass(frozen=True)
class PullState:
    """判断に必要な PR の状態（`adapters.github.Pull` の `state`・`merged`・`closed_at` と同じ語）。"""

    state: str
    merged: bool
    closed_at: str = ""


def _closed_time(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:  # noqa: NDF401 外部コマンド: GitHub が時刻を返さなければ、閉じた時点が分からないとして残す
        return None


def verdict(pulls: Sequence[PullState], now: datetime, issue_closed: Optional[bool] = None) -> str:
    """消す理由（`REMOVES` のどれか）か、残す理由の 1 語。`pulls` は同じ head のこのリポジトリの PR（新しい順）。
    `issue_closed` はブランチの Issue が閉じたか（読めなければ偽、Issue のブランチでなければ None）。"""
    if any(p.state == "open" for p in pulls):
        return OPEN
    if issue_closed is False:
        return ISSUE_OPEN
    if not pulls:
        return ISSUE_CLOSED if issue_closed else NO_PR
    if any(p.merged for p in pulls):
        return MERGED
    closed = _closed_time(pulls[0].closed_at)
    return CLOSED if closed is not None and now - closed >= GRACE else RECENT
