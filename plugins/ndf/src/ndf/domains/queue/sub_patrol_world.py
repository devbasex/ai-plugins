"""`ndf supervisor` の外の口（`world.World`）のうち、サブリポジトリごとの巡回の設定（`sub_patrols`）と、前回の時期の記録（`patrol_record`）の口
（#7256）。`World` が継ぐ。
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Optional

from ndf.domains.queue import patrol_record, sub_patrols
from ndf.domains.run import need_reason


class SubPatrolOps:
    """サブリポジトリの巡回の設定と記録の外の口。`main` はサブリポジトリのメインディレクトリ、`kind` は巡回の種類（`sub_patrols.KINDS`）。"""

    def sub_patrol(self, others: Iterable[str], main: str, name: str, kind: str) -> Optional[sub_patrols.Patrol]:
        """計画のほかのリポジトリ `others` の設定で決まる、`main`（`owner/repo` は `name`）の巡回の決まり。その設定で決めないなら None。"""
        return sub_patrols.patrol_for([Path(o) for o in others], name, Path(main), kind, os.environ)

    def patrol_record(self, main: str, kind: str) -> Optional[patrol_record.Record]:
        """ほかの計画と共有する、前回の巡回の記録。まだ巡回していなければ None。"""
        return patrol_record.read_patrol(Path(main), kind)

    def begin_patrol(self, main: str, kind: str, seen: Optional[patrol_record.Record], seconds: float) -> Optional[patrol_record.Record]:
        """巡回を始めると書く。ほかの計画が流しているか先に始めていれば None（`patrol_record.claim_patrol`）。"""
        return patrol_record.claim_patrol(Path(main), kind, seen, seconds)

    def finish_patrol(self, main: str, kind: str, mine: patrol_record.Record, commit: Optional[str] = None) -> None:
        """巡回が終わったと書く（`patrol_record.end_patrol`）。"""
        patrol_record.end_patrol(Path(main), kind, mine, commit)

    def give_patrol_reason(self: Any, main: str, number: int, kind: str) -> None:
        """メインが選んだ巡回が起票した Issue の本文に、必要な理由を書く。"""
        need_reason.give_wished(self._issues(main), number, f"メインリポジトリの設定で選んだ{sub_patrols.LABELS[kind]}から")
