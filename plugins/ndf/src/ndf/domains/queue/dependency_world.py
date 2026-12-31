"""`ndf supervisor` の外の口（`world.World`）のうち、依存の巡回（`dependency_patrol`。#7705）の口。`World` が継ぐ。"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ndf.adapters import git
from ndf.adapters.git import TAGS
from ndf.core import sub_repository
from ndf.domains.queue import debt_run, dependency_notice, dependency_record, dependency_run, sub_patrols
from ndf.domains.queue.dependency_owner import EXCLUDED, OWNER, owners_of
from ndf.domains.queue.dependency_pulls import Look, failed_updates, raises_module
from ndf.domains.queue.dependency_services import read_outside, read_repository
from ndf.domains.run import destination, ref_notes
from ndf.domains.run.issues import GitHubIssues


# 依存の巡回の 1 回の確認（`ndf supervisor --dependencies`）を起動したときの、起動の表のキーと、起動するサブコマンドと引数
DEPENDENCY_KEY = -6
DEPENDENCY_ARGS = (dependency_run.TOOL, dependency_run.OPTION)
# 起動の表のキー → 起動したプロセスの記録の名前（`world` が、計画を起動し直した後も見分ける）
STARTED_NAMES = {DEPENDENCY_KEY: dependency_run.STARTED}


def _without_our_updates(
    issues: GitHubIssues, past: dependency_record.Record, pulls: Sequence[Mapping[str, Any]], failed: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """落ちた PR の行 `failed` から、こちらの更新の Issue が開いたままの依存を上げるものを除く（同じ更新を 2 つ流さない）。"""
    ours = {k.partition("/")[2]: r["issue"] for k, rows in past.decisions.items() for r in reversed(rows) if r["issue"] is not None}
    rows = {int(p["number"]): p for p in pulls}
    return [f for f in failed if not any(raises_module(rows[f["pr"]], name) and not issues.is_closed(n) for name, n in ours.items())]


class DependencyOps:
    """依存の巡回の外の口。"""

    def watches_dependencies(self, main: str) -> bool:
        """メインリポジトリの設定（`sub_patrols`）で決めないリポジトリが、依存の巡回をするか。設定で止めたリポジトリではしない。"""
        return sub_patrols.allows_dependencies(Path(main), os.environ) and not sub_repository.is_sub_repository(Path(main), os.environ)

    def look_dependencies(self: Any, main: str) -> Look:
        """担当を決めて共有の記録に書き、CI で落ちた PR を読む。"""
        hub, repo = self._hub(main), read_repository(debt_run.patrol_base(Path(main)))
        past = dependency_record.read_dependencies(Path(main))
        found, pulls = read_outside(hub, repo)
        owners = owners_of(repo.files, found, past.owners, datetime.now(timezone.utc))
        untold = [kind for kind, row in owners.items() if row[OWNER] == EXCLUDED and kind not in past.told]
        issues = GitHubIssues.of(hub)
        failed = _without_our_updates(issues, past, pulls, failed_updates(hub, pulls, owners, issues.my_id() if pulls else None))
        new = replace(past, owners=owners, told=[*past.told, *untold])
        if new == past:
            return Look(owners, [], failed)
        try:
            written = dependency_record.write_dependencies(Path(main), hub, self._run_folder(main), new)
        except ref_notes.NoteError as exc:  # 書けない PC でも、担当は決めて知らせる（計画が同じ知らせを重ねない）
            return Look(owners, untold, failed, str(exc))
        return Look(owners, untold if written is not None else [], failed)  # ほかの計画が先に書いたら、知らせはその計画に任せる

    def dependency_running(self: Any, main: str) -> bool:
        """このマシンで依存の更新の確認が動いているか。"""
        return bool(self._alive(main, DEPENDENCY_KEY))

    def dependency_start(self: Any, main: str, asked: dependency_run.Asked) -> None:
        """依存の更新の確認を起動する。サブリポジトリは、計画のほかのリポジトリに、設定 `queue.sub_patrols` のものを足す。
        その設定を持たないリポジトリはメインでないので、使っているはずのサブリポジトリ（`Asked.expected`）は無い。"""
        folder = self._run_folder(main)
        listed = sub_patrols.patrols_in(Path(main), os.environ)
        subs = sorted({*(name.lower() for name in asked.subs), *(listed if listed is not None else ())})
        expected = [] if listed is None else sorted({*(name.lower() for name in asked.expected), *listed})
        dependency_run.write_look_input(folder, asked._replace(subs=subs, expected=expected))
        with (folder / dependency_run.OUT).open("wb") as out, (folder / dependency_run.ERR).open("wb") as err:
            self._start(main, DEPENDENCY_KEY, out=out, err=err, command=DEPENDENCY_ARGS)

    def dependency_result(self: Any, main: str) -> dict[str, Any]:
        """終わった確認の結果（`dependency_run.look_result`）。"""
        return dependency_run.look_result(self._run_folder(main))

    def dependency_state(self, sub: str) -> str:
        """計画に入っているサブリポジトリの、取得してあるベースブランチの先頭とタグ（周ごとの取得が進める）。"""
        repo_git = git.Git(Path(sub))
        remote = repo_git.remote()
        refs = f"refs/remotes/{remote}/{destination.main_base(Path(sub), repo_git, remote)}", TAGS
        listed = repo_git.ref_rows("%(objectname) %(refname)", *refs)
        if listed.returncode != 0:
            raise git.GitError(listed.stderr.strip())
        return hashlib.sha256(listed.stdout.encode()).hexdigest()

    def dependency_notices(self: Any, main: str, since: datetime) -> dict[str, datetime]:
        """`since` 以降に届いた、サブリポジトリの更新の知らせ（`dependency_notice`）。"""
        return dependency_notice.sub_repository_notices(self._hub(main), since)
