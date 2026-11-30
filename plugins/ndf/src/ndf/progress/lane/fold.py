"""ステートマシンの事象の畳み込み（#3097）: 計画のステートマシンとレーンのステートマシンの事象から、計画の配列とレーンの順番表を求める。

どれも純粋な関数で、DB を読まない。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any, Optional

from ndf.progress import definition, model
from ndf.progress.lane.types import (
    DISPATCH_ASSEMBLE,
    IDLE_ADJUSTED,
    IDLE_LISTED,
    LANE_ROW_ENDED,
    PENDING,
    PLAN_ROW,
    RELEASE_STUCK,
    ROW_DRIFT_REVIEWED,
    ROW_ENTERED,
    ROW_HELD,
    IdleFold,
    LaneRow,
    LaneSpec,
    PlanView,
    Request,
)


# 記録に残る 11.0.13 までのレーンの plans・計画の max_lanes・max_plans は読まない（#3989 の決定 2）


def _spec(name: str, body: Mapping[str, Any]) -> LaneSpec:
    return LaneSpec(
        name=name,
        machine_id=body["machine_id"],
        kind=body["kind"],
        touches=tuple(body["touches"]),
        after=tuple(body["after"]),
        repo=body.get("repo"),
        idle=None if body.get("idle") is None else int(body["idle"]),
        sprint_plan=body.get("sprint_plan"),
        goal=body.get("goal"),
    )


def _changed_spec(spec: LaneSpec, body: Mapping[str, Any]) -> LaneSpec:
    changes = {k: (tuple(v) if isinstance(v, list) else v) for k, v in body.items() if k in ("touches", "after")}
    return replace(spec, **changes)


def _plan_base(machine_id: str, body: Mapping[str, Any], state: str, repo: Optional[str] = None) -> PlanView:
    return PlanView(
        machine_id=machine_id,
        repo=repo,
        name=body["name"],
        state=state,
        rules=tuple(body["rules"]),
        formats=dict(body["formats"]),
        ndf_version=body.get("ndf_version"),
        source=body.get("source"),
    )


def _with_request(view: PlanView, key: str, **changes: Any) -> PlanView:
    """リクエスト `key` の項目を変えた畳み込み。"""
    return replace(view, requests={**view.requests, key: replace(view.requests[key], **changes)})


def _fold_closed(view: PlanView, d: model.EventDraft) -> PlanView:
    """`request_closed` を畳み込む。中身に `release` の無い閉じ方は、記録済みのリリースの結果を残す。

    まとめたリリースの止まりを閉じたら、`ready` が指すリクエストの起動の記録を空に戻す（マージを起動し直せる）。
    """
    request = view.requests[d.row_key]
    changes: dict[str, Any] = {"closed": d.reason}
    if d.payload is not None:
        changes.update({k: v for k, v in d.payload.items() if k in ("release", "level")})
    view = _with_request(view, d.row_key, **changes)
    ready = request.body.get("ready") if request.body.get("kind") == RELEASE_STUCK else None
    return _with_request(view, ready, dispatched=None) if ready in view.requests else view


def _fold_request_event(view: PlanView, d: model.EventDraft) -> PlanView:
    """リクエスト 1 件に記録を足す事象（行のキーはリクエストのキー）。"""
    body, key = d.payload, d.row_key
    if d.kind == "request_closed":
        return _fold_closed(view, d)
    if d.kind == "request_answered":
        return _with_request(view, key, answer=dict(body))
    if d.kind == "answer_delivered":
        return _with_request(view, key, delivered=body["via"])
    if d.kind == "release_recorded":
        return _with_request(view, key, release=dict(body))
    if d.kind == "release_dispatched":
        return _with_request(view, key, dispatched=dict(body))
    return view


def _fold_progress_event(view: PlanView, d: model.EventDraft) -> PlanView:
    """触る場所の解放・レーンが決めた記録・組み立ての開始の事象。ほかの事象はリクエストの事象として畳む。"""
    body, key = d.payload, d.row_key
    if d.kind == "touches_released":
        return replace(view, released=view.released | {(key, body["row"])})
    if d.kind == "touches_restored":
        return replace(view, released=view.released - {(key, body["row"])})
    if d.kind == "lane_decided":
        return replace(view, decided=(*view.decided, {"lane": key, **body}))
    if d.kind == "release_assembly_started":
        return replace(view, assemblies=(*view.assemblies, dict(body)))
    if d.kind == "release_dispatched" and body.get("step") == DISPATCH_ASSEMBLE:
        # 組み立ての起動の記録は、同じ世代の開始の記録の `dispatched` に置く（#4304 の決定の記録の前提 6）
        got = tuple({**a, "dispatched": dict(body)} if a["generation"] == body["generation"] else a for a in view.assemblies)
        return replace(view, assemblies=got)
    return _fold_request_event(view, d)


def _fold_plan_event(view: PlanView, d: model.EventDraft) -> PlanView:
    body, key = d.payload, d.row_key
    if d.kind == "lane_added":
        return replace(view, lanes={**view.lanes, key: _spec(key, body)})
    if d.kind == "lane_changed":
        if key == PLAN_ROW:
            # 計画の上限の変更の事象（11.0.13 までの max_lanes・max_plans。#3989 で廃止）は計画の状態を変えない
            return view
        return replace(view, lanes={**view.lanes, key: _changed_spec(view.lanes[key], body)})
    if d.kind == "request_opened":
        req = Request(key, body.get("lane"), dict(body["body"]), d.reason)
        return replace(view, requests={**view.requests, key: req})
    return _fold_progress_event(view, d)


def fold_plan(machine_id: str, events: list[model.Event], repo: Optional[str] = None) -> PlanView:
    """計画のステートマシンの事象から、レーンの配列・規則・リクエスト・計画の状態を求める。`repo` は計画のリポジトリ。"""
    created = [e for e in events if e.draft.kind == "created" and e.draft.row_key == PLAN_ROW]
    if not created:
        raise model.Refused(f"計画のステートマシン {machine_id} に計画の行が無い")
    state = model.table_state("plan", events)
    view = _plan_base(machine_id, created[0].draft.payload, state, repo)
    for ev in events:
        view = _fold_plan_event(view, ev.draft)
    return replace(view, idle=fold_idle(events))


def fold_idle(events: Iterable[model.Event]) -> IdleFold:
    """計画の事象から、最後の一覧（`idle_listed`）・課題ごとの最後の調整（`idle_adjusted`）・最後の行の終わりの番号を求める。"""
    got = IdleFold()
    for ev in events:
        d = ev.draft
        if d.kind == IDLE_LISTED:
            got = replace(got, listed=dict(d.payload), listed_seq=ev.seq, idle_seq=ev.seq)
        elif d.kind == IDLE_ADJUSTED:
            issue, how = int(d.payload["issue"]), d.payload["how"]
            rest = {k: v for k, v in got.adjusted.items() if k != issue}
            adjusted = rest if how == "clear" else {**rest, issue: (how, ev.seq)}
            got = replace(got, adjusted=adjusted, touched={**got.touched, issue: ev.seq}, idle_seq=ev.seq)
        elif d.kind == LANE_ROW_ENDED:
            got = replace(got, ended_seq=ev.seq, ended_at=ev.at)
    return got


def _row_from(rows: dict[str, LaneRow], ev: model.Event) -> Optional[LaneRow]:
    """1 件の事象を当てた後の行。行の位置を変えない事象だけを扱う（位置は `fold_lane` が持つ）。"""
    d = ev.draft
    row = rows.get(d.row_key)
    if d.kind == "row_added":
        # 作業から作った行だけが作業の名前と触る場所を持つ（欄の無い事象は None として読む。#4550）
        touches = d.payload.get("touches")
        seed = {"work": d.payload.get("work"), "touches": None if touches is None else tuple(touches)}
        return LaneRow(d.row_key, dict(d.payload["input"]), PENDING, reason=d.reason, **seed)
    if row is None:
        return None
    if d.kind == "row_answered":
        return replace(row, answered_seq=ev.seq, answered_at=ev.at)
    if d.kind == "row_resumed":
        return replace(row, resumed_seq=ev.seq)
    if d.kind == ROW_ENTERED:
        phase, paths = d.payload["phase"], d.payload.get("paths")
        spec = tuple(paths) if paths is not None else row.spec_paths
        row = replace(row, phase=phase, entered_seq=ev.seq, entered={**row.entered, phase: ev.seq}, spec_paths=spec)
        return _implementing(row, ev.seq, d.payload) if phase == definition.implementation_phase() else row
    if d.kind == ROW_HELD:
        paths = d.payload.get("paths")
        held = (tuple(d.payload["phase"]), None if paths is None else tuple(paths))
        base = row.hold_base if row.hold_base is not None or "base_sha" not in d.payload else (d.payload["ref"], d.payload["base_sha"])
        return replace(row, held_seq=ev.seq, held_at=ev.at, held=dict(d.payload), held_phase=held[0], held_paths=held[1], hold_base=base)
    if d.kind == ROW_DRIFT_REVIEWED:
        return replace(row, drift_reviewed=True)
    if d.kind == "row_recovery_requested":
        return replace(row, recovery_seq=ev.seq)
    sprint = d.payload.get("sprint_id") if d.payload else None
    if d.state is None:
        return row
    gated = bool(d.payload.get("gated")) if d.kind == "row_started" and d.payload else row.gated
    return replace(row, state=d.state, sprint_id=sprint if sprint is not None else row.sprint_id, reason=d.reason, gated=gated)


def _implementing(row: LaneRow, seq: int, payload: Mapping[str, Any]) -> LaneRow:
    """実装の `row_entered`: 実装の開始の番号と、変わったファイル（待った行だけ。読めなければ null）と確認の要否。"""
    drift = payload.get("drift")
    return replace(row, implementing_seq=seq, drift=None if drift is None else tuple(drift), review=bool(payload.get("review")))


def _placed(order: list[str], key: str, index: Optional[int]) -> list[str]:
    rest = [k for k in order if k != key]
    at = len(rest) if index is None else max(0, min(index, len(rest)))
    return [*rest[:at], key, *rest[at:]]


def fold_lane(events: Iterable[model.Event]) -> list[LaneRow]:
    """レーンのステートマシンの事象から、順番表の行を並びの順に求める。"""
    rows: dict[str, LaneRow] = {}
    order: list[str] = []
    for ev in events:
        d = ev.draft
        if d.kind in ("row_added", "row_moved"):
            order = _placed(order, d.row_key, d.payload.get("index"))
        got = _row_from(rows, ev)
        if got is not None:
            rows[d.row_key] = got
    return [rows[k] for k in order]
