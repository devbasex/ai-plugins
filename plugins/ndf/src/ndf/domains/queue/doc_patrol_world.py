"""`ndf supervisor` の外の口（`world.World`）のうち、文書の巡回（`doc_patrol`。#7224）の口。`World` が継ぐ。

起動・生存の確かめ・保存先は `World` の口（`_start`・`_alive`・`_run_folder`）を使う。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import git
from ndf.domains.queue import debt_run, doc_patrol_run
from ndf.domains.run import destination

# 文書の巡回（`ndf supervisor --doc-patrol`）を起動したときの、このプロセスの起動の表のキーと、起動するサブコマンドと引数
DOC_KEY = -5
DOC_ARGS = (doc_patrol_run.TOOL, doc_patrol_run.OPTION)


class Changes(NamedTuple):
    """前の巡回から後の、コードの変更の行数と、今のバージョン。"""

    lines: int
    version: str


class DocPatrolOps:
    """文書の巡回の外の口。"""

    def doc_setting(self, main: str) -> Optional[doc_patrol_run.Setting]:
        """巡回の設定（取得してあるベースブランチの先頭から読む）。書いていなければ None。"""
        repo_git = git.Git(Path(main))
        remote = repo_git.remote()
        return doc_patrol_run.setting_at(Path(main), f"{remote}/{destination.main_base(Path(main), repo_git, remote)}")

    def doc_running(self: Any, main: str) -> bool:
        """このマシンで文書の巡回が動いているか。"""
        return bool(self._alive(main, DOC_KEY))

    def doc_patrol(self: Any, main: str, trigger: str) -> None:
        """契機の文 `trigger` で文書の巡回を起動する。動いていれば 2 本目を起動しない。"""
        if self.doc_running(main):
            return
        folder = self._run_folder(main)
        doc_patrol_run.write_doc_trigger(folder, trigger)
        with (folder / doc_patrol_run.OUT).open("wb") as out, (folder / doc_patrol_run.ERR).open("wb") as err:
            self._start(main, DOC_KEY, out=out, err=err, command=DOC_ARGS)

    def doc_result(self: Any, main: str) -> dict[str, Any]:
        """終わった巡回の結果（`doc_patrol_run.patrol_result`）。"""
        return doc_patrol_run.patrol_result(self._run_folder(main))

    def doc_record(self: Any, main: str) -> Optional[dict[str, Any]]:
        """巡回の記録。まだ巡回していなければ None。"""
        return doc_patrol_run.read_patrolled(self._run_folder(main))

    def note_doc_version(self: Any, main: str, version: str) -> None:
        """コードが変わらずに出たリリースを、記録のバージョンに写す（後の小さな変更を、そのリリースの契機と読まない）。"""
        folder = self._run_folder(main)
        doc_patrol_run.write_patrolled(folder, {**(doc_patrol_run.read_patrolled(folder) or {}), "version": version})  # noqa: NDF501 ファイル: 記録があるときだけ呼ぶ

    def doc_changes(self, main: str, since: str) -> Changes:
        """前の巡回のコミット `since` から後のコードの変更と、今のバージョン。"""
        base = debt_run.patrol_base(Path(main))
        return Changes(doc_patrol_run.doc_code_lines(Path(main), base, since), doc_patrol_run.version_now(Path(main)))
