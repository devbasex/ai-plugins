"""接続の見張りの外の操作（`world.World` に混ぜる）: 相手につながるかと、接続が戻るのを待っている `ndf run`（#7642）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ndf.adapters import github_history, github_points
from ndf.adapters.github_limits import GitHubError
from ndf.domains.run import outage


class ConnectionOps:
    def is_connected(self: Any, main: str, place: str) -> bool:
        """リポジトリ `main` から相手 `place` に今つながるか（`outage.is_connected`）。
        GraphQL の上限（`outage.QUOTA`）は、断られたことが残っている間だけ、Issue を読む照会を送って通るかを見る。"""
        if place == outage.QUOTA:
            return self._passes_quota(main)
        return outage.is_connected(place, Path(main))

    def _passes_quota(self: Any, main: str) -> bool:
        folder = github_points.state_folder()
        refused = github_points.refused_at(folder)
        if refused is None:
            return True
        try:
            github_history.read_newest_issue(self._hub(main))
        except GitHubError as exc:
            if exc.recoverable:  # また断られたか、応答が無い。ほかの理由の失敗は、上限を通っている
                return False
        github_points.clear_refused(folder, refused)
        return True

    def outage_waits(self: Any, main: str) -> dict[int, dict[str, Any]]:
        """接続が戻るのを待っている `ndf run` の Issue → 待ち（`place`・`since`）。"""
        return {n: dict(mark["waiting"]) for n, mark in outage.waiting_marks(self._run_folder(main)).items()}
