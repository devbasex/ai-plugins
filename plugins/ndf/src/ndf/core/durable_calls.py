"""耐久ワークフローの記録を ndf run が使うための DBOS の呼び出し（#5858）。

DBOS の型と関数は `durable` から受け、このモジュールは DBOS を import しない。
"""

from __future__ import annotations

from typing import Any

from ndf.core import durable
from ndf.core import durable_locks as locks


def patched(name: str) -> bool:
    """耐久ワークフローの中で、名前 `name` の新しい処理を通るか（DBOS の patch）。前の形で記録した実行の回復では偽。

    形の違う実行の新旧の処理を分ける。"""
    return bool(durable.DBOS.patch(name))


def set_event(key: str, value: Any) -> None:
    """流れている耐久ワークフローのイベント `key` を `value` にする（耐久ステップの中からも呼べる）。

    記録の DB の書き込みの待ちが busy_timeout を超えたら `StoreBusy`（呼んだ耐久ステップがリトライする）。"""
    try:
        durable.DBOS.set_event(key, value)
    except locks.sa.exc.OperationalError as exc:
        if locks.is_busy(exc):
            raise locks.StoreBusy(f"記録の DB が混んでいて書けなかった: {type(exc).__name__}") from exc
        raise


def resume_unfinished(workflow_id: str, queue_name: str | None = None) -> Any:
    """途中で落ちた（終わっていない）実行 `workflow_id` を、記録した入力で流し直して結果を返す。済んだステップは流さない。

    DBOS の resume でキュー `queue_name`（None なら DBOS の内部のキュー）へ戻し、そのキューを聞くプロセスが取り出して流す。"""
    return durable.DBOS.resume_workflow(workflow_id, queue_name=queue_name).get_result()
