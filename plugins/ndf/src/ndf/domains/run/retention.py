"""`ndf run` の記録（DBOS）を期間で退避・削除し、記録の DB が太り続けないようにする（#5889）。

`ndf run` を打つたび（周ごと）に、最後の実行が期間（`durable.keep_days` の日数）より前に終わった Issue の
最後の記録を退避の表（`record.archive`）へ書いてから、その Issue の実行をすべて消す。
最後の記録は前の回の記録を引き継いだ全体なので、`--report` の集計の値は変わらない。

流している Issue（実行が終わっていない・記録が進行中か承認待ち）は、期間を過ぎても消さない。

終わった実行の途中の状態の写し（`COPIES`）は、期間を待たずに消す（`drop_copies`。#7851）。工程ごとに記録の全体が 2 つずつ残り、DB の大半を占めるためである。

続ける会話の会話の記録のファイルは、会話が終わってから `talks.KEEP` の日数を過ぎたら消す（`drop_talks`。#6565）。
Issue の会話のキーが閉じるのは、記録が進行中でも承認待ちでもなくなった時（`closed_at`）である。
会話の記録を消せなかった Issue は、その周では退避しない（退避すると会話の記録を指せなくなる）。ほかの Issue の片付けは止めない（#6623）。
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Collection, Iterable, Mapping, NamedTuple, Optional

from ndf.core import durable
from ndf.domains.run import flow, record, talks

# 記録が流している途中の状態（進行中・承認待ち）
LIVE = (flow.RUNNING, flow.WAITING)
# 記録が済んだ状態。ほか（止まり・一部だけ済んだものを含む）は続きがある
FINISHED = (flow.DONE, flow.CLOSED)
# 途中の状態の写しを持つ DBOS の表（イベントの書くたびの値と、ステップの出力）。読むのは、途中の実行の流し直しと `ERROR` の実行の fork だけ
COPIES = ("workflow_events_history", "operation_outputs")


def _expired(last: record.Last, updated_ms: Optional[int], cutoff: datetime) -> bool:
    """Issue の最後の実行が終わっていて流しておらず、期間より前に最後に変わったか。"""
    if last.status != "SUCCESS" or last.data is None or last.data.get("status") in LIVE or updated_ms is None:
        return False
    return datetime.fromtimestamp(updated_ms / 1000, timezone.utc) < cutoff


def closed_at(data: Mapping[str, Any]) -> Optional[str]:
    """Issue の記録 `data` の会話のキーが閉じた時刻: 流していなければ最後の工程の終わり（無ければ始まり）。流していれば None。"""
    if data.get("status") in LIVE or not data["times"]:
        return None
    last = data["times"][-1]
    return last.get("end") or last["start"]


class Dropped(NamedTuple):
    """会話の記録の片付けの結果: 消したファイルと、消せなかった Issue の番号ごとの理由。"""

    paths: list[Path]
    failed: dict[int, str]


def drop_talks(folder: Path, now: Optional[datetime] = None) -> Dropped:
    """Issue ごとの最後の記録の会話のうち、残す期間を過ぎた会話の記録のファイルを消す。記録の DB が無ければ何もしない。

    記録を退避して消す（`prune`）前に打つ。退避した Issue の会話は、もう読めないため。
    1 件の Issue で失敗しても、ほかの Issue は片付け、失敗した Issue を `failed` に返す（`prune` の `keep` に渡す。#6623）。"""
    if not (folder / record.FILE).is_file():
        return Dropped([], {})
    gone: list[Path] = []
    failed: dict[int, str] = {}
    for number, data in record.read_all(folder).items():  # 別の PC から読み戻した記録は、期間の前でも退避の表にある（`keep_unfinished`）
        try:
            gone.extend(_drop_expired(data, now))
        except Exception as exc:  # noqa: BLE001 ファイル: 1 件の Issue の記録と会話の記録のどの失敗でも、ほかの Issue の片付けは続ける
            failed[number] = f"{type(exc).__name__}: {exc}"
    return Dropped(gone, failed)


def _drop_expired(data: Mapping[str, Any], now: Optional[datetime]) -> list[Path]:
    """Issue の記録 `data` の会話のうち、残す期間を過ぎた会話の記録のファイルを消し、消したファイルを返す。"""
    gone = [path for path in talks.expired(talks.calls_of(data), closed_at(data), now) if path.is_file()]
    for path in gone:
        talks.drop_transcript(path)
    return gone


def prune(folder: Path, now: Optional[datetime] = None, days: Optional[int] = None, keep: Collection[int] = ()) -> list[int]:
    """期間を過ぎた Issue の最後の記録を退避して実行を消し、消した Issue の番号を返す。記録の DB が無ければ何もしない。

    `keep` の Issue（会話の記録を消せなかった Issue）は、期間を過ぎても残す。"""
    if not (folder / record.FILE).is_file():
        return []
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=durable.keep_days() if days is None else days)
    latest = record._latest_runs(folder)
    with durable.records_reader(record.database_url(folder)) as client:
        rows = client.list_workflows(workflow_id_prefix=[record.PREFIX], load_input=False, load_output=False)
        updated = {r.workflow_id: r.updated_at for r in rows}
        gone = sorted(n for n, last in latest.items() if n not in keep and _expired(last, updated.get(last.workflow_id), cutoff))
        if not gone:
            return []
        record.archive(folder, {n: latest[n].data for n in gone})  # type: ignore[misc]  # _expired が None を除く
        ids = [r.workflow_id for r in rows if (got := record._issue_and_turn(r.workflow_id)) is not None and got[0] in gone]
        client.delete_workflows(ids, delete_children=False)
    return gone


def _never_resumed(rows: Iterable[Any]) -> set[str]:
    """DBOS の実行 `rows` のうち、もう流し直さない実行の ID。

    成功した実行と、次の回がある終わった実行である。最後の回が `ERROR` なら、次の `ndf run` が写しを使って fork する（`record.run_turn`）。"""
    turns = {r.workflow_id: got for r in rows if (got := record._issue_and_turn(r.workflow_id)) is not None}
    last = {number: turn for number, turn in sorted(turns.values())}
    return {
        r.workflow_id
        for r in rows
        if (got := turns.get(r.workflow_id)) is not None
        and (r.status == "SUCCESS" or (r.status not in durable.WAITING and got[1] < last[got[0]]))
    }


def _delete_copies(conn: sqlite3.Connection, workflow_id: str) -> None:
    with conn:
        for table in COPIES:
            conn.execute(f"DELETE FROM {table} WHERE workflow_uuid = ?", (workflow_id,))  # noqa: S608 表の名前は定数


def _shrink(conn: sqlite3.Connection) -> None:
    """空いた所がファイルの半分を超えたら、ファイルを縮める。半分までは、次の書き込みが使い回す。"""
    pages, free = (conn.execute(f"PRAGMA {name}").fetchone()[0] for name in ("page_count", "freelist_count"))
    if free * 2 > pages:
        conn.execute("VACUUM")
        conn.execute("PRAGMA busy_timeout=1000")  # 次の行は、ほかの読み手を待つ間も書き込みを止める。待ち切れなければ後の書き込みが縮める
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def drop_copies(folder: Path) -> int:
    """もう流し直さない実行の途中の状態の写しを消し、消した実行の数を返す。記録の DB が無ければ何もしない。

    最後の記録（イベント・入力・出力）は残すので、読み出しと次の回は変わらない。
    流している実行の書き込みを長く止めないよう、1 つの実行ごとに書き込みを確定する。"""
    if not (folder / record.FILE).is_file():
        return 0
    with durable.records_reader(record.database_url(folder)) as client:
        settled = _never_resumed(client.list_workflows(workflow_id_prefix=[record.PREFIX], load_input=False, load_output=False))
    with closing(sqlite3.connect(folder / record.FILE, timeout=30)) as conn:
        conn.execute("PRAGMA secure_delete=OFF")  # 消した所を 0 で書き直すと、消す量と同じだけ書き込む
        conn.execute("PRAGMA synchronous=NORMAL")  # 確定ごとにディスクを待たない。電源が落ちて消したことが失われても、次の周で消し直す
        held = {i for table in COPIES for (i,) in conn.execute(f"SELECT DISTINCT workflow_uuid FROM {table}")}  # noqa: S608 表の名前は定数
        for workflow_id in sorted(held & settled):
            _delete_copies(conn, workflow_id)
        _shrink(conn)
    return len(held & settled)


def keep_unfinished(folder: Path) -> list[int]:
    """記録の DB の**写し**を、続きのある Issue の最後の実行と、済んだ Issue の最後の記録（退避の表）だけにする（`queue.carry`。#7123）。
    続きのある Issue の番号を返す。

    続きがあるかは、DBOS の状態だけでなく記録の状態で見分ける。止まり・承認待ちで終えた実行は、DBOS の上では `SUCCESS` である。"""
    latest = record._latest_runs(folder)
    done = {n: last.data for n, last in latest.items() if last.status == "SUCCESS" and last.data and last.data.get("status") in FINISHED}
    record.archive(folder, done)
    kept = {last.workflow_id for n, last in latest.items() if n not in done}
    with durable.records_reader(record.database_url(folder)) as client:
        rows = client.list_workflows(workflow_id_prefix=[record.PREFIX], load_input=False, load_output=False)
        client.delete_workflows([r.workflow_id for r in rows if r.workflow_id not in kept], delete_children=False)
    return sorted(set(latest) - set(done))
