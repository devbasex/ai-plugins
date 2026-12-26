"""`ndf supervisor` の外の口（`world.World`）のうち、健全さの見張り（`watch_health`。#7198）の口。`World` が継ぐ。

起動・生存の確かめ・保存先・Issue の管理先は `World` の口（`_start`・`_alive`・`_run_folder`・`_issues`）を使う。
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.domains.queue import health, health_advice
from ndf.domains.relay import account_registry
from ndf.domains.run import lock

# 健全さの測り（`ndf supervisor --health`）を起動したときの、このプロセスの起動の表のキーと、起動するサブコマンドと引数
HEALTH_KEY = -4
HEALTH_ARGS = (health.TOOL, health.OPTION)
# 減らし方を AI に聞く 1 回（`ndf supervisor --health-advice`。#7275）。測りとは同時に動かないので、起動の表のキーを共に使う
ADVICE_ARGS = (health_advice.TOOL, health_advice.OPTION)


class HealthOps:
    """健全さの見張りの外の口。"""

    def health_running(self: Any, main: str) -> bool:
        """このマシンで健全さの測りが動いているか。"""
        return bool(self._alive(main, HEALTH_KEY))

    def health_measure(self: Any, main: str, due: Optional[Sequence[str]] = None) -> None:
        """健全さの測り（`ndf supervisor --health`）を起動する。`due` は測るもの（None なら測りの側で決める）。動いていれば 2 本目を起動しない。"""
        if self.health_running(main):
            return
        folder = self._run_folder(main)
        folder.mkdir(parents=True, exist_ok=True)
        health.write_due(folder, due)
        with (folder / health.OUT).open("wb") as out, (folder / health.ERR).open("wb") as err:
            self._start(main, HEALTH_KEY, out=out, err=err, command=HEALTH_ARGS)

    def health_result(self: Any, main: str) -> dict[str, Any]:
        """終わった健全さの測りの結果（`health.measured_result`）。"""
        return health.measured_result(self._run_folder(main))

    def health_intervals(self, main: str) -> dict[str, float]:
        """見ることにしたものの ID → 測る間隔の秒（`health.base_intervals`）。"""
        return health.base_intervals(Path(main))

    def health_advise(self: Any, main: str, row: Mapping[str, Any]) -> None:
        """しきい値を超えた行 `row` の減らし方を AI に聞く子を起動する。"""
        folder = self._run_folder(main)
        health_advice.write_over_row(folder, row)
        with (folder / health_advice.OUT).open("wb") as out, (folder / health_advice.ERR).open("wb") as err:
            self._start(main, HEALTH_KEY, out=out, err=err, command=ADVICE_ARGS)

    def health_advised(self: Any, main: str) -> dict[str, Any]:
        """AI に聞き終えた結果（`health_advice.advice_result`）。"""
        return health_advice.advice_result(self._run_folder(main))

    def private_names(self) -> list[str]:
        """公開の Issue に書かない名前: 登録したアカウントとこのマシン。"""
        return [*account_registry.names(account_registry.store_dir(account_registry.with_shared(os.environ))), lock.machine()]

    def file_new(self: Any, main: str, title: str, body: str, labels: Sequence[str] = ()) -> int:
        """Issue を作り、番号を返す。同じ題の Issue が開いていないことは呼び手が確かめる（閉じた同じ題の Issue は使い回さない）。"""
        return int(self._issues(main).create(title, body, labels)["number"])

    def comment(self: Any, main: str, number: int, text: str) -> None:
        """Issue `number` にコメントを足す。"""
        self._issues(main).comment(number, text)
