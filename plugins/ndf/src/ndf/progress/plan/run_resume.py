"""失敗した耐久ワークフローの記録からの続け方（#5550 の決定 3・4・6）: `advance`（`ndf.progress.plan.run`）の部品。

どの実行を流すか（`pick`）と、今回の実行が `ERROR` で終わったときの止まり（`stopped_by`）を決める。判定そのもの（`FORK`・`STOP`）は
`run_failed.judge`（純粋な関数）が持ち、ここは計画の記録を読んで材料をそろえ、DBOS の記録（`durable`）を呼ぶ。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from ndf.core import durable
from ndf.progress import lane, model, store
from ndf.progress import plan as table
from ndf.progress.plan import run_decide, run_failed

NO_START = table.Resumed(failed=False, rerun=False)


@dataclass(frozen=True)
class Seen:
    """`advance` が冒頭で読んだ計画の記録と、実行の ID の付け方・始める入力。`events` は再開の記録 `plan_resumed` を引くのに使い、読み直さない。"""

    url: str
    root: Path
    plan_id: str
    events: Sequence[model.Event]
    ids: Callable[[int], str]
    spec: dict[str, Any]


def _unreceived(seen: Seen) -> list[tuple[str, str]] | None:
    """`deliver` の失敗の判定に使う、受け取りの記録を持たない返送待ち。計画を読めなければ None（人へ戻す側へ倒す）。"""
    try:
        with store.open_store(seen.url, seen.root) as st:
            view, rows = store.read(st, lambda conn: lane.read_view(conn, seen.plan_id))
    except (durable.StoreStopped, sa.exc.SQLAlchemyError, model.Refused):  # noqa: NDF401 ファイル: 読めない計画の DB は返送待ちを None にして人へ戻す側へ倒す（決定 6）
        return None
    return run_failed.unreceived(view, rows)


def _verdict_of(seen: Seen, failure: durable.Failure, resumed: table.Resumed) -> tuple[str, list[tuple[str, str]] | None]:
    """失敗の記録の判定（`FORK`・`STOP`）と、判定に使った返送待ち（`deliver` の失敗のときだけ読む）。"""
    requests = _unreceived(seen) if run_failed.needs_pending(failure) else None
    return run_failed.judge(failure, resumed, requests), requests


def stopped_by(seen: Seen, attempt: int, exc: Exception) -> Exception:
    """今回の実行（番号 `attempt`）が例外 `exc` で終わったときに投げる例外。`ERROR` で終わった記録があれば、固定の文の止まりにする。

    リトライを使い切った `StoreBusy` は `store_busy`、それ以外（コードの例外・リトライを付けないステップの混雑）は `workflow_failed`。
    例外の本文は結果へ載せない。`ERROR` の記録が無い例外（記録を読めない・起動できない）は、そのまま返す。
    """
    failure = durable.failure(seen.ids(attempt))
    if failure is None:
        return exc
    verdict, requests = _verdict_of(seen, failure, NO_START)
    busy = verdict == run_failed.FORK and failure.kind == store.StoreBusy.kind
    return run_failed.RunStopped(store.StoreBusy.kind if busy else run_failed.WORKFLOW_FAILED, run_failed.failure_of(failure, requests))


def pick(
    seen: Seen, attempt: int, begin: Callable[[str, dict[str, Any]], dict[str, Any]]
) -> tuple[int, Callable[[], dict[str, Any]], bool]:
    """番号 `attempt` から数えて、次に流す実行の番号と、それを流す関数と、記録した結果を待つだけか（今回は流さないか）を選ぶ。

    `begin(ID, 入力)` は実行を最初から始める関数。記録が無ければ始める。`ERROR` でなければ記録した結果を待つ。`ERROR` で次の番号の実行が
    既にあれば、そちらへ進む（別のプロセスが流し直した後。もう 1 本は流さない）。`ERROR` で次が無ければ判定し、`FORK` なら失敗した
    ステップから次の番号へ流し直し（元の記録は書き換えない）、`STOP` なら `RunStopped`（`workflow_failed`）を投げる。
    """
    ids, spec = seen.ids, seen.spec
    wid = ids(attempt)
    state = durable.status(wid)
    while True:
        if state is None:
            return attempt, lambda: begin(wid, spec), False
        if state != "ERROR":
            return attempt, lambda: durable.result(wid), True
        # 次の番号の状態は、そのままループの次の 1 回で使う（同じ ID を読み直さない）
        successor = durable.status(ids(attempt + 1))
        if successor is None:
            break
        attempt += 1
        wid, state = ids(attempt), successor
    failure = durable.failure(wid)
    if failure is None:
        raise RuntimeError(f"耐久ワークフロー {wid} は ERROR だが、失敗の記録を読めない")
    verdict, requests = _verdict_of(seen, failure, table.resumed_for(seen.events, wid))
    if verdict == run_failed.STOP:
        raise run_failed.RunStopped(run_failed.WORKFLOW_FAILED, run_failed.failure_of(failure, requests))
    new_id = ids(attempt + 1)
    if failure.function_id is None:
        return attempt + 1, lambda: begin(new_id, spec), False
    step = failure.function_id
    return attempt + 1, lambda: durable.fork(wid, step, new_id), False


def run(seen: Seen, name: str, begin: Callable[[str, dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """`pick` が選んだ実行を流し、計画の結果を返す。今回の実行が `ERROR` で終われば `stopped_by` の例外を投げる。

    実行を流す前に、キーの名前 `name` に保持の目印（`durable.hold_name`）を置き、例外なく終えたときだけ外す。目印がある間は、
    片付けが失敗の記録を移さない・消さない。移すと、次の起動が失敗の記録を見つけられず、失敗したステップからでなく最初から流す。
    先に置くのは、DBOS が `ERROR` を記録した直後にプロセスが終わっても、目印が残るようにするためである（止まりを受けてから
    置くと、その間に終わった計画は目印を持たない）。呼び手は `durable.session` の中で呼ぶ（抜けるときの退避の前に目印を外す）。
    """
    durable.hold_name(seen.root, name)
    done = _run_until_done(seen, begin)
    durable.release_name(seen.root, name)
    return done


def _run_until_done(seen: Seen, begin: Callable[[str, dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    attempt = 1
    while True:
        attempt, go, recorded = pick(seen, attempt, begin)
        try:
            done = go()
        except Exception as exc:
            raise stopped_by(seen, attempt, exc) from exc
        # 中止を起動できずに終えた 1 本と区切りで止めて終えた 1 本は記録した結果を返すだけになるので、打ち直したら次の ID で
        # 中止を試し直す・再開した計画を続ける。今回流した実行の結果はそのまま返す
        if not recorded or done["outcome"] not in run_decide.OUTCOMES_RESTARTABLE:
            return done
        attempt += 1
