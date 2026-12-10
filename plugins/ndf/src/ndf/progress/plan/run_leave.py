"""待機を出る手の耐久ステップ（`leave_standby`。#5151）。

予約（`standby_left`）・返送か続きの起動・受領の記録・予約の戻し（`standby_returned`）と、引き継いだ予約の確認までを持つ。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ndf.core import durable
from ndf.progress import lane, model
from ndf.progress import plan as table
from ndf.progress.lane import launch, machine, waits
from ndf.progress.lane.types import APPROVAL_WAIT, Wait
from ndf.progress.plan import deliver as delivery
from ndf.progress.plan import leave_probe, release_shared, run_decide, run_seat, run_state
from ndf.progress.plan.run_decide import Leave

_conn = release_shared.plan_conn
REPORT_ACTOR = model.WORKFLOW_ACTOR


def _tupled(value: Any) -> Any:
    """JSON を通ってリストになった組（入れ子も）を組へ戻す。"""
    return tuple(_tupled(v) for v in value) if isinstance(value, list) else value


def _leave_of(doc: Mapping[str, Any]) -> Leave:
    """耐久の記録に残した `Leave` の項目の辞書（JSON を通ると組がリストになる）から `Leave` を作る。"""
    return Leave(**{k: _tupled(v) for k, v in doc.items()})


def _write_tried(conn: Any, plan_id: str, act: Leave, outcome: str, attempt: str | None = None) -> int:
    """予約の手が結果を確かめる試行を打った記録（`standby_tried`）を書き、その事象の番号を返す。"""
    body = {"lane": act.lane, "row": act.row, "act": act.key, "outcome": outcome, **({"attempt": attempt} if attempt else {})}
    return table._append(conn, plan_id, [model.EventDraft("standby_tried", REPORT_ACTOR, act.lane, payload=body)])[-1]


def _covers_doc(covers: Sequence[tuple[str, str]]) -> list[dict[str, str]]:
    return [{"reason": reason, "key": key} for reason, key in covers]


def _reserve(conn: Any, plan_id: str, act: Leave, wrapper: str) -> bool:
    """空きを予約する（`standby_left`）。計画を読み直し、動いていて、覆う待ちがすべて解けたまま覆われていなければ書いて真。
    `child` には、同じ排他の中で読んだラッパーの状態の `pid` と `child_pid` を載せる。"""
    lane.lock_plan(conn, plan_id)
    view, rows = lane.read_view(conn, plan_id)
    if view.state != run_decide.RUNNING:
        return False
    got = waits.standby_of(view, rows, act.lane)
    if any(Wait(reason, key) not in got.released for reason, key in act.covers):
        return False
    held = leave_probe.installed().child(wrapper)
    body: dict[str, Any] = {"lane": act.lane, "row": act.row, "act": act.key, "covers": _covers_doc(act.covers)}
    body["child"] = None if held is None else {"pid": held[0], "child_pid": held[1]}
    table._append(conn, plan_id, [model.EventDraft("standby_left", REPORT_ACTOR, act.lane, payload=body)])
    return True


def _unreceived(view: lane.PlanView, rows: Mapping[str, list[lane.LaneRow]], act: Leave) -> list[tuple[str, str]]:
    """予約 `act` が覆い、まだ受領の記録が無い（予約のままの）待ちの（理由, キー）。"""
    row = next((r for r in rows[act.lane] if r.key == act.row), None)
    out = []
    for reason, key in act.covers:
        mark = view.standby_marks.get((act.lane, reason, key))
        if (
            mark is not None
            and mark.kind == "left"
            and mark.act == act.key
            and (row is None or not waits.wait_received(view, row, mark, Wait(reason, key)))
        ):
            out.append((reason, key))
    return out


def _return_reservation(conn: Any, plan_id: str, act: Leave, cause: str) -> bool:
    """予約のうち受領の記録が無い待ちだけを戻す（`standby_returned`）。計画が止まっているか、どれも戻すものが無ければ書かずに偽。
    `cause` は一部受領なら `partial`、試行が尽きたか `final` の失敗なら `spent`。"""
    lane.lock_plan(conn, plan_id)
    view, rows = lane.read_view(conn, plan_id)
    back = _unreceived(view, rows, act) if view.state in run_decide.WATCHED_STATES else []
    if not back:
        return False
    body = {"lane": act.lane, "row": act.row, "act": act.key, "covers": _covers_doc(back), "cause": cause}
    table._append(conn, plan_id, [model.EventDraft("standby_returned", REPORT_ACTOR, act.lane, payload=body)])
    return True


def _launch_input(view: lane.PlanView, rows: Mapping[str, list[lane.LaneRow]], act: Leave) -> str:
    """続きの起動の最初の入力。承認を覆うなら覆った回答を並べた `leave_line`、フェーズの待ちだけなら待ちの解けた後の起動と同じ入力に
    `row resumed --act <予約の手のキー>` を付ける。"""
    row = next(r for r in rows[act.lane] if r.key == act.row)
    loop = launch.loop_of(act.lane, row)
    takeover = row.recovery_seq > 0
    requests = [view.requests[k] for k in act.requests if k in view.requests]
    if requests:
        return delivery.leave_line(view.name, requests, row, loop, act.key, takeover)
    return launch.prompt(view.name, act.lane, launch.resume_commands(act.sprint, loop, takeover, act.key))


def _send_leave(
    spec: dict[str, Any], act: Leave, counted: tuple[tuple[str, ...], tuple[str, ...]], launch_only: bool = False
) -> dict[str, Any]:
    """`act.route` に従って、返送か続きの起動を 1 回打つ。`counted` は呼んだ排他の中で数えた（`held`, `standby`）。

    返送（`deliver`）は `ndf relay answer --require-cache`。入れば受領として `answer_delivered` を書く。確定して入らなければ続きの起動へ、
    未確定（`pending`）なら取り下げてから決める（取り下げられなければ予約を残して待つ）。続きの起動の成功は受領の証拠にしない。
    起動を頼む前に `standby_tried`（`launching`）を書き、その番号を `tried` に載せる。結果の `sent` は返送か起動を打ったか。"""
    plan_id = spec["plan_id"]
    wrapper = launch.wrapper_name(spec["repo"], spec["plan"], act.lane)
    with _conn(spec) as conn:
        view, rows = lane.read_view(conn, plan_id)
        first = _launch_input(view, rows, act)
        row = next(r for r in rows[act.lane] if r.key == act.row)
        asked = view.requests.get(act.requests[0]) if act.requests else None
        seat = run_seat.seat_of(view, act.lane, act.row)
    if act.route == "deliver" and not launch_only and asked is not None:
        loop = launch.loop_of(act.lane, row)
        line = delivery.answer_line(spec["plan"], asked, row, loop, row.recovery_seq > 0, act.key)
        sent = delivery.to_wrapper(wrapper, str(asked.body["tool_use_id"]), line, require_cache=True)
        if sent["ok"]:
            with _conn(spec) as conn:
                delivery.record_delivered(conn, plan_id, asked.key, delivery.VIA_SCREEN)
            return {"ok": True, "sent": True, "via": delivery.VIA_SCREEN, "received": [asked.key], "detail": str(sent["detail"])}
        if sent.get("pending"):
            held_on = _pending_try(spec, act, wrapper, asked, sent.get("attempt"))
            if held_on is not None:
                return held_on
        elif not sent.get("settled"):
            return {"ok": False, "sent": True, "detail": str(sent["detail"])}
    with _conn(spec) as conn:
        tried = _write_tried(conn, plan_id, act, "launching")
    chosen = launch.installed_entry(Path(spec["cwd"]))

    def go(held: tuple[str, ...] = (), standby: tuple[str, ...] = (), *, seated: bool = False) -> dict[str, Any]:
        seat_args = launch.Seat(seat, seated, held, chosen, standby)
        return launch.replace(spec["repo"], spec["plan"], act.lane, Path(spec["cwd"]), first, seat_args)

    got = go(*counted, seated=True)
    if got.get("no_seat"):
        got = run_seat.retry_without_seat(machine.PlanLanes("", ()), wrapper, machine.indexed_place(spec), False, go, counted)
    return {**got, "sent": True, run_state.LAUNCHED: bool(got.get("ok")), "tried": tried}


def _pending_try(spec: dict[str, Any], act: Leave, wrapper: str, asked: lane.Request, attempt: Any) -> dict[str, Any] | None:
    """返送が未確定（`pending`）だった試行を記録して取り下げる。取り下げられれば None（続きの起動へ進む）、取り下げられなければ
    予約を残す待ち（`in-flight`）の結果を返す。ラッパーが要求を取った・結果がある・確かめられないときに起動すると、後から回答が
    入った会話を置き換えるおそれがある。"""
    with _conn(spec) as conn:
        _write_tried(conn, spec["plan_id"], act, "pending", str(attempt) if attempt else None)
    if attempt and delivery.withdraw_attempt(wrapper, str(asked.body["tool_use_id"]), str(attempt)) == delivery.WITHDRAWN:
        return None
    return {"ok": False, "sent": True, "waiting": {"reason": IN_FLIGHT}, "detail": "返送の結果が未確定なので、次の読み直しで確かめる"}


IN_FLIGHT = "in-flight"


def _mark_of(view: lane.PlanView, act: Leave) -> Any:
    """予約 `act` の（覆いのどれかの）`standby_left` の記録。見つからなければ None。"""
    found = [view.standby_marks.get((act.lane, reason, key)) for reason, key in act.covers]
    return max((m for m in found if m is not None and m.kind == "left" and m.act == act.key), key=lambda m: m.seq, default=None)


def _check_inherited(spec: dict[str, Any], act: Leave) -> tuple[str, int | None]:
    """引き継いだ予約を、受領の記録・ラッパーとハブの処理中の要求・予約の後の `standby_tried` に突き合わせて確かめる（#5151）。

    返す語は `done`（すべて受領）・`partial`（一部だけ受領）・`in-flight`（処理中）・`fresh`（予約の後に打った試行が無い）・
    `continue`（前の試行の返送が入らないと確定したので続きの起動だけ）・`retry`（受領が無いまま終わった試行。2 つ目の値がその
    `standby_tried` の番号）・`stale`（予約が無くなった）。受領したキーには `answer_delivered`（経路 `reconcile`）を補う。
    続きの起動が成功しただけのキーは受領に数えない。予約の後かは計画の事象の番号で決める。"""
    plan_id, wrapper = spec["plan_id"], launch.wrapper_name(spec["repo"], spec["plan"], act.lane)
    with _conn(spec) as conn:
        view, rows = lane.read_view(conn, plan_id)
    mark, row = _mark_of(view, act), next((r for r in rows[act.lane] if r.key == act.row), None)
    if mark is None or row is None:
        return "stale", None
    got = _received_keys(spec, view, row, act, mark, wrapper)
    if len(got) == len(act.covers):
        return "done", None
    if _in_flight(view, act, mark, wrapper):
        return IN_FLIGHT, None
    if got:
        return "partial", None
    tried = view.standby_tries.get((act.lane, act.key))
    if tried is None or tried[0] < mark.seq:
        return "fresh", None
    seq, outcome, attempt = tried
    if outcome != "pending":
        return "retry", seq
    return _settled_try(view, act, wrapper, attempt)


def _received_keys(
    spec: dict[str, Any], view: lane.PlanView, row: lane.LaneRow, act: Leave, mark: Any, wrapper: str
) -> list[tuple[str, str]]:
    """予約が覆った待ちのうち受領したもの。承認は回答の結果が `entered` でも受領で、`answer_delivered` を補う。"""
    out, record = [], []
    for reason, key in act.covers:
        request = view.requests.get(key) if reason == APPROVAL_WAIT else None
        if waits.wait_received(view, row, mark, Wait(reason, key)):
            out.append((reason, key))
        elif (
            request is not None
            and request.body.get("tool_use_id")
            and leave_probe.installed().entered(wrapper, str(request.body["tool_use_id"]))
        ):
            out.append((reason, key))
            record.append(key)
    if record:
        with _conn(spec) as conn:
            for key in record:
                delivery.record_delivered(conn, spec["plan_id"], key, VIA_RECONCILE)
    return out


VIA_RECONCILE = "reconcile"


def _in_flight(view: lane.PlanView, act: Leave, mark: Any, wrapper: str) -> bool:
    """処理中か: 生きているラッパーに回答の要求がある・ハブに未処理の要求がある・予約の後に起動した子が生きている。
    予約と同じ（`pid`, `child_pid`）の子は予約より前からいる子で、数えない。"""
    if leave_probe.installed().hub_pending(wrapper):
        return True
    if not leave_probe.installed().alive(wrapper):
        return False
    if leave_probe.installed().answer_request(wrapper) is not None:
        return True
    now = leave_probe.installed().child(wrapper)
    return now is not None and now != mark.child


def _settled_try(view: lane.PlanView, act: Leave, wrapper: str, attempt: str | None) -> tuple[str, int | None]:
    """返送が未確定（`pending`）だった試行の続き。結果が入らないと確定していれば `continue`。結果が無くラッパーが終わっていれば、
    残った要求を取り下げてから `continue`（取り下げられなければ `in-flight`）。ラッパーが動いている間は `in-flight`。"""
    asked = view.requests.get(act.requests[0]) if act.requests else None
    tool_use = str(asked.body.get("tool_use_id")) if asked is not None else ""
    outcome = leave_probe.installed().attempt_result(wrapper, tool_use, attempt) if attempt else None
    if outcome is not None:
        return "continue", None
    if leave_probe.installed().alive(wrapper):
        return IN_FLIGHT, None
    left = leave_probe.installed().answer_request(wrapper)
    if attempt and left is not None and left.get("attempt") == attempt:
        if delivery.withdraw_attempt(wrapper, tool_use, attempt) == "busy":
            return IN_FLIGHT, None
    return "continue", None


@durable.step
def leave_standby(spec: dict[str, Any], leave: dict[str, Any]) -> dict[str, Any]:
    """待機を出る手を打つ耐久ステップ（#5151）。`leave` は `Leave` の項目の辞書。

    予約が無ければ `admitted(starts=False)` の中で `_reserve` して `_send_leave` を打つ。引き継いだ予約（`reserved`）は、先に
    排他の外で `_check_inherited` し、打つなら起動の許可を取り直さず `recounted` の中で `_send_leave` を打つ。残りの試行を使い切る失敗・一部だけの
    受領では、受領していないキーだけを `standby_returned` で戻す。結果の `sent` は返送か起動を打ったか。"""
    act = _leave_of(leave)
    plan_id = spec["plan_id"]
    with _conn(spec) as conn:
        view, rows = lane.read_view(conn, plan_id)
        own = machine.lanes_of(view, rows)
    wrapper = launch.wrapper_name(spec["repo"], spec["plan"], act.lane)
    where = machine.indexed_place(spec)
    extra: dict[str, Any] = {}
    left, launch_only = act.left, False
    if act.reserved is not None:
        verdict, number = _check_inherited(spec, act)
        if verdict in ("done", "stale"):
            return {"ok": True, "sent": False, "stale": verdict == "stale", "detail": "予約はすべて受領済みか、もう無い"}
        if verdict == IN_FLIGHT:
            return {"ok": False, "sent": False, "waiting": {"reason": IN_FLIGHT}, "detail": "返送か起動した子の結果を待つ"}
        if verdict == "partial":
            with _conn(spec) as conn:
                _return_reservation(conn, plan_id, act, "partial")
            return {"ok": True, "sent": False, "partial": True, "detail": "一部だけ受領したので、受領していない待ちを戻した"}
        if verdict == "retry" and number != act.counted:
            left, extra = left - 1, {"unreceived": number}
        if left <= 0:
            with _conn(spec) as conn:
                _return_reservation(conn, plan_id, act, "spent")
            return {"ok": False, "sent": False, "detail": "試行を使い切ったので予約を戻した", **extra}
        launch_only = verdict == "continue"

    def send(held: tuple[str, ...], standby: tuple[str, ...]) -> dict[str, Any]:
        if act.reserved is None:
            with _conn(spec) as conn:
                if not _reserve(conn, plan_id, act, wrapper):
                    return {"ok": False, "sent": False, "stale": True, "detail": "待ちが解けたままでなくなったので予約しない"}
        return _send_leave(spec, act, (held, standby), launch_only)

    if act.reserved is None:
        got = machine.admitted(own, wrapper, launch.wrappers, send, where, starts=False)
    else:
        got = machine.recounted(own, wrapper, launch.wrappers, send)
    got = {"sent": False, **extra, **got} if got.get("waiting") else {**extra, **got}
    if not got.get("ok") and not got.get("waiting") and not got.get("stale") and (got.get("final") or left <= 1):
        with _conn(spec) as conn:
            _return_reservation(conn, plan_id, act, "spent")
    return got
