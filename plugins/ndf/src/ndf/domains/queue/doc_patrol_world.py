"""`ndf supervisor` の外の口（`world.World`）のうち、文書の巡回（`doc_patrol`。#7224）の口。`World` が継ぐ。

起動・生存の確かめ・保存先は `World` の口（`_start`・`_alive`・`_run_folder`）を使う。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.domains.queue import base_span, debt_run, doc_patrol_run, patrol_record
from ndf.domains.queue.sub_patrols import DOCS

# 文書の巡回（`ndf supervisor --doc-patrol`）を起動したときの、このプロセスの起動の表のキーと、起動するサブコマンドと引数
DOC_KEY = -5
DOC_ARGS = (doc_patrol_run.TOOL, doc_patrol_run.OPTION)

# ほかの計画の巡回を写した記録の、契機の文
SHARED = "ほかの計画の巡回"


class Changes(NamedTuple):
    """前の巡回から後の、コードの変更の行数と、今のバージョン。"""

    lines: int
    version: str


class DocPatrolOps:
    """文書の巡回の外の口。"""

    def doc_setting(self, main: str) -> Optional[doc_patrol_run.Setting]:
        """巡回の設定（取得してあるベースブランチの先頭から読む）。書いていなければ None。"""
        return doc_patrol_run.base_setting(Path(main))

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

    def share_docs(self: Any, main: str) -> Optional[patrol_record.Record]:
        """巡回の記録（時刻と見たコミット）を、手元とほかの計画と共有する記録の新しいほうにそろえ、共有する記録を返す。
        手元が新しいのは、共有を始める前の巡回があるとき。まだ見えない機能（`hidden`）は共有せず、手元に残す。"""
        folder, shared = self._run_folder(main), patrol_record.read_patrol(Path(main), DOCS)
        mine = doc_patrol_run.read_patrolled(folder)
        if mine is not None and (shared is None or (shared.commit != mine["commit"] and shared.before(mine["at"]))):
            return patrol_record.note_patrol(Path(main), DOCS, shared, mine["at"], mine["commit"]) or shared
        if shared is not None and shared.commit is not None and (mine is None or shared.commit != mine["commit"]):
            version = base_span.latest_version(debt_run.patrol_base(Path(main))._replace(head=shared.commit))
            hidden = mine["hidden"] if mine is not None else []
            row = {"at": shared.at, "commit": shared.commit, "version": version, "trigger": SHARED, "hidden": hidden}
            doc_patrol_run.write_patrolled(folder, row)
        return shared

    def note_doc_version(self: Any, main: str, version: str) -> None:
        """コードが変わらずに出たリリースを、記録のバージョンに写す（後の小さな変更を、そのリリースの契機と読まない）。"""
        folder = self._run_folder(main)
        doc_patrol_run.write_patrolled(folder, {**(doc_patrol_run.read_patrolled(folder) or {}), "version": version})  # noqa: NDF501 ファイル: 記録があるときだけ呼ぶ

    def doc_changes(self, main: str, since: str) -> Changes:
        """前の巡回のコミット `since` から後のコードの変更と、今のバージョン。"""
        base = debt_run.patrol_base(Path(main))
        return Changes(doc_patrol_run.doc_code_lines(Path(main), base, since), doc_patrol_run.version_now(Path(main)))
