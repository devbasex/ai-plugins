"""`ndf supervisor` の外の口のうち、定期の空きの確認と片付け（#6751）。`World` から呼ぶ。

- 空きの確認は `ndf run` が作業場所を作る前と同じ `disk_space` で、作業場所と記録の保存先を確かめる（PC 本体の空きを渡されていれば小さい方）
- 片付けは `queue.tidy-interval` の秒ごとに、閉じた Issue の作業場所とブランチ（`worktree.sweep`）と、閉じた Issue の `ndf run` が
  作ったコンテナ（`worktree.issue_containers`）を消す。閉じたかは Issue の管理先（GitHub Issues か Redmine）で読む
"""

from __future__ import annotations

import functools
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import github
from ndf.contracts import limits
from ndf.core import disk_space, places
from ndf.domains.run import report, trackers
from ndf.domains.worktree import issue_containers, sweep

# 作業場所とコンテナを片付ける最短の間隔
TIDY_INTERVAL = "queue.tidy-interval"


def disk_low(main: str) -> Optional[str]:
    """作業場所と記録の保存先の空きが下限を下回っていれば理由、足りていれば None。設定の下限の形が違えば `disk_space.FloorInvalid`。"""
    repo = Path(main)
    checked = disk_space.check([places.resolve("worktrees", repo), places.resolve("ndf-run", repo)], repo)
    return disk_space.stop_reason(checked.low, "新しい Issue を始めない") if checked.low else None


class Tidier:
    """リポジトリごとに最後に片付けた時刻を持ち、間隔ごとに片付ける。"""

    def __init__(self) -> None:
        self._at: dict[str, float] = {}

    def __call__(
        self, main: str, hub: Callable[[], github.GitHub], tracker: Callable[[], trackers.Tracker]
    ) -> Optional[list[dict[str, Any]]]:
        """片付けて、消せなかった `ndf run` の作業ブランチの項目（`sweep.kept_issue_items`）を返す。間隔の中なら何もせず None。"""
        at = time.monotonic()
        if main in self._at and at - self._at[main] < limits.seconds(TIDY_INTERVAL):
            return None
        self._at[main] = at
        repo, issues = Path(main), tracker()

        def closed(numbers: Iterable[int]) -> set[int]:
            return {f["issue"] for f in issues.issue_facts(sorted(numbers)) if f["closed"]}

        in_use = functools.partial(report.branch_in_use, places.resolve("ndf-run", repo), main=repo)
        rec = sweep.sweep(repo, hub(), in_use, repo, closed=closed)
        for item in issue_containers.sweep(repo, closed):
            print(f"{main} のコンテナ {item['name']}: {item['result']}（{item['reason']}）", file=sys.stderr, flush=True)
        return sweep.kept_issue_items(rec)
