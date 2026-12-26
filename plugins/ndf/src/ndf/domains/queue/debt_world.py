"""`ndf supervisor` の外の口（`world.World`）のうち、負債の巡回の測り（`debt_patrol`。#6685）の口。`World` が継ぐ。

起動・生存の確かめ・保存先・変更の量は `World` の口（`_start`・`_alive`・`_run_folder`・`_hub`・`_lines`）を使う。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

from ndf.domains.queue import base_span, debt_run
from ndf.domains.run import debt, debt_audit

# 負債の巡回の測り（`ndf supervisor --debt`）を起動したときの、このプロセスの起動の表のキーと、起動するサブコマンドと引数
DEBT_KEY = -3
DEBT_ARGS = (debt_run.TOOL, debt_run.OPTION)


class DebtPatrolOps:
    """負債の巡回の測りの外の口。`_merged` はリポジトリごとの、契機に数えたマージの数（起点の時刻とベースブランチの先頭が同じ間は読み直さない）。"""

    _merged: dict[str, tuple[str, str, int]]

    def debt_running(self: Any, main: str) -> bool:
        """このマシンで負債の測りが動いているか。"""
        return bool(self._alive(main, DEBT_KEY))

    def debt_patrol(self: Any, main: str, trigger: str) -> None:
        """契機の文 `trigger` で負債の測り（`ndf supervisor --debt`）を起動する。動いていれば 2 本目を起動しない。"""
        self._launch_debt(main, trigger, audit=False)

    def debt_audit(self: Any, main: str, trigger: str) -> None:
        """契機の文 `trigger` で負債の全体の測りを起動する（#6153）。増えの測りと同じ子プロセスなので、重ねて動かない。"""
        self._launch_debt(main, trigger, audit=True)

    def _launch_debt(self: Any, main: str, trigger: str, audit: bool) -> None:
        if self.debt_running(main):
            return
        folder = self._run_folder(main)
        debt_run.write_trigger(folder, trigger, audit)
        with (folder / debt_run.OUT).open("wb") as out, (folder / debt_run.ERR).open("wb") as err:
            self._start(main, DEBT_KEY, out=out, err=err, command=DEBT_ARGS)

    def debt_result(self: Any, main: str) -> dict[str, Any]:
        """終わった負債の測りの結果（`debt_run.patrol_ended`）。"""
        return debt_run.patrol_ended(self._run_folder(main))

    def debt_record(self: Any, main: str) -> Optional[dict[str, Any]]:
        """測りの記録（版上げと巡回の測りが書く）。まだ測っていなければ None。"""
        return debt.read_measured(self._run_folder(main))

    def debt_audit_record(self: Any, main: str) -> Optional[debt_audit.Ledger]:
        """全体の測りの記録。まだ測っていなければ None。"""
        return debt_audit.read(self._run_folder(main))

    def debt_issue_ended(self: Any, main: str, number: int) -> bool:
        """負債の Issue `number` が閉じたか。開いている Issue の写しにあれば読み足さない。"""
        issues = self._issues(main)
        return all(int(r["number"]) != number for r in self._open_rows(main, issues)) and bool(issues.is_closed(number))

    def touch_debt_record(self: Any, main: str) -> None:
        """測りの記録の時刻だけを今にする（起点のコミットは進めない）。"""
        debt.touch_measured(self._run_folder(main))

    def debt_timing(self, main: str) -> debt_run.Timing:
        """負債を測る契機の設定。読めなければ `SettingsError`。"""
        return debt_run.patrol_timing(main, os.environ)

    def debt_merged(self: Any, main: str, at: str) -> int:
        """`at` より後にベースブランチへマージした PR の数（判断の起点と同じ数え方）。先頭が変わらない間は GitHub を読み直さない。"""
        base = debt_run.patrol_base(Path(main))
        kept = self._merged.get(main)
        if kept is None or kept[:2] != (at, base.head):
            kept = self._merged[main] = (at, base.head, len(base_span.pulls_merged_after(self._hub(main), base.branch, at)))
        return int(kept[2])

    def debt_lines(self: Any, main: str, since: str) -> int:
        """前に測ったコミット `since` からベースブランチの先頭までの、測る範囲の変更の量。"""
        base = debt_run.patrol_base(Path(main))
        return int(self._lines(main, base.git, since, base.head))
