"""`ndf supervisor` の外の口（`world.World`）のうち、サブリポジトリごとの巡回の設定（`sub_patrols`）と、前回の時期の記録（`patrol_record`）の口
（#7256）。`World` が継ぐ。
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import limits
from ndf.core import sub_repository
from ndf.core.json_files import write_json
from ndf.domains.queue import patrol_record, sub_patrols
from ndf.domains.run import debt, need_reason

# 始めた巡回を、終わりを記録できなくても流しているとみなす秒の、上限の設定の名前
LIMIT = "queue.sub-patrol"


def _claim_file(folder: Path, kind: str) -> Path:
    """この計画が始めた巡回の記録（`patrol_record.Record`）のファイル。計画のプロセスを起動し直しても、終わりを書けるように残す。"""
    return folder / f"patrol-{kind}.json"


class SubPatrolOps:
    """サブリポジトリの巡回の設定と記録の外の口。`main` はサブリポジトリのメインディレクトリ、`kind` は巡回の種類（`sub_patrols.KINDS`）。"""

    def sub_patrol(self: Any, others: Iterable[str], main: str, name: Optional[str], kind: str) -> Optional[sub_patrols.Patrol]:
        """計画のほかのリポジトリ `others` の設定で決まる、`main`（`owner/repo` は `name`）の巡回の決まり。その設定で決めないなら None。
        `name` は最初の判断の前の計画には無いので、そのときはリモートから読む。"""
        return sub_patrols.patrol_for([Path(o) for o in others], name or self._git(main).remote_repo(), Path(main), kind, os.environ)

    def patrol_record(self, main: str, kind: str) -> Optional[patrol_record.Record]:
        """ほかの計画と共有する、前回の巡回の記録。まだ巡回していなければ None。"""
        return patrol_record.read_patrol(Path(main), kind)

    def patrol_records(self, main: str) -> dict[str, patrol_record.Record]:
        """ほかの計画と共有する、すべての種類の前回の巡回の記録（種類 → 記録）。"""
        return patrol_record.read_patrols(Path(main))

    def begin_patrol(self: Any, main: str, kind: str, seen: Optional[patrol_record.Record]) -> bool:
        """巡回を始めると書く。ほかの計画が流しているか、記録 `seen` を読んだ後に始めていれば書かずに偽（`patrol_record.claim_patrol`）。"""
        mine = patrol_record.claim_patrol(Path(main), kind, seen, limits.seconds(LIMIT))
        if mine is not None:
            write_json(_claim_file(self._run_folder(main), kind), asdict(mine))
        return mine is not None

    def finish_patrol(self: Any, main: str, kind: str, commit: Optional[str] = None) -> None:
        """この計画が始めた巡回が終わったと書く（`patrol_record.end_patrol`）。始めていなければ何もしない。"""
        claimed = _claim_file(self._run_folder(main), kind)
        if claimed.is_file():
            patrol_record.end_patrol(Path(main), kind, patrol_record.Record(**json.loads(claimed.read_text(encoding="utf-8"))), commit)
            claimed.unlink()

    def share_debt(self: Any, main: str, kind: str) -> Optional[patrol_record.Record]:
        """負債の測りの記録（起点のコミットと時刻）を、手元とほかの計画と共有する記録の新しいほうにそろえ、共有する記録を返す。
        手元が新しいのは、版上げの後の測定が書いたとき。ほかの計画が先に書いていれば、次の周でそろえる。"""
        folder, shared = self._run_folder(main), patrol_record.read_patrol(Path(main), kind)
        mine = debt.read_measured(folder)
        if mine is not None and (shared is None or shared.commit != mine["commit"]) and (shared is None or shared.before(mine["at"])):
            return patrol_record.note_patrol(Path(main), kind, shared, str(mine["at"]), str(mine["commit"])) or shared
        if shared is not None and shared.commit is not None and (mine is None or shared.commit != mine["commit"]):
            debt.write_measured(folder, shared.commit, debt.PATROLLED, "", shared.at)
        return shared

    def note_sub_rule(self: Any, main: str, measured: Optional[bool]) -> None:
        """サブリポジトリとして扱うかの判定と、版上げの後の測定が読む、負債を測るかの決まりを書く（`sub_repository.write_rule`）。"""
        sub_repository.write_rule(self._run_folder(main), measured)

    def give_patrol_reason(self: Any, main: str, number: int, kind: str) -> None:
        """メインが選んだ巡回が起票した Issue の本文に、必要な理由を書く。"""
        need_reason.give_wished(self._issues(main), number, f"メインリポジトリの設定で選んだ{sub_patrols.LABELS[kind]}から")
