"""1 つの Issue の工程ごとの経過を、記録から組む（`ndf run --status <番号>` の `step_progress`。#5999）。

工程の並びは工程の定義から作る。途中でモードを切り替えた Issue は、切り替えるまでに通った工程の後に、切り替えた先の定義の工程をつなぐ。
直す工程は、行ったときだけ、失敗を渡す工程の後に入れる。工程ごとの値は記録の `times` から出し、出力の末尾は記録の `outputs` から読む。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, Optional

from ndf.domains.run import flow

FINISHED, RUNNING, FAILED, WAITING, PENDING, SKIPPED = "done", "running", "failed", "waiting", "pending", "skipped"


def _step_route(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    """通る工程の定義を、通る順に返す。直す工程には `repairs` を付ける。このバージョンに無いモードの記録なら、分かる所だけ。"""
    path = [dict(flow.load("mode"))]
    if "mode" not in data:
        return path
    switches = data["mode_switches"]
    modes = [*(s["from"] for s in switches), data["mode"]]
    starts = [None, *(s["step"] for s in switches)]
    ends = [*(s["after"] for s in switches), None]
    try:
        parts = [_passed_steps(flow.load(mode), start, end) for mode, start, end in zip(modes, starts, ends)]
    except Exception:  # noqa: BLE001 ファイル: 記録のモードか工程がこのバージョンの定義に無い・読めない
        return path
    for rows in parts:
        path = [p for p in path if p["id"] not in rows] + list(rows.values())  # 戻ってもう一度通る工程は、後の位置に置く
    return path


def _passed_steps(workflow: Mapping[str, Any], start: Optional[str], end: Optional[str]) -> dict[str, dict[str, Any]]:
    """定義 `workflow` の工程 `start` から `end` まで（None なら端まで）と、そこから渡す直す工程（id → 定義）。"""
    ids = [s["id"] for s in workflow["steps"]]
    rows: dict[str, dict[str, Any]] = {}
    for step in workflow["steps"][0 if start is None else ids.index(start) : len(ids) if end is None else ids.index(end) + 1]:
        rows[step["id"]] = dict(step)
        for name in (step[kind] for kind in flow.REPAIR_KINDS if kind in step):
            rows.setdefault(name, {"id": name, **workflow["repair"][name], "repairs": True})
    return rows


def _seconds_used(attempts: Sequence[Mapping[str, Any]], running: bool, now: datetime) -> Optional[int]:
    """行った回の秒の合計。`running` なら最後の回は今までの分を数える。終わりの時刻のある回が無ければ None。"""
    spans = [(a["start"], datetime.fromisoformat(a["end"])) for a in attempts if a["end"]]
    if running:
        spans.append((attempts[-1]["start"], now))
    return sum(int((end - datetime.fromisoformat(start)).total_seconds()) for start, end in spans) if spans else None


def _state(attempts: Sequence[Mapping[str, Any]], issue_state: Optional[str], ahead: bool, passed: bool) -> str:
    """工程の状態。`ahead` はこれから（もう一度）行う工程か、`passed` は今の工程より前か。"""
    if not attempts:
        return SKIPPED if passed else PENDING
    last = attempts[-1]
    if not last["end"]:
        return RUNNING if issue_state == flow.RUNNING else FAILED
    if flow.set_aside(last) or (last["ok"] and ahead):
        return PENDING
    if not last["ok"]:
        return FAILED
    return SKIPPED if last.get("skipped") else FINISHED


def _step_row(data: Mapping[str, Any], step: Mapping[str, Any], place: int, issue_state: Optional[str], now: datetime) -> dict[str, Any]:
    """工程 1 つの経過。`place` は今の工程からの位置（0 が今の工程、正は後ろ、負は前）。"""
    times = data["times"]
    attempts = [t for t in times if t["step"] == step["id"]]
    if issue_state == flow.WAITING and place == 0:
        state = WAITING
    else:  # 今の工程も、最後に行った工程でなければ、戻ってこれから行う
        ahead = "repairs" not in step and (place > 0 or (place == 0 and bool(attempts) and attempts[-1] is not times[-1]))
        state = _state(attempts, issue_state, ahead, place < 0)
    row = {
        "id": step["id"],
        "label": step["label"],
        "state": state,
        "started_at": attempts[0]["start"] if attempts else None,
        "seconds": _seconds_used(attempts, state == RUNNING, now),
        "retries": max(0, sum(1 for t in attempts if not flow.set_aside(t)) - 1),
    }
    if state == FAILED and step["id"] in data["outputs"]:
        row["output"] = data["outputs"][step["id"]]
    return row


def step_rows(data: Mapping[str, Any], issue_state: Optional[str], now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """記録 `data` の工程ごとの経過。`issue_state` は Issue の状態（`report.status_row` の `result`。落ちたプロセスの記録は `lost`）。"""
    times = data["times"]
    path = [p for p in _step_route(data) if "repairs" not in p or any(t["step"] == p["id"] for t in times)]
    known = {p["id"] for p in path}
    path += [{"id": i, "label": i, "repairs": True} for i in dict.fromkeys(t["step"] for t in times) if i not in known]
    at = next((i for i, p in enumerate(path) if p["id"] == data.get("step")), 0)
    spent_to = now or datetime.now(timezone.utc)
    return [_step_row(data, step, i - at, issue_state, spent_to) for i, step in enumerate(path)]
