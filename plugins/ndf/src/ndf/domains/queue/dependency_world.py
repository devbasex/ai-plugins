"""`ndf supervisor` の外の口（`world.World`）のうち、依存の巡回（`dependency_patrol`。#7705）の口。`World` が継ぐ。"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ndf.adapters.github import GitHub
from ndf.adapters.github_limits import GitHubError
from ndf.core import settings, sub_repository
from ndf.domains.queue import debt_run, dependency_record
from ndf.domains.queue.base_span import Base
from ndf.domains.queue.dependency_kinds import SETTING, dependency_files
from ndf.domains.queue.dependency_owner import EXCLUDED, OWNER, owners_of
from ndf.domains.queue.dependency_pulls import Look, failed_updates
from ndf.domains.queue.dependency_services import Activity, Plan, Repository, read_activities, wanted_texts
from ndf.domains.run import ref_notes
from ndf.domains.run.issues import GitHubIssues


def read_repository(base: Base) -> Repository:
    """ベースブランチの先頭の、依存を書いたファイルと、設定の文。"""
    listed = base.git.run("ls-tree", "-r", "-z", "--name-only", "--full-tree", base.head).split("\0")
    paths = wanted_texts(listed)
    found = zip(paths, base.git.blobs(*(f"{base.head}:{p}" for p in paths)) if paths else [])
    return Repository(dependency_files(listed), {p: raw.decode("utf-8", "replace") for p, raw in found if raw is not None})


def _activities(hub: GitHub, repo: Repository) -> tuple[tuple[Activity, ...], Sequence[Mapping[str, Any]]]:
    """外部サービスの稼働の記録と、開いている PR。GitHub を読めなければ、読めない理由だけを持つ記録にする（前の担当のままにする）。"""
    try:
        pulls = hub.pages(f"/repos/{hub.repo}/pulls", {"state": "open"})
        return read_activities(hub, repo, pulls), pulls
    except GitHubError as exc:
        return (Activity("GitHub", Plan(unread=f"GitHub を読めない: {exc}")),), []


class DependencyOps:
    """依存の巡回の外の口。"""

    def watches_dependencies(self, main: str) -> bool:
        """依存の巡回をするリポジトリか。設定で止めたリポジトリと、サブリポジトリではしない。"""
        on = settings.Settings(Path(main), Path(main), os.environ).resolve(SETTING).value
        return bool(on) and not sub_repository.is_sub_repository(Path(main), os.environ)

    def look_dependencies(self: Any, main: str) -> Look:
        """担当を決めて共有の記録に書き、CI で落ちた PR を読む。"""
        hub, repo = self._hub(main), read_repository(debt_run.patrol_base(Path(main)))
        past = dependency_record.read_dependencies(Path(main))
        found, pulls = _activities(hub, repo)
        owners = owners_of(repo.files, found, past.owners, datetime.now(timezone.utc))
        untold = [kind for kind, row in owners.items() if row[OWNER] == EXCLUDED and kind not in past.told]
        failed = failed_updates(hub, pulls, owners, GitHubIssues.of(hub).my_id() if pulls else None)
        new = replace(past, owners=owners, told=[*past.told, *untold])
        if new == past:
            return Look(owners, [], failed)
        try:
            written = dependency_record.write_dependencies(Path(main), hub, self._run_folder(main), new)
        except ref_notes.NoteError as exc:  # 書けない PC でも、担当は決めて知らせる（計画が同じ知らせを重ねない）
            return Look(owners, untold, failed, str(exc))
        return Look(owners, untold if written is not None else [], failed)  # ほかの計画が先に書いたら、知らせはその計画に任せる
