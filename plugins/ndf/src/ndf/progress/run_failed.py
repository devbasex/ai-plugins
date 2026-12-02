"""失敗した行の結果が持つ手と欠け（`run` から分けた。`run.py` の安全網の行数を守るため、責務で分ける）。

- `failed_routes`・`stale_routes`: 失敗した行で conductor が選ぶ手。`approval_stale` で止まった行は流し直しと承認ゲートの質問し直しの経路を持つ
- `failed_gaps`: `incomplete` の失敗の事象へ載せ、結果へ返す欠けの一覧（#4857）
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import causes, result
from ndf.core.plan import runner as plan_runner
from ndf.progress import carry

TOOL = __package__.rpartition(".")[2]

# 承認の後に承認の対象が変わった・有効な承認が無いマージの停止理由（`ndf ci merge --production-gate stale`。#4409）
APPROVAL_STALE = plan_runner.APPROVAL_STALE


def cmd(*args: str, ask: tuple[str, ...] = ()) -> dict[str, Any]:
    return result.command(TOOL, *args, ask=ask)


def failed_routes(machine_id: str, stage: str) -> dict[str, Any]:
    """失敗した行で conductor が選ぶ手（回答の語彙の retry・finish・cancel）。"""
    return {
        "retry": cmd("retry", machine_id, stage, ask=("reason",)),
        "finish": cmd("finish", machine_id, stage, ask=("output", "reason")),
        "cancel": cmd("cancel", machine_id, ask=("reason",)),
    }


def carry_path(root: Path, machine_id: str) -> Path:
    """会話で受けた設計 PR の回答の保存先（`approval_stale` で止まった工程ごと。場所はこの関数が決め、会話のセッションに選ばせない）。"""
    return carry.path(root, machine_id)


def stale_routes(machine_id: str, stage: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """`approval_stale` で止まった工程の経路。工程を最初から流し直す記録（routes の retry。理由は approval_stale）と、
    記録した工程を流して承認ゲートに今の承認の対象で質問し直させる `ndf progress next`（結果の next）をこの順で返す。

    `retry` はいつも `--carry` を持つ（会話の回答のファイルの有無を、結果を作る時点で決めない。会話のセッションは最初の結果を受けてから
    ファイルを書くので、有無で付けるとファイルを書いた後に打つ `retry` に付かず、会話の回答が読み込まれない）。`--carry` はファイルが
    無ければ読み込まずに流し直す。ファイルがあるときの案内は結果の summary に書く（`gate.entry.present`）。

    `ndf ci merge` は状態機械の ID と工程を知らないので、止まったプランの結果からは写さず、ここで組む（#4409 の決定 4・5）。
    """
    routes = {
        "retry": cmd("retry", machine_id, stage, "--reason", APPROVAL_STALE, "--carry"),
        "cancel": cmd("cancel", machine_id, ask=("reason",)),
    }
    return routes, cmd("next", machine_id)


def _well_formed_gaps(gaps: Any) -> list[dict[str, str]]:
    """`gaps` のうち `kind`・`name`・`reason` が空でない文字列で揃った欠けだけを写して返す。リストでなければ空。"""
    if not isinstance(gaps, list):
        return []
    keys = ("kind", "name", "reason")
    return [{k: g[k] for k in keys} for g in gaps if isinstance(g, dict) and all(isinstance(g.get(k), str) and g[k] for k in keys)]


def failed_gaps(cause: Mapping[str, Any], step: Optional[str], gaps: Any) -> list[dict[str, str]]:
    """`incomplete` の失敗の欠けの一覧。形の整った欠けがあればそれを返し、無ければ止まったステップと理由の欠けを 1 件補う（#4857）。

    結果の形は `incomplete` に 1 件以上の欠けを求める。古い事象（`gaps` を持たない）も同じ規則で補う。`incomplete` 以外は空。
    """
    if causes.kind_of(cause) != "incomplete":
        return []
    ok = _well_formed_gaps(gaps)
    if ok:
        return ok
    detail = cause.get("detail")
    return [{"kind": "step", "name": step or "unknown", "reason": detail if isinstance(detail, str) and detail else "欠けの詳細が無い"}]
