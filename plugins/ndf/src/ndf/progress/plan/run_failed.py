"""失敗した耐久ワークフローの記録の判定と要約（#5550 の決定 3・4・6）。DB も DBOS も読まない純粋な関数である。

`advance`（`ndf.progress.plan.run`）が、`ERROR` で終わった実行の記録（`durable.Failure`）を `judge` に渡し、流し直す（`FORK`）か
人へ戻す（`STOP`）かを受ける。計画の状態を読むのは `advance` で、結論を出すのはここである。

結果へ載せる要約（`failure_of`）と止まり（`RunStopped`）には、例外の本文を載せない。本文には、コマンドの出力に含まれていた
資格情報や利用者のデータが入りうる。載せるのは NDF が決めた値（実行の ID・ステップの名前・例外のクラスの名前）と、
止まりの種類の表の固定の文だけである。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import causes
from ndf.core import durable
from ndf.core.durable_retry import Failure
from ndf.progress import lane, store
from ndf.progress import plan as table
from ndf.progress.plan import deliver, keep_decide
from ndf.progress.store import StoreBusy

FORK, STOP = "fork", "stop"

# GitHub を変えるリリースのステップ。外の操作の済んだかが記録から分からないので、`--rerun` の指示がなければ流し直さない
RELEASE_STEPS = frozenset({"assemble_release", "settle_release"})
# 失敗の止まりの種類（結果 JSON の `cause.kind`）
WORKFLOW_FAILED = "workflow_failed"
# 例外が止まりの種類を持たない（持っても表に無い）ときの `error.summary`（見守りプロセスが知らせへ解決する値と同じ）
NO_SUMMARY = keep_decide.NO_SUMMARY


def _is_deliver(failure: Failure) -> bool:
    """失敗したステップが、回答を返送する耐久ステップ（`run.deliver`）か。"""
    return failure.step == "deliver"


def _exhausted_busy(failure: Failure) -> bool:
    """リトライを付けたステップが、`StoreBusy` でリトライを使い切った記録か。送る前の読みの混雑なので、まだ外の操作をしていない。"""
    return failure.kind == StoreBusy.kind and failure.retried


def needs_pending(failure: Failure) -> bool:
    """判定に計画の返送待ちを読む必要があるか（`deliver` の、リトライを使い切った `StoreBusy` 以外の失敗）。"""
    return _is_deliver(failure) and not _exhausted_busy(failure)


def needs_rerun(failure: Failure, unreceived: Sequence[tuple[str, str]] | None) -> bool:
    """流し直すのに `--rerun` が要る失敗か（受け取りを確かめられない `deliver`・GitHub を変えるリリースの 2 つ）。"""
    if failure.step in RELEASE_STEPS:
        return True
    return needs_pending(failure) and unreceived != []


def judge(failure: Failure, resumed: table.Resumed, unreceived: Sequence[tuple[str, str]] | None) -> str:
    """失敗の記録を `FORK`（流し直す）か `STOP`（人へ戻す）に判定する。

    `unreceived` は `deliver` の失敗のときだけ使う（`needs_pending`）。受け取りの記録を持たない返送待ちの並びで、読めなければ None。
    `resumed` は、この実行についての `start` の再開の指示（`plan.resumed_for`）。
    """
    if failure.kind == StoreBusy.kind and failure.step in durable.retrying_names(StoreBusy.kind):
        if not needs_pending(failure) or unreceived == []:
            return FORK
    if needs_rerun(failure, unreceived):
        return FORK if resumed.rerun else STOP
    return FORK if resumed.failed else STOP


def unreceived(view: lane.PlanView, rows: Mapping[str, list[lane.LaneRow]]) -> list[tuple[str, str]]:
    """返送待ちのうち、レーンの受け取りの記録を持たないリクエストの（キー, レーン）の並び。"""
    return [(d.request, d.lane) for d in deliver.pending(view, rows) if not deliver.acknowledged(d)]


def _error_summary(kind: str | None) -> str:
    """例外が持つ止まりの種類の固定の文。持たない・表に無ければ、本文は記録にあるという固定の文。"""
    return causes.row(kind).meaning if kind is not None and causes.has(kind) else NO_SUMMARY


def failure_of(failure: Failure, requests: list[tuple[str, str]] | None) -> dict[str, Any]:
    """結果 JSON の `metrics.failure`。`requests` は `unreceived` の結果で、`deliver` の失敗のときだけ載せる（読めなければ null）。"""
    out: dict[str, Any] = {
        "workflow": failure.workflow_id,
        "step": failure.step,
        "error": {"type": failure.error_type, "summary": _error_summary(failure.kind)},
        "rerun": needs_rerun(failure, requests),
    }
    if _is_deliver(failure):
        out.update(requests=None if requests is None else [{"request": k, "lane": name} for k, name in requests])
    return out


class RunStopped(Exception):
    """`advance` が、人へ戻す（`workflow_failed`）か混雑で終わる（`store_busy`）ときに投げる。

    `summary` は、固定の文とステップの名前・例外のクラスの名前だけから作る。例外の本文は使わない。
    """

    def __init__(self, kind: str, failure: dict[str, Any]) -> None:
        if kind not in (keep_decide.WORKFLOW_FAILED, StoreBusy.kind):
            raise ValueError(f"RunStopped の種類は {keep_decide.WORKFLOW_FAILED} か {StoreBusy.kind}: {kind!r}")
        meaning = causes.row(kind).meaning
        summary = meaning
        if kind == keep_decide.WORKFLOW_FAILED:
            summary = f"{meaning}（ステップ {failure['step']}・{failure['error']['type']}）"
        super().__init__(summary)
        self.kind = kind
        self.failure = failure
        self.summary = summary


def _record_url(root: Path, key: str) -> Optional[str]:
    """耐久ワークフローのキー `key`（`run.durable_key`）の記録の URL。SQLite の記録のファイルが無ければ None（失敗した実行は無い）。"""
    url = durable.run_url(root, key)
    path = store.sqlite_path(url)
    return None if path is not None and not path.is_file() else url


def _warn_record_unread(key: str, exc: Exception, detail: bool = True) -> None:
    """記録を読めなかったことをログに残す。`detail` が偽なら、例外の本文とトレースバックを出さず例外のクラスの名前だけを残す
    （SQL のバインド値に子の返した値を渡したとき。DB の例外の本文はバインド値を含みうる）。"""
    extra = {"key": key, "error_type": type(exc).__name__}
    logging.getLogger(__name__).warning("計画の耐久ワークフローの記録を読めなかった", extra=extra, exc_info=exc if detail else None)


def _error_ids(url: str, key: str, ids: Optional[list[str]] = None) -> list[str]:
    """記録の URL `url` のキー `key` の実行（`ids` を渡せばその ID だけ）のうち、状態が `ERROR` の実行の ID。読めなければ例外をそのまま投げる。"""
    records = durable.workflows(url, key) if ids is None else durable.workflows(url, key, ids=ids)
    return [w.workflow_id for w in records if w.status == "ERROR"]


def failed_runs(root: Path, key: str) -> list[str]:
    """キー `key` の記録のうち、状態が `ERROR` の実行の ID。DBOS は起動せず、計画の DB へは書かない。

    記録が無い・読めないときは空（`--rerun` を付けていれば `start_plan` が断る）。
    """
    url = _record_url(root, key)
    if url is None:
        return []
    try:
        return _error_ids(url, key)
    except Exception as exc:  # noqa: BLE001 ファイル: 記録を読めない原因は問わない。失敗した実行は無いものとして続ける（理由はログに残す）
        _warn_record_unread(key, exc)
        return []


def failed_among(root: Path, key: str, ids: Sequence[str]) -> Optional[list[str]]:
    """キー `key` の記録で、`ids` のうち状態が `ERROR` の実行の ID。記録を読めなければ None（失敗した実行が無い空と分ける）。

    見守りプロセスが、子の返した実行の ID を記録と突き合わせるのに使う。ID とキーで絞って読み、状態が `ERROR` のものを残す。
    `ids` は突き合わせる前の子の値なので、読めなかったときのログには例外の本文を出さない。読み直しはしない（呼び手がすぐ知らせる）。
    """
    url = _record_url(root, key)
    if url is None or not ids:
        return []
    try:
        return _error_ids(url, key, list(ids))
    except Exception as exc:  # noqa: BLE001 ファイル: 記録を読めない原因は問わない。呼び手が確かめられないと知らせる（例外のクラスをログに残す）
        _warn_record_unread(key, exc, detail=False)
        return None
