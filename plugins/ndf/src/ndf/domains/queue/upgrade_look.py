"""新しいバージョンへの対応の項目（`ndf.core.upgrades`。#6855）を、コミットのツリーから判定する。

`ndf supervisor` は、メインディレクトリのファイルでなくベースブランチの先頭を見る。メインディレクトリが遅れていても、マージ済みの記録を読む。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git_untracked
from ndf.adapters.git import Git
from ndf.contracts import settings_renames
from ndf.core import settings, upgrades
from ndf.domains.release.record_decide import glob_matches


def commit_repo(git: Git, head: str) -> upgrades.Repo:
    """コミット `head` のツリーを読む読み口。"""
    paths = frozenset(git_untracked.tracked_files(git, head))

    def read(name: str) -> Optional[dict[str, Any]]:
        where = f"{settings.SETTINGS_DIR}/{name}"
        return json.loads(git.run("show", f"{head}:{where}")) if where in paths else None

    return upgrades.Repo(
        read,
        lambda patterns: any(glob_matches(p, path) for p in patterns for path in paths),
        lambda: settings_renames.any_old_keys(read),
    )


def left_at(main: Path, head: str) -> list[upgrades.Item]:
    """コミット `head` の設定で残る項目。"""
    return upgrades.open_items(commit_repo(Git(main), head))


def is_declined(main: Path, head: str, item: str) -> bool:
    """コミット `head` の記録で、項目 `item` を行わないと決めてあるか。"""
    rows = upgrades.decided_rows(commit_repo(Git(main), head))
    return item in rows and rows[item]["state"] == upgrades.DECLINED
