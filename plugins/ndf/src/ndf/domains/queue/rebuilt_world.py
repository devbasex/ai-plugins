"""計画を作り直した後に、途中だった Issue を読む外の口（`rebuilt_start`。#8065）。"""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path
from typing import Any

from ndf.domains.queue import open_pulls
from ndf.domains.queue.shape import HANDED
from ndf.domains.run import lock, owners, plan_identity


class RebuiltOps:
    """外の口（`world.World`）のうち、途中だった Issue を読む口。`World` が継ぐ。"""

    def unfinished(self: Any, main: str, named: Collection[int]) -> tuple[list[int], list[int]]:
        """途中だった Issue と、`named` のうち、開いているもの。番号は Issue の管理先で読み、PR とロックは GitHub で読む。"""
        issues, me = self._issues(main), plan_identity.current(Path(main))
        hub, repo_git = self._hub(main), self._git(main)
        label = lock.running_label(me.machine)
        found = {r["number"] for r in self._open_rows(main, issues) if label in {m["name"] for m in r["labels"]}}
        locks = owners.read_owners(repo_git, repo_git.remote()).locks
        found |= {n for n, held in locks.items() if held.held_by(me.machine, me.id) and held.step != HANDED}
        pulls = hub.pages(f"/repos/{hub.repo}/pulls", {"state": "open"})
        found |= {p["issue"] for p in open_pulls.run_pulls(pulls, hub.repo, Path(main), drafted=True)}
        rows = issues.rows_of(sorted({*found, *named}))
        opened = [n for n, row in sorted(rows.items()) if row["state"] == "open"]
        return [n for n in opened if n in found], [n for n in opened if n in named and n not in found]
