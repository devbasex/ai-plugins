"""計画の状態の表示（`ndf lanes status`）と、表示が読む集計（#3097）。

計画のステートマシンへは書かず、読んだ計画とレーンのステートマシンから結果 JSON を作るだけである。名前はパッケージ
`ndf.progress.plan` からも読める。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

import sqlalchemy as sa

from ndf import cli as top
from ndf.contracts import limits, named_cap, result
from ndf.progress import lane, model
from ndf.progress.lane import launch, liveness, machine

# 結果 JSON の tool の名前（サブコマンドのモジュール `cli` の名前から引く）。`ndf.cli` を `cli` の名で束ねると、
# 副モジュール `ndf.progress.plan.cli` を読む前の `from ndf.progress.plan import cli` が `ndf.cli` を返す
TOOL = top.tool_of("ndf.progress.plan.cli")
# 回答が載ってから conductor が next を打たないまま、止まりとして知らせるまでの秒の方針（contracts/limits/）
ANSWER_NEXT = "parallel-run.answer-next"
# まとめたリリースの回答
RELEASED, REJECTED = "released", "rejected"
RELEASE_RESULTS = (RELEASED, REJECTED)


def release_counts(view: lane.PlanView) -> dict[str, int]:
    """まとめたリリースの回答の数（リクエストごと。released・rejected）。"""
    got = [r.release["result"] for r in view.requests.values() if r.release]
    return {k: got.count(k) for k in RELEASE_RESULTS}


def closed_requests(view: lane.PlanView) -> list[dict[str, Any]]:
    """閉じたリクエストと回答（#3128）。レーンはまとめたリリースの回答（バージョン・リリース記録の PR）をここから読み、自分で探さない。

    `closed` は閉じた理由、`release` はまとめたリリースの回答（採らずに閉じたリクエストは None）。
    """
    return [
        {"request": r.key, "lane": r.lane, "kind": r.body.get("kind"), "closed": r.closed, "release": r.release}
        for r in view.requests.values()
        if r.closed is not None
    ]


def answer_next_grace() -> float:
    """回答が載ってから止まりとして知らせるまでの秒。"""
    return limits.seconds(ANSWER_NEXT)


def _held_item(view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], name: str, row: lane.LaneRow) -> dict[str, Any]:
    """待ちの行の `held`: 待ったフェーズ・フェーズごとの待つ先（読むときの最新の計画で求め直す）・工程・待ち始めた時刻（#4050）。"""
    held = row.held if row.held is not None else {}
    return {
        "phase": list(row.held_phase),
        "waiting": lane.held_waits(view, rows, name, row),
        "stage": held.get("stage"),
        "since": row.held_at.isoformat() if row.held_at else None,
    }


def _row_item(row: lane.LaneRow, now: datetime, held: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """行の表示。`held` は待ちの行（`LaneRow.holding`）だけが持つ待ちの項目（`_held_item`）。"""
    item = {
        "row": row.key,
        "state": row.state,
        "label": model.label(row.state),
        "input": row.input,
        "sprint_id": row.sprint_id,
    }
    if row.work is not None:
        item["work"] = row.work
    item["phase"] = lane.phase_of(row)
    if held is not None:
        item["held"] = held
    if row.awaiting_next:
        item["awaiting_next"] = {
            "since": row.answered_at.isoformat() if row.answered_at else None,
            "stalled": row.stalled(now, answer_next_grace()),
            "actor": "conductor",
            "next": result.command("progress", "next", row.sprint_id) if row.sprint_id else None,
        }
    return item


def machine_waits(
    view: lane.PlanView,
    rows: dict[str, list[lane.LaneRow]],
    listed: Any,
    free: bool,
    own: Optional[machine.PlanLanes] = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """起動できる行を持つのに起動を待つレーン（レーン → 待ちの理由と数）と、マシンの集計（#2999・#3989 の決定 5）。

    `listed` はラッパーの一覧（読めなければ None）、`free` はマシンの起動の排他を今取れたか。ほかの計画のステートマシンは、
    起動できるレーンがあるときだけ 1 回読み、集計とレーンごとの判定が同じ読み取りを使う。上限を読めなければ待ちを載せず、
    集計の `cap` を null・`error` に文を載せる（`status` を止めない）。

    集計の `lanes` は待機レーンを除いた稼働中の数、`standby` は待機レーンの数、`total` は残りうる数（`machine.count` の `Count` を
    そのまま載せ、数え直さない）。起動できるレーンは行を始めるので、残りうる数の上限（`machine-total`）も当てる。倍率を読めなければ
    上限と同じく待ちを載せず `error` に文を載せる（#5151）。`own` は呼び手が `machine.lanes_of` で読んだ自分の計画のレーンで、
    行の表示と同じ待機の判定を使うために渡す（無ければここで読む）。
    """
    wakeable = lane.wakeable_lanes(view, rows)
    own = own if own is not None else machine.lanes_of(view, rows)
    table = listed if listed is not None else {}
    # ほかの計画を読むのは、起動できるレーンがあり、一覧を読めたときだけ（読まなければ集計は自分の計画と一覧で数える）
    others = bool(wakeable) and listed is not None
    found = machine.machine_plans(own, table) if others else [own]
    total = machine.count(found, table, "")
    summary: dict[str, Any] = {
        "lanes": total.total,
        "standby": len(total.standby),
        "total": total.alive,
        "cap": None,
        "unreadable": list(total.unreadable),
        "others": others,
    }
    try:
        limit = machine.cap()
        total_limit = machine.total_cap(limit)
    except (named_cap.NamedCapError, limits.LimitsError) as exc:
        return {}, {**summary, "error": str(exc)}
    summary = {**summary, "cap": limit, "error": None}
    if not free:
        return {name: machine.waiting(machine.LOCK, None, None)["waiting"] for name, _ in wakeable}, summary
    out = {}
    for name, _ in wakeable:
        got = machine.count(found, table, launch.wrapper_name(str(view.repo), view.name, name))
        held = machine.over_cap(got, limit, listed is not None, total_limit)
        if held is not None:
            out[name] = held["waiting"]
    return out, summary


def _kept_after(spec: lane.LaneSpec) -> dict[str, Any]:
    """既定の順序が足した `after` のうち、外さなかった理由のある組（`kept_after`）。無ければ項目を載せない（#5298）。"""
    kept = [{"ref": p.ref, "row": p.row, "reason": p.kept} for p in spec.default_after if p.kept is not None]
    return {"kept_after": kept} if kept else {}


def _standby_items(view: lane.PlanView, own: machine.PlanLanes) -> dict[str, list[dict[str, str]]]:
    """待機レーン（レーン → 覆われていない待ちの理由とキー。#5151）。数える側と同じ `machine.lanes_of` の 1 回の判定の結果
    （`PlanLanes.waits`）から作り、待機を判定し直さない。"""
    found = dict(own.waits)
    return {
        name: [{"reason": reason, "key": key} for reason, key in found[wrapper]]
        for name in view.lanes
        if (wrapper := launch.view_wrapper(view, name)) in found
    }


def _lane_items(view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], now: datetime, own: machine.PlanLanes) -> list[dict[str, Any]]:
    """レーンごとの表示の基本の項目（生死とマシンの上限の待ちは呼び手が足す）。

    `goal` はスプリント実行計画を指すレーンだけに載せる。従来形式の計画で空の欄を毎回返さないため。`standby` は待機レーンだけに載せる。
    `own` は `machine.lanes_of` で読んだ自分の計画のレーン（集計と同じ判定）。
    """
    standby = _standby_items(view, own)
    return [
        {
            "lane": name,
            "state": lane.lane_state(view, rows, name),
            "touches": list(spec.touches),
            **({"goal": spec.goal} if spec.goal is not None else {}),
            "after": list(spec.after),
            **_kept_after(spec),
            **({"standby": standby[name]} if name in standby else {}),
            "rows": [_row_item(r, now, _held_item(view, rows, name, r) if r.holding else None) for r in rows[name]],
        }
        for name, spec in view.lanes.items()
    ]


def _stall_warnings(items: list[dict[str, Any]], verdicts: dict[str, Any]) -> list[str]:
    """止まりの警告（回答の後に next を打たない行 → 生死の判定で止まったレーンの順）。"""
    stalls = [
        f"レーン {i['lane']} の行 {r['row']}: 回答が載った後に conductor が next を打っていない（{r['awaiting_next']['since']} から）"
        for i in items
        for r in i["rows"]
        if "awaiting_next" in r and r["awaiting_next"]["stalled"]
    ]
    stalls += [f"レーン {name} の行 {v.row}: {v.reason}" for name, v in verdicts.items() if v.stall]
    return stalls


def _open_request_item(request: lane.Request) -> dict[str, Any]:
    """開いたリクエストの表示。回答と渡し方は、記録のあるリクエストだけに載せる。"""
    item = {"request": request.key, "lane": request.lane, "reason": request.reason}
    recorded = {"answer": request.answer, "delivered": request.delivered}
    return {**item, **{k: v for k, v in recorded.items() if v is not None}}


def _plan_metrics(
    pid: str, view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], stalls: list[str], machine_sum: Optional[dict[str, Any]] = None
) -> dict[str, Any]:
    """計画全体の集計（結果 JSON の metrics）。`machine_sum` はマシンの稼働中の数と上限（生死を読んだときだけ）。"""
    body = {
        "plan_id": pid,
        "plan": view.name,
        "state": view.state,
        "wakeable": [list(w) for w in lane.wakeable_lanes(view, rows)],
        "open_requests": [_open_request_item(r) for r in view.open_requests()],
        "closed_requests": closed_requests(view),
        "decided": list(view.decided),
        "complete": lane.plan_complete(view, rows),
        "stalled": len(stalls),
        "releases": release_counts(view),
        **({lane.UNVERIFIED: list(view.unverified)} if view.unverified else {}),
        # 重なってもマージで解くファイルの一覧の設定が使えない理由（空の一覧として扱っている。#5298）
        **({"merge_files_invalid": view.merge_files_invalid} if view.merge_files_invalid is not None else {}),
    }
    if machine_sum is not None:
        body["machine"] = machine_sum
    return body


def status(conn: sa.Connection, pid: str, now: datetime, probes: Optional[liveness.Probes] = None) -> dict[str, Any]:
    """計画の状態を、計画のステートマシンとレーンのステートマシンの 2 つから作る（受け入れ条件 4）。閉じたリクエストの回答も載せる（#3128）。

    `probes` があれば、実行中の行を持つレーンの生死（`liveness`）を載せ、止まり（`stalled`・`ended`・`idle_conductor`）を `warnings` に
    足す。承認ゲートや質問の回答を待つ行は正常な待ちで、止まりにしない。起動できるのに待つレーンには
    `machine_wait`（理由・数えた稼働中の数・上限）を、集計には `machine`（マシンの稼働中の数・上限）を載せる（#2999・#3989）。

    生死の材料は同じステートマシンの DB を開くサブコマンドを打つので、`probes` を渡すのはトランザクションの外で読む
    `status_of` を使う呼び手だけにする（CLI はステートマシンを読んでトランザクションを閉じてから `status_of` を呼ぶ）。
    """
    view, rows = lane.read_view(conn, pid)
    return status_of(pid, view, rows, now, probes)


def status_of(
    pid: str,
    view: lane.PlanView,
    rows: dict[str, list[lane.LaneRow]],
    now: datetime,
    probes: Optional[liveness.Probes] = None,
) -> dict[str, Any]:
    """読んだ計画とレーンのステートマシンから状態を作る（`status` の本体。生死とマシンの上限は `probes` で観測する）。"""
    verdicts = liveness.judge_lanes(rows, probes) if probes is not None else {}
    # 自分の計画の待機の判定は 1 回だけ行い、集計と行の表示の両方がこの結果を使う
    own = machine.lanes_of(view, rows)
    found = machine_waits(view, rows, probes.wrappers(), machine.lock_free(), own) if probes is not None else ({}, None)
    waits, machine_sum = found
    items = _lane_items(view, rows, now, own)
    for item in items:
        name = item["lane"]
        if name in verdicts:
            item["liveness"] = verdicts[name].as_dict()
        if name in waits:
            item["machine_wait"] = waits[name]
    stalls = _stall_warnings(items, verdicts)
    metrics = _plan_metrics(pid, view, rows, stalls, machine_sum)
    summary = f"計画 {view.name} は{model.label(view.state)}（レーン {len(items)}・止まり {len(stalls)}）"
    return result.result(TOOL, result.OK, summary, items=items, metrics=metrics, warnings=stalls)
