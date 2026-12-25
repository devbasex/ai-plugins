"""`ndf supervisor` の外の口（`world.World`）のうち、健全さの見張り（`watch_health`。#7198）の口。`World` が継ぐ。

起動・生存の確かめ・保存先・Issue の管理先は `World` の口（`_start`・`_alive`・`_run_folder`・`_issues`）を使う。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ndf.domains.queue import health

# 健全さの測り（`ndf supervisor --health`）を起動したときの、このプロセスの起動の表のキーと、起動するサブコマンドと引数
HEALTH_KEY = -4
HEALTH_ARGS = (health.TOOL, health.OPTION)


class HealthOps:
    """健全さの見張りの外の口。"""

    def health_running(self: Any, main: str) -> bool:
        """このマシンで健全さの測りが動いているか。"""
        return bool(self._alive(main, HEALTH_KEY))

    def health_measure(self: Any, main: str) -> None:
        """健全さの測り（`ndf supervisor --health`）を起動する。動いていれば 2 本目を起動しない。"""
        if self.health_running(main):
            return
        folder = self._run_folder(main)
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / health.OUT).open("wb") as out, (folder / health.ERR).open("wb") as err:
            self._start(main, HEALTH_KEY, out=out, err=err, command=HEALTH_ARGS)

    def health_result(self: Any, main: str) -> dict[str, Any]:
        """終わった健全さの測りの結果（`health.measured_result`）。"""
        return health.measured_result(self._run_folder(main))

    def file_new(self: Any, main: str, title: str, body: str, labels: Sequence[str] = ()) -> int:
        """Issue を作り、番号を返す。同じ題の Issue が開いていないことは呼び手が確かめる（閉じた同じ題の Issue は使い回さない）。"""
        return int(self._issues(main).create(title, body, labels)["number"])

    def comment(self: Any, main: str, number: int, text: str) -> None:
        """Issue `number` にコメントを足す。"""
        self._issues(main).comment(number, text)
