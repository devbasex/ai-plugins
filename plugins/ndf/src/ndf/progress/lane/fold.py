"""ステートマシンの事象の畳み込み（#3097）: 計画のステートマシンとレーンのステートマシンの事象から、計画の配列とレーンの順番表を求める。

どれも純粋な関数で、DB を読まない。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from typing import Any, Optional

from ndf.progress import definition, model, stages
from ndf.progress.lane.merge_files import MergeFiles, build_merge_files
from ndf.progress.lane.types import (
    DISPATCH_ASSEMBLE,
    IDLE_ADJUSTED,
    IDLE_LISTED,
    LANE_CHANGED,
    LANE_INPUT_KINDS,
    LANE_ROW_ENDED,
    LIFT_RULE,
    APPROVAL_WAIT,
    PHASE_WAIT,
    MERGE_FILES_SET,
    MOVED,
    ORDER_CHECKED,
    ORDER_KEPT,
    ORDER_RULE,
    PENDING,
    PLAN_INPUT_KINDS,
    PLAN_ROW,
    RELEASE_STUCK,
    RESUMED,
    RESUMED_RUN,
    ROW_ADDED,
    ROW_MOVED,
    ROW_DRIFT_REVIEWED,
    ROW_ENTERED,
    ROW_HELD,
    FAILURES,
    TOUCHES_COMPARED,
    UNVERIFIED,
    TOUCHES_FOUND,
    TOUCHES_RETRY,
    DONE_STATES,
    RUNNING,
    Checked,
    DefaultAfter,
    IdleFold,
    LaneRow,
    LaneSpec,
    PlanView,
    Request,
    RowTouches,
    ScopeChange,
    MARK_LEFT,
    StandbyMark,
    Wait,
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
        touches_from_design=bool(body.get("touches_from_design")),
    )


def _default_after(pairs: tuple[DefaultAfter, ...], body: Mapping[str, Any], after: tuple[str, ...]) -> tuple[DefaultAfter, ...]:
    """`after` を書いた `lane_changed`（中身 `body`）の後に持つ、既定の順序が足した組（#5298 の受け入れ条件 7）。`after` は変えた後の値。

    オーガナイザー（`rule` も `MOVED` もなし）が `after` を書いたら、そのレーンの組をすべて手放す。`lane add --replace` の
    付け替え（`MOVED` あり）は組を残す。既定の順序は `ref` の組を足し（`ref` と `row` を持たない前の形は追わない）、
    外した変更は `ref` の組を消す。`after` に無い `ref` の組は持たない（不変条件 I38）。
    """
    rule = body.get("rule")
    if rule is None and MOVED not in body:
        return ()
    if rule == ORDER_RULE and "ref" in body and "row" in body:
        pairs = (*pairs, DefaultAfter(body["row"], body["ref"]))
    elif rule == LIFT_RULE:
        pairs = tuple(p for p in pairs if p.ref != body["ref"])
    return tuple(p for p in pairs if p.ref in after)


def _changed_spec(spec: LaneSpec, body: Mapping[str, Any]) -> LaneSpec:
    """`lane_changed` を当てたレーン。組の記録は `after` を書いた変更でだけ求め直し、触る場所だけの変更ではそのまま持つ。"""
    changes: dict[str, Any] = {"touches": tuple(body["touches"])} if "touches" in body else {}
    if "after" in body:
        after = tuple(body["after"])
        changes.update(after=after, default_after=_default_after(spec.default_after, body, after))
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


def _scope_change(view: PlanView, seq: int, lane: str, body: Mapping[str, Any]) -> PlanView:
    """レーンの追加と変更の、触る場所と `after` を `scope_log` に積む。"""
    files, after = (None if k not in body else tuple(body[k]) for k in ("touches", "after"))
    if files is None and after is None:
        return view
    change = ScopeChange(seq, lane, files=files, after=after, batch=body.get("batch"))
    return replace(view, scope_log=(*view.scope_log, change))


def _fold_touches(view: PlanView, ev: model.Event) -> PlanView:
    """`touches_found` を行ごとに畳み込む。設計の記録は置き換え、差分は和を足す（読めなかった差分は和を消さない）。"""
    body, lane = ev.draft.payload, ev.draft.row_key
    key = (lane, body["row"])
    held = view.touches[key] if key in view.touches else RowTouches()
    files = body.get("files")
    if body["source"] == "design":
        design = None if files is None else tuple(files)
        got = replace(held, design_seq=ev.seq, design_pr=body.get(stages.DESIGN_PR), design=design, seq=ev.seq)
        retries = {k: v for k, v in view.retries.items() if k != (lane, body["row"], "design")}
        view = replace(view, retries=retries, scope_log=(*view.scope_log, ScopeChange(ev.seq, lane, row=body["row"], files=design)))
    else:
        sources = body["from"] if "from" in body else []
        assigned = body["pulls"] if "pulls" in body else []
        read = {(f["repo"], int(f["pr"]), f["base"], f["head"]) for f in sources}
        pulls = {(p["repo"], int(p["pr"])) for p in assigned}
        got = replace(
            held,
            changed=held.changed if files is None else held.changed | set(files),
            read=held.read | read,
            pulls=held.pulls | pulls,
            final_seq=ev.seq if body.get("final") else held.final_seq,
            seq=ev.seq,
        )
    return replace(view, touches={**view.touches, key: got})


def _fold_retry(view: PlanView, ev: model.Event) -> PlanView:
    body = ev.draft.payload
    key = (ev.draft.row_key, body["row"], body["source"])
    got = (int(body[FAILURES]), body.get(stages.DESIGN_PR))
    return replace(view, retries={**view.retries, key: got})


def _fold_compared(view: PlanView, ev: model.Event) -> PlanView:
    body = ev.draft.payload
    seen = dict(body["seen"])
    return replace(
        view,
        seen=seen,
        fresh_seen=seen if body["fresh"] else view.fresh_seen,
        design_overlaps=tuple(body["design_overlaps"]),
        places=tuple(body["places"]),
        owed={o["plan_id"]: dict(o) for o in body["owed"]},
    )


def _with_request(view: PlanView, key: str, **changes: Any) -> PlanView:
    """リクエスト `key` の項目を変えた畳み込み。"""
    return replace(view, requests={**view.requests, key: replace(view.requests[key], **changes)})


def _fold_closed(view: PlanView, d: model.EventDraft) -> PlanView:
    """`request_closed` を畳み込む。中身に `release` の無い閉じ方は、記録済みのリリースの結果を残す。

    まとめたリリースの止まりを閉じたら、`ready` が指すリクエストの起動の記録の打った回数を 0 に戻し、再開の項目（`resumed`）を立てる（上限まで
    実行し直せる）。記録そのものは残し、結び付けた実行と後処理の結果を判定に使い続ける（後処理の成功を見ないまま記録へ進まない）。
    閉じる事象が再開する実行の id（`resume_run`）を持つときだけ、その実行の取り消しを再開したものとして `RESUMED_RUN` に置く。
    """
    request = view.requests[d.row_key]
    changes: dict[str, Any] = {"closed": d.reason}
    if d.payload is not None:
        changes.update({k: v for k, v in d.payload.items() if k in ("release", "level")})
        if "rule" in d.payload:
            changes["closed_rule"] = d.payload["rule"]
    view = _with_request(view, d.row_key, **changes)
    ready = request.body.get("ready") if request.body.get("kind") == RELEASE_STUCK else None
    held = view.requests[ready].dispatched if ready in view.requests else None
    if held is None:
        return view
    resumed: dict[str, Any] = {**held, "attempt": 0, RESUMED: True}
    if d.payload is not None and d.payload.get("resume_run") is not None:
        resumed[RESUMED_RUN] = int(d.payload["resume_run"])
    return _with_request(view, ready, dispatched=resumed)


def apply_merge_files(view: PlanView, body: Mapping[str, Any], seq: int, build: bool = False) -> PlanView:
    """`merge_files_set`（番号 `seq`、中身 `body`）を計画へ写す。写す欄はここだけで決める（#5298）。

    履歴の畳み込み（`_fold_plan_event`）と、観測が追記した直後の計画（`plan.merge_sync.synced_view`）が共用する。
    畳み込みは行だけを拾い（`build` が偽）、パターンは終わりに最後の一覧から 1 回だけ作る。追記した直後は 1 件だけなので
    ここで作る（`build` が真）。"""
    lines = tuple(body["files"])
    files = build_merge_files(lines) if build else MergeFiles(lines)
    return replace(view, merge_files=files, merge_files_invalid=body.get("invalid"), merge_files_seq=seq)


def _fold_order_kept(view: PlanView, ev: model.Event) -> PlanView:
    """足した `after` を外さなかった記録（`default_order_kept`。#5298）。組の最後の理由を置き換える。"""
    d = ev.draft
    spec = view.lanes[d.row_key]
    pairs = tuple(replace(p, kept=d.reason) if p.ref == d.payload["ref"] else p for p in spec.default_after)
    return replace(view, lanes={**view.lanes, d.row_key: replace(spec, default_after=pairs)})


def _fold_order_checked(view: PlanView, ev: model.Event) -> PlanView:
    """足した `after` を外す判定の記録（`default_order_checked`。#5298）。計画の最後の判定を置き換える。"""
    body = ev.draft.payload
    return replace(view, checked=Checked(dict(body["basis"]), tuple(tuple(r) for r in body["refused"])))


def _note_input(view: PlanView, ev: model.Event) -> PlanView:
    """判定の入力を変える計画の事象なら、`input_seqs` のこの計画の番号を進める（#5298）。差分の `touches_found` は数えない。"""
    kind = ev.draft.kind
    if kind not in PLAN_INPUT_KINDS or (kind == TOUCHES_FOUND and ev.draft.payload["source"] != "design"):
        return view
    return replace(view, input_seqs={**view.input_seqs, view.machine_id: ev.seq})


def input_seq(events: Iterable[model.Event]) -> int:
    """レーンのステートマシンの事象のうち、判定の入力を変える種類の最後の番号（無ければ 0。#5298）。"""
    return max((e.seq for e in events if e.draft.kind in LANE_INPUT_KINDS), default=0)


def _fold_lane(view: PlanView, ev: model.Event) -> PlanView:
    """`lane_added`・`lane_changed` を当てたレーンと、触る場所・`after` の変更の記録。"""
    d = ev.draft
    body, key = d.payload, d.row_key
    if d.kind == LANE_CHANGED and key == PLAN_ROW:
        # 計画の上限の変更の事象（11.0.13 までの max_lanes・max_plans。#3989 で廃止）は計画の状態を変えない
        return view
    spec = _spec(key, body) if d.kind == "lane_added" else _changed_spec(view.lanes[key], body)
    return _scope_change(replace(view, lanes={**view.lanes, key: spec}), ev.seq, key, body)


def _fold_completed(view: PlanView, ev: model.Event) -> PlanView:
    body = ev.draft.payload
    return replace(view, unverified=tuple(body[UNVERIFIED])) if body and UNVERIFIED in body else view


def _fold_opened(view: PlanView, ev: model.Event) -> PlanView:
    d = ev.draft
    req = Request(d.row_key, d.payload.get("lane"), dict(d.payload["body"]), d.reason)
    return replace(view, requests={**view.requests, d.row_key: req})


def _fold_released(view: PlanView, ev: model.Event) -> PlanView:
    """`touches_released`・`touches_restored` で、行の触る場所を手放した組を足し引きする。"""
    d = ev.draft
    pair = (d.row_key, d.payload["row"])
    released = view.released | {pair} if d.kind == "touches_released" else view.released - {pair}
    return replace(view, released=released, release_seqs={**view.release_seqs, pair: ev.seq})


def _fold_dispatched(view: PlanView, ev: model.Event) -> PlanView:
    """`release_dispatched`。組み立ての起動は同じ世代の開始の記録へ、ほかはリクエストの記録へ置く。"""
    d = ev.draft
    body = d.payload
    if body.get("step") != DISPATCH_ASSEMBLE:
        return _with_request(view, d.row_key, dispatched=dict(body))
    # 組み立ての起動の記録は、同じ世代の開始の記録の `dispatched` に置く（#4304 の決定の記録の前提 6）
    got = tuple({**a, "dispatched": dict(body)} if a["generation"] == body["generation"] else a for a in view.assemblies)
    return replace(view, assemblies=got)


def _wait_covers(covers: Any) -> tuple[Wait, ...]:
    """`covers` の待ち。配列の項目のうち、理由が `phase`・`approval` で、キーが文字列のものだけを順に返す（形の違う項目は飛ばす）。"""
    if not isinstance(covers, list):
        return ()
    return tuple(
        Wait(c["reason"], c["key"])
        for c in covers
        if isinstance(c, dict) and c.get("reason") in (PHASE_WAIT, APPROVAL_WAIT) and isinstance(c.get("key"), str)
    )


def _child_of(child: Any) -> Optional[tuple[int, Optional[int]]]:
    """`standby_left` の `child`（ラッパーの `pid` と子の `child_pid`）。読めなければ None。"""
    if not isinstance(child, dict) or not isinstance(child.get("pid"), int):
        return None
    grand = child.get("child_pid")
    return child["pid"], grand if isinstance(grand, int) else None


def _mark_text(body: dict, key: str) -> str:
    """`body` の文字列の値。無い・文字列でないときは空の文字列。"""
    value = body.get(key)
    return value if isinstance(value, str) else ""


# 待機の覆いの事象（#5151）。`fold_plan` が畳み込みの間だけ持つ辞書へ直に書く（事象ごとに `standby_marks` を写さない）
_STANDBY_KINDS = frozenset({"standby_left", "standby_returned"})


def _fold_standby(marks: dict[tuple[str, str, str], StandbyMark], ev: model.Event) -> None:
    """`standby_left`・`standby_returned`（#5151）。載せた待ちのキーごとに、`marks` の最後の記録を置き換える。
    同じキーに続く `standby_left` は 1 つになる。`marks` は呼び手（`fold_plan`）が畳み込みの間だけ持つ辞書である。"""
    d = ev.draft
    body = d.payload if isinstance(d.payload, dict) else {}
    lane = str(body["lane"]) if "lane" in body else d.row_key
    covers = _wait_covers(body.get("covers"))
    kind = d.kind.removeprefix("standby_")
    if kind != MARK_LEFT and body.get("cause") in ("partial", "spent", "vanished"):
        kind = f"{kind}-{body['cause']}"
    mark = StandbyMark(kind, _mark_text(body, "act"), _mark_text(body, "row"), ev.seq, ev.at, covers, _child_of(body.get("child")))
    for w in covers:
        marks[(lane, w.reason, w.key)] = mark


def _fold_tried(tries: dict[tuple[str, str], tuple[int, str, Optional[str]]], ev: model.Event) -> None:
    """`standby_tried`（#5151）。レーンと予約の手のキーごとに、最後の記録（事象の番号・`outcome`・`attempt`）へ置き換える。"""
    d = ev.draft
    body = d.payload if isinstance(d.payload, dict) else {}
    lane = str(body["lane"]) if "lane" in body else d.row_key
    attempt = body.get("attempt")
    tries[(lane, _mark_text(body, "act"))] = (ev.seq, _mark_text(body, "outcome"), attempt if isinstance(attempt, str) else None)


_PLAN_FOLDS: dict[str, Callable[[PlanView, model.Event], PlanView]] = {
    "lane_added": _fold_lane,
    LANE_CHANGED: _fold_lane,
    TOUCHES_FOUND: _fold_touches,
    TOUCHES_RETRY: _fold_retry,
    TOUCHES_COMPARED: _fold_compared,
    "plan_completed": _fold_completed,
    "request_opened": _fold_opened,
    "touches_released": _fold_released,
    "touches_restored": _fold_released,
    # 行だけを拾う。パターンは畳み込みの終わりに最後の一覧から 1 回だけ作る（`fold_plan`）
    MERGE_FILES_SET: lambda view, ev: apply_merge_files(view, ev.draft.payload, ev.seq),
    ORDER_KEPT: _fold_order_kept,
    ORDER_CHECKED: _fold_order_checked,
    "lane_decided": lambda view, ev: replace(view, decided=(*view.decided, {"lane": ev.draft.row_key, **ev.draft.payload})),
    "release_assembly_started": lambda view, ev: replace(view, assemblies=(*view.assemblies, dict(ev.draft.payload))),
    "release_dispatched": _fold_dispatched,
    "request_closed": lambda view, ev: _fold_closed(view, ev.draft),
    "request_answered": lambda view, ev: _with_request(view, ev.draft.row_key, answer=dict(ev.draft.payload)),
    "answer_delivered": lambda view, ev: _with_request(view, ev.draft.row_key, delivered=ev.draft.payload["via"], delivered_seq=ev.seq),
    "release_recorded": lambda view, ev: _with_request(view, ev.draft.row_key, release=dict(ev.draft.payload)),
}
"""計画の事象の種類から、それを畳み込む関数への表。表に無い種類は計画を変えない。"""


def _fold_plan_event(view: PlanView, ev: model.Event) -> PlanView:
    fold = _PLAN_FOLDS.get(ev.draft.kind)
    return view if fold is None else fold(view, ev)


def fold_plan(machine_id: str, events: list[model.Event], repo: Optional[str] = None) -> PlanView:
    """計画のステートマシンの事象から、レーンの配列・規則・リクエスト・計画の状態を求める。`repo` は計画のリポジトリ。"""
    created = [e for e in events if e.draft.kind == "created" and e.draft.row_key == PLAN_ROW]
    if not created:
        raise model.Refused(f"計画のステートマシン {machine_id} に計画の行が無い")
    state = model.table_state("plan", events)
    view = _plan_base(machine_id, created[0].draft.payload, state, repo)
    marks: dict[tuple[str, str, str], StandbyMark] = {}
    tries: dict[tuple[str, str], tuple[int, str, Optional[str]]] = {}
    for ev in events:
        if ev.draft.kind in _STANDBY_KINDS:
            _fold_standby(marks, ev)
        elif ev.draft.kind == "standby_tried":
            _fold_tried(tries, ev)
        else:
            view = _fold_plan_event(view, ev)
        view = _note_input(view, ev)
    return replace(
        view, merge_files=build_merge_files(view.merge_files.lines), idle=fold_idle(events), standby_marks=marks, standby_tries=tries
    )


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
    if d.kind == ROW_ADDED:
        # 作業から作った行だけが作業の名前と触る場所を持つ（欄の無い事象は None として読む。#4550）
        touches = d.payload.get("touches")
        seed = {"work": d.payload.get("work"), "touches": None if touches is None else tuple(touches)}
        return LaneRow(d.row_key, dict(d.payload["input"]), PENDING, reason=d.reason, added_seq=ev.seq, **seed)
    if row is None:
        return None
    if d.kind == "row_answered":
        answer = d.payload.get("answer") if isinstance(d.payload, dict) else None
        key = answer.get("request") if isinstance(answer, dict) else None
        unreceived = (*row.unreceived, key if isinstance(key, str) else None)
        return replace(row, answered_seq=ev.seq, answered_at=ev.at, unreceived=unreceived)
    if d.kind == "row_resumed":
        return _apply_resumed(row, ev)
    if d.kind == ROW_ENTERED:
        return _apply_entered(row, ev)
    if d.kind == ROW_HELD:
        return _apply_held(row, ev)
    if d.kind == ROW_DRIFT_REVIEWED:
        return replace(row, drift_reviewed=True)
    if d.kind == "row_recovery_requested":
        return replace(row, recovery_seq=ev.seq)
    sprint = d.payload.get("sprint_id") if d.payload else None
    if d.state is None:
        return row
    gated = bool(d.payload.get("gated")) if d.kind == "row_started" and d.payload else row.gated
    return replace(
        _stamped_by_state(row, ev), state=d.state, sprint_id=sprint if sprint is not None else row.sprint_id, reason=d.reason, gated=gated
    )


def _apply_resumed(row: LaneRow, ev: model.Event) -> LaneRow:
    """`row_resumed`: 再開の番号。`act` があれば（手のキー, 受け取った承認のキー）を足し、受け取っていない回答から `answered` の
    キーだけを外す。無ければ行全体の再開の番号も進め、受け取っていない回答をすべて外す（#5151）。"""
    payload = ev.draft.payload if isinstance(ev.draft.payload, dict) else {}
    row = replace(row, resumed_seq=ev.seq)
    if not isinstance(payload.get("act"), str):
        return replace(row, resumed_whole_seq=ev.seq, unreceived=())
    answered = payload.get("answered")
    keys = tuple(str(k) for k in answered) if isinstance(answered, list) else ()
    left = tuple(k for k in row.unreceived if k is None or k not in keys)
    return replace(row, resumed_acts=(*row.resumed_acts, (payload["act"], keys)), unreceived=left)


def _apply_entered(row: LaneRow, ev: model.Event) -> LaneRow:
    """`row_entered`: 入った工程と仕様のパス。実装の工程なら実装の開始も当てる。"""
    d = ev.draft
    phase, paths = d.payload["phase"], d.payload.get("paths")
    spec = tuple(paths) if paths is not None else row.spec_paths
    row = replace(row, phase=phase, entered_seq=ev.seq, entered={**row.entered, phase: ev.seq}, spec_paths=spec)
    return _implementing(row, ev.seq, d.payload) if phase == definition.implementation_phase() else row


def _apply_held(row: LaneRow, ev: model.Event) -> LaneRow:
    """`row_held`: 待ちの番号・時刻・中身。待ちの基点は最初に得た値を保つ。"""
    d = ev.draft
    paths = d.payload.get("paths")
    held = (tuple(d.payload["phase"]), None if paths is None else tuple(paths))
    base = row.hold_base if row.hold_base is not None or "base_sha" not in d.payload else (d.payload["ref"], d.payload["base_sha"])
    return replace(row, held_seq=ev.seq, held_at=ev.at, held=dict(d.payload), held_phase=held[0], held_paths=held[1], hold_base=base)


def _stamped_by_state(row: LaneRow, ev: model.Event) -> LaneRow:
    """状態を変える事象の、開始の番号と時刻・終わりの時刻（#4295）。"""
    if ev.draft.kind == "row_started":
        row = replace(row, started_seq=ev.seq, started_at=ev.at)
    if ev.draft.state in DONE_STATES:
        return replace(row, ended_at=ev.at)
    return replace(row, ended_at=None) if ev.draft.state == RUNNING else row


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
        if d.kind in (ROW_ADDED, ROW_MOVED):
            order = _placed(order, d.row_key, d.payload.get("index"))
        got = _row_from(rows, ev)
        if got is not None:
            rows[d.row_key] = got
    return [rows[k] for k in order]
