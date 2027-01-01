"""`ndf supervisor` の外の口（`world.World`）のうち、設定の見回り（`setting_patrol`。#7953）の口。`World` が継ぐ。"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.core import places, upgrades
from ndf.domains.ask import files, store
from ndf.domains.queue import setting_patrol_round as rounds
from ndf.domains.queue.setting_patrol_issue import HEADS

# 設定の調べ（`ndf supervisor --setting-patrol`）を起動したときの、起動の表のキーと、起動するサブコマンドと引数
SETTING_KEY = -7
SETTING_ARGS = (rounds.TOOL, rounds.OPTION)
# 起動の表のキー → 起動したプロセスの記録の名前（`world._started_name`）
STARTED_NAMES = {SETTING_KEY: rounds.STARTED}


class SettingPatrolOps:
    """設定の見回りの外の口。"""

    def settings_running(self: Any, main: str) -> bool:
        """このマシンで設定の調べが動いているか。"""
        return bool(self._alive(main, SETTING_KEY))

    def settings_start(self: Any, main: str, told: Mapping[str, Any]) -> None:
        """設定の調べを子のプロセスで始める。動いていれば 2 本目を始めない。`told` は調べに渡すもの。"""
        if self.settings_running(main):
            return
        folder = self._run_folder(main)
        folder.mkdir(parents=True, exist_ok=True)
        rounds.write_told(folder, told)
        with (folder / rounds.OUT).open("wb") as out, (folder / rounds.ERR).open("wb") as err:
            self._start(main, SETTING_KEY, out=out, err=err, command=SETTING_ARGS)

    def settings_result(self: Any, main: str) -> dict[str, Any]:
        """終わった設定の調べの結果（`setting_patrol_round.round_result`）。"""
        return rounds.round_result(self._run_folder(main))

    def settings_setup(self, main: str) -> Optional[str]:
        """clone したディレクトリの記録にある、「NDF の設定を行うか」への回答。無いか読めなければ None。"""
        try:
            found = upgrades.whole_record(upgrades.folder_repo(Path(main))).setup
        except (upgrades.UpgradeError, OSError):  # noqa: NDF401 ファイル: 壊れた記録は、調べが理由を返す
            return None
        return None if found is None else str(found["choice"])

    def settings_settled(self, main: str, ident: str) -> bool:
        """質問 `ident` に人が回答したか、取り下げられたか。"""
        folder = places.resolve("ndf-ask", Path(main))
        question = store.question_of(folder, ident) if folder.is_dir() else None
        return question is not None and question["state"] != files.WAITING

    def settings_issues(self: Any, main: str) -> list[int]:
        """開いている設定の Issue の番号。ほかのマシンが作ったものと、置き換える前の題のバージョンへの対応の Issue も数える。"""
        return [number for head in HEADS for number in self.titled_all(main, head)]
