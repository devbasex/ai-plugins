"""`ndf run` の記録（DBOS）を期間で退避・削除し、記録の DB が太り続けないようにする（#5889）。

`ndf run` を打つたび（周ごと）に、最後の実行が期間（`durable.keep_days` の日数）より前に終わった Issue の
最後の記録を退避の表（`record.archive`）へ書いてから、その Issue の実行をすべて消す。
最後の記録は前の回の記録を引き継いだ全体なので、`--report` の集計の値は変わらない。

流している Issue（実行が終わっていない・記録が進行中か承認待ち）は、期間を過ぎても消さない。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from ndf.core import durable
from ndf.domains.run import flow, record

# 記録が流している途中の状態（進行中・承認待ち）
LIVE = (flow.RUNNING, flow.WAITING)


def _expired(last: record.Last, updated_ms: Optional[int], cutoff: datetime) -> bool:
    """Issue の最後の実行が終わっていて流しておらず、期間より前に最後に変わったか。"""
    if last.status != "SUCCESS" or last.data is None or last.data.get("status") in LIVE or updated_ms is None:
        return False
    return datetime.fromtimestamp(updated_ms / 1000, timezone.utc) < cutoff


def prune(folder: Path, now: Optional[datetime] = None, days: Optional[int] = None) -> list[int]:
    """期間を過ぎた Issue の最後の記録を退避して実行を消し、消した Issue の番号を返す。記録の DB が無ければ何もしない。"""
    if not (folder / record.FILE).is_file():
        return []
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=durable.keep_days() if days is None else days)
    latest = record._latest_runs(folder)
    with durable.records_reader(record.database_url(folder)) as client:
        rows = client.list_workflows(workflow_id_prefix=[record.PREFIX], load_input=False, load_output=False)
        updated = {r.workflow_id: r.updated_at for r in rows}
        gone = sorted(n for n, last in latest.items() if _expired(last, updated.get(last.workflow_id), cutoff))
        if not gone:
            return []
        record.archive(folder, {n: latest[n].data for n in gone})  # type: ignore[misc]  # _expired が None を除く
        ids = [r.workflow_id for r in rows if (got := record._issue_and_turn(r.workflow_id)) is not None and got[0] in gone]
        client.delete_workflows(ids, delete_children=False)
    return gone
