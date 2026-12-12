"""計画を進める耐久ワークフローの、まとめたリリースの手（組み立ての `Assemble`・承認の後の `Settle`）を打つ耐久ステップ（#4304 の決定 11）。

判断と書き込みは `release_assemble` が持ち、外を呼ぶ口は `release_ports` が作る。ここは耐久ワークフロー
（`ndf.progress.plan.run`）との境界だけを持つ。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ndf.adapters.git import GitError
from ndf.core import durable
from ndf.progress.store import StoreBusy
from ndf.progress.plan import release_assemble, release_ports, release_settle, release_shared
from ndf.progress.plan.run_decide import Assemble, Settle

# DB へ書くだけの打ち切りと知らせのステップは、DB の混雑（`StoreBusy`）をステップの中でリトライする（#5550 の決定 3）。
# GitHub を変える組み立てと承認の後の手は、外の操作の後に繰り返して結果が同じかを確かめられないので付けない
_busy_step = durable.retrying_step(StoreBusy.kind)


@durable.step
def assemble_release(spec: dict[str, Any], batch: list[str], base: str) -> dict[str, Any]:
    """まとめたリリースの組み立てを 1 つ進める耐久ステップ（`release_assemble.advance_assembly`）。

    外を呼ぶ口（`release_ports.real_ports`）を用意できなければ（設定・リモート・保存先を読めない）、何も書かずに失敗を返す（次の観測で
    打ち直す）。世代ごとの組み立てのプランは、計画の記録の保存先 `base`（`run.record_dir`）の下に置く。"""
    try:
        found = release_ports.real_ports(spec, Path(base))
    except (release_shared.PortError, GitError) as exc:
        return {"ok": False, "step": release_shared.ASSEMBLE, "detail": str(exc)}
    return release_assemble.advance_assembly(spec, batch, found)


@_busy_step
def give_up_assembly(spec: dict[str, Any], batch: list[str], failure: dict[str, Any]) -> dict[str, Any]:
    """失敗が続いた組み立てを打ち切るか知らせて人へ戻す耐久ステップ（`release_assemble.give_up`）。"""
    return release_assemble.give_up(spec, batch, failure)


@durable.step
def settle_release(spec: dict[str, Any], ready: str, base: str) -> dict[str, Any]:
    """承認の後のまとめたリリースを 1 つ進める耐久ステップ（`release_settle.advance_settle`）。口を用意できないときの扱いは
    `assemble_release` と同じである。"""
    try:
        found = release_ports.real_ports(spec, Path(base))
    except (release_shared.PortError, GitError) as exc:
        return {"ok": False, "step": release_shared.SETTLE, "detail": str(exc)}
    return release_settle.advance_settle(spec, ready, found)


@_busy_step
def give_up_settlement(spec: dict[str, Any], ready: str, failure: dict[str, Any]) -> dict[str, Any]:
    """失敗が続いた承認の後の手を人へ知らせる耐久ステップ（`release_settle.give_up_settle`）。"""
    return release_settle.give_up_settle(spec, ready, failure)


def perform(spec: dict[str, Any], act: Assemble | Settle, base: Path) -> dict[str, Any]:
    """手 `act` を、失敗が続いていれば打ち切りか知らせの、ほかは進める耐久ステップで打つ（`base` は計画の記録の保存先）。"""
    if isinstance(act, Settle):
        if act.failure is not None:
            return give_up_settlement(spec, act.ready, act.failure)
        return settle_release(spec, act.ready, str(base))
    if act.failure is not None:
        return give_up_assembly(spec, list(act.batch), act.failure)
    return assemble_release(spec, list(act.batch), str(base))
