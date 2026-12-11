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
from ndf.progress.plan.run_decide import PARTIAL, VANISHED, Leave

_conn = release_shared.plan_conn
REPORT_ACTOR = model.WORKFLOW_ACTOR


def _leave_of(doc: Mapping[str, Any]) -> Leave:
    """耐久の記録に残した `Leave` の項目の辞書（JSON を通ると組がリストになる）から `Leave` を作る。"""
    return Leave(**{k: run_decide.tupled(v) for k, v in doc.items()})


def _act_body(act: Leave) -> dict[str, Any]:
    """予約の手の記録（`standby_tried`・`standby_left`・`standby_returned`）に共通の `lane`・`row`・`act`。"""
    return {"lane": act.lane, "row": act.row, "act": act.key}


def _write_tried(conn: Any, plan_id: str, act: Leave, outcome: str, attempt: str | None = None) -> int:
    """予約の手が結果を確かめる試行を打った記録（`standby_tried`）を書き、その事象の番号を返す。"""
    body = {**_act_body(act), "outcome": outcome, **({"attempt": attempt} if attempt else {})}
    return table._append(conn, plan_id, [model.EventDraft("standby_tried", REPORT_ACTOR, act.lane, payload=body)])[-1]


def _covers_doc(covers: Sequence[tuple[str, str]]) -> list[dict[str, str]]:
    return [{"reason": reason, "key": key} for reason, key in covers]


def _running_row(rows: Mapping[str, list[lane.LaneRow]], act: Leave) -> lane.LaneRow | None:
    """予約 `act` の行が、レーンの実行中の行なら、その行。ほかは None。"""
    row = next((r for r in (rows[act.lane] if act.lane in rows else ()) if r.state == lane.RUNNING), None)
    return row if row is not None and row.key == act.row else None


def _reserve(conn: Any, plan_id: str, act: Leave, wrapper: str) -> bool:
    """空きを予約する（`standby_left`）。計画の排他の中で読み直し、計画が動いているか区切りで止めた状態（`WATCHED_STATES`）で、`act.row` がレーンの実行中の行で、レーンの
    覆われていない待ちのすべてが解け、その待ちの組が `act.covers` と一致するときだけ書いて真。写しを読んだ後に開いた未回答の承認や
    解けていない待ちがあれば、予約せずに偽（判断が読み直す）。`child` には、同じ排他の中で読んだラッパーの状態の `pid` と `child_pid` を載せる。"""
    lane.lock_plan(conn, plan_id)
    view, rows = lane.read_view(conn, plan_id)
    if view.state not in run_decide.WATCHED_STATES or _running_row(rows, act) is None:
        return False
    got = waits.standby_of(view, rows, act.lane)
    wanted = {Wait(reason, key) for reason, key in act.covers}
    if not got.waits or set(got.released) != set(got.waits) or set(got.waits) != wanted:
        return False
    now = leave_probe.installed().state(wrapper)
    held = None if now is None else now.child
    body: dict[str, Any] = {**_act_body(act), "covers": _covers_doc(act.covers)}
    body["child"] = None if held is None else {"pid": held[0], "child_pid": held[1]}
    table._append(conn, plan_id, [model.EventDraft("standby_left", REPORT_ACTOR, act.lane, payload=body)])
    return True


def _still_reserved(conn: Any, plan_id: str, act: Leave) -> tuple[lane.PlanView, dict[str, list[lane.LaneRow]]] | None:
    """返送か続きの起動の直前に、計画の排他の中で予約がまだ有効かを確かめる。計画が動いているか区切りで止めた状態で、`act.row` がレーンの実行中の行で、
    予約に受領していない待ちが残っていれば、読み直した計画と順番表。ほかは None（中止・取り下げ・受領の後に打たない）。

    予約の後に、覆われていない待ち（新しく開いた承認など）がレーンに増えていれば、予約は `_reserve` が断る形になっている。古い回答
    だけを載せて会話を置き換えないよう、同じ排他の中で予約を戻し（`standby_returned`、事由 `new_wait`）、None を返して判断に任せる。"""
    lane.lock_plan(conn, plan_id)
    view, rows = lane.read_view(conn, plan_id)
    if view.state not in run_decide.WATCHED_STATES or _running_row(rows, act) is None or not _unreceived(view, rows, act):
        return None
    if waits.standby_of(view, rows, act.lane).waits:
        _return_reservation(conn, plan_id, act, OPENED)
        return None
    return view, rows


# 予約の後に覆われていない待ちが開いたので予約を戻した事由（`standby_returned` の `cause`）
OPENED = "new_wait"


def _stale_reservation() -> dict[str, Any]:
    return {"ok": False, "sent": False, "stale": True, "detail": "計画が動いていないか、予約がもう有効でないので打たない"}


def _unreceived(view: lane.PlanView, rows: Mapping[str, list[lane.LaneRow]], act: Leave, resumed: bool = False) -> list[tuple[str, str]]:
    """予約 `act` が覆い、まだ受領の記録が無い（予約のままの）待ちの（理由, キー）。`resumed` なら、受領を予約の `act` を持つ
    `row_resumed` だけで判定する（画面へ渡しただけのキーも含める）。"""
    row = next((r for r in rows[act.lane] if r.key == act.row), None)
    received = waits.wait_resumed if resumed else lambda r, m, w: waits.wait_received(view, r, m, w)
    out = []
    for reason, key in act.covers:
        mark = view.standby_marks.get((act.lane, reason, key))
        if mark is not None and mark.kind == "left" and mark.act == act.key and (row is None or not received(row, mark, Wait(reason, key))):
            out.append((reason, key))
    return out


def _return_reservation(conn: Any, plan_id: str, act: Leave, cause: str) -> bool:
    """予約のうち受領の記録が無い待ちだけを戻す（`standby_returned`）。計画が止まっているか、どれも戻すものが無ければ書かずに偽。
    `cause` は一部受領なら `partial`、試行が尽きたか `final` の失敗なら `spent`、予約の後に覆われていない待ちが開いたなら `new_wait`、
    画面へ渡した後に `row_resumed` の無いままラッパーが消えたなら `vanished`（渡しただけのキーも戻す）。"""
    lane.lock_plan(conn, plan_id)
    view, rows = lane.read_view(conn, plan_id)
    back = _unreceived(view, rows, act, cause == VANISHED) if view.state in run_decide.WATCHED_STATES else []
    if not back:
        return False
    body = {**_act_body(act), "covers": _covers_doc(back), "cause": cause}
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


def _row_of(rows: Mapping[str, list[lane.LaneRow]], act: Leave) -> lane.LaneRow:
    """`rows[act.lane]` から `act.row` の行を引く。無ければ StopIteration（呼び出し側は予約の確認で有ると分かっている）。"""
    return next(r for r in rows[act.lane] if r.key == act.row)


def _deliver_leave(spec: dict[str, Any], act: Leave, wrapper: str) -> dict[str, Any] | None:
    """返送（`ndf relay answer --require-cache`）を 1 回打つ。マシンの起動の排他の外で呼ぶ（結果を待つ間、ほかの計画の起動を止めない）。

    打つ前に計画の排他の中で予約がまだ有効かを確かめる。入れば受領として `answer_delivered` を書いた結果を返す。確定して入らなければ
    None（続きの起動へ進む）。未確定（`pending`）なら取り下げ、取り下げられれば None、取り下げられなければ予約を残して待つ結果を返す。"""
    plan_id = spec["plan_id"]
    with _conn(spec) as conn:
        got = _still_reserved(conn, plan_id, act)
    if got is None:
        return _stale_reservation()
    view, rows = got
    asked = view.requests.get(act.requests[0]) if act.requests else None
    if asked is None:
        return None
    row = _row_of(rows, act)
    loop = launch.loop_of(act.lane, row)
    line = delivery.answer_line(spec["plan"], asked, row, loop, row.recovery_seq > 0, act.key)
    sent = delivery.to_wrapper(wrapper, str(asked.body["tool_use_id"]), line, require_cache=True)
    if sent["ok"]:
        with _conn(spec) as conn:
            delivery.record_delivered(conn, plan_id, asked.key, delivery.VIA_SCREEN)
        return {"ok": True, "sent": True, "via": delivery.VIA_SCREEN, "received": [asked.key], "detail": str(sent["detail"])}
    if sent.get("pending"):
        return _pending_try(spec, act, wrapper, asked, sent.get("attempt"))
    if not sent.get("settled"):
        return {"ok": False, "sent": True, "detail": str(sent["detail"])}
    return None


def _launch_leave(spec: dict[str, Any], act: Leave, counted: tuple[tuple[str, ...], tuple[str, ...]]) -> dict[str, Any]:
    """続きの起動を 1 回打つ。`counted` は呼んだマシンの起動の排他（`recounted`）の中で数えた（`held`, `standby`）。

    計画の排他の中で予約がまだ有効かを確かめ、同じ排他の中で `standby_tried`（`launching`）を書いてから起動を頼む（番号は結果の `tried`）。
    続きの起動の成功は受領の証拠にしない。席が無ければ、数えた値のまま許可を呼び直さずにもう一度実行する。結果の `sent` は起動を打ったか。
    レーンが計画と別のリポジトリを定義していれば、打たずに `final` の失敗を返す（`launch.check_repo`）。"""
    plan_id = spec["plan_id"]
    with _conn(spec) as conn:
        got = _still_reserved(conn, plan_id, act)
        if got is None:
            return _stale_reservation()
        view, rows = got
        try:
            # 行を始める起動（`run.first_input`）と同じく、レーンのリポジトリを確かめる。別のリポジトリのレーンを計画のチェックアウトで起動しない
            launch.check_repo(view, act.lane)
        except launch.Unsupported as exc:
            return {"ok": False, "sent": False, "final": True, "detail": str(exc)}
        first = _launch_input(view, rows, act)
        seat = run_seat.seat_of(view, act.lane, act.row)
        tried = _write_tried(conn, plan_id, act, "launching")
    wrapper = launch.wrapper_name(spec["repo"], spec["plan"], act.lane)
    chosen = launch.installed_entry(Path(spec["cwd"]))

    def go(held: tuple[str, ...] = (), standby: tuple[str, ...] = (), *, seated: bool = False) -> dict[str, Any]:
        # 消えたラッパーの回復（`act.vanished`）は、ハブが処理する時に対象が動いていれば置き換えない。置き換えなかった起動は受領の証拠に
        # せず、残した予約を次の読み直しで引き継いで受領と処理中を確かめ直す（`_check_inherited`。#5151 の r8-2）
        seat_args = launch.Seat(seat, seated, held, chosen, standby, absent=act.vanished)
        return launch.replace(spec["repo"], spec["plan"], act.lane, Path(spec["cwd"]), first, seat_args)

    started = run_seat.continue_launch(go, machine.PlanLanes("", ()), wrapper, lambda: machine.indexed_place(spec), False, counted)
    return {**started, "sent": True, run_state.LAUNCHED: bool(started.get("ok")), "tried": tried}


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

    返す語は `done`（すべて受領）・`vanished`（すべて受領したが、画面へ渡しただけで `row_resumed` の無いキーが残り、ラッパーが
    消えた）・`partial`（一部だけ受領）・`in-flight`（処理中）・`fresh`（予約の後に打った試行が無い）・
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
        return (VANISHED if _unresumed_gone(row, act, mark, wrapper) else "done"), None
    if _in_flight(view, act, mark, wrapper):
        return IN_FLIGHT, None
    if got:
        return PARTIAL, None
    tried = view.standby_tries.get((act.lane, act.key))
    if tried is None or tried[0] < mark.seq:
        return "fresh", None
    seq, outcome, attempt = tried
    if outcome != "pending":
        return "retry", seq
    return _settled_try(spec, view, act, wrapper, attempt)


def _unresumed_gone(row: lane.LaneRow, act: Leave, mark: Any, wrapper: str) -> bool:
    """予約の `act` を持つ `row_resumed` の無いキーが残り、ラッパーが動いておらず、ハブにも要求が無いか。"""
    if all(waits.wait_resumed(row, mark, Wait(reason, key)) for reason, key in act.covers):
        return False
    probe = leave_probe.installed()
    return not probe.alive(wrapper) and not probe.hub_pending(wrapper)


def _received_keys(
    spec: dict[str, Any], view: lane.PlanView, row: lane.LaneRow, act: Leave, mark: Any, wrapper: str
) -> list[tuple[str, str]]:
    """予約が覆った待ちのうち受領したもの。承認は、予約の `act` を持つ `row_resumed` と予約より後の渡した記録のほか、返送を試す手
    （`route` が `deliver`）では回答の結果が `entered` でも受領とする（続きの起動の手は、前の返送の結果を今の予約の受領に数えない）。
    受領した承認のうち予約より後の渡した記録の無いキーには、`answer_delivered`（経路 `reconcile`）を補う（一部受領でも全件受領でも書いてから返す）。"""
    out, record = [], []
    for reason, key in act.covers:
        request = view.requests.get(key) if reason == APPROVAL_WAIT else None
        if waits.wait_received(view, row, mark, Wait(reason, key)):
            out.append((reason, key))
        elif (
            act.route == "deliver"
            and request is not None
            and request.body.get("tool_use_id")
            and leave_probe.installed().entered(wrapper, str(request.body["tool_use_id"]))
        ):
            out.append((reason, key))
        else:
            continue
        if request is not None and request.delivered_seq < mark.seq:
            record.append(key)
    _record_received(spec, record)
    return out


def _record_received(spec: dict[str, Any], keys: Sequence[str]) -> None:
    """受領の証拠のある承認のキーに、渡した記録（`answer_delivered`、経路 `reconcile`）を書く。"""
    if not keys:
        return
    with _conn(spec) as conn:
        for key in keys:
            delivery.record_delivered(conn, spec["plan_id"], key, delivery.VIA_RECONCILE)


def _in_flight(view: lane.PlanView, act: Leave, mark: Any, wrapper: str) -> bool:
    """処理中か: 生きているラッパーに回答の要求がある・ラッパーが回答の要求を取って（`taken`）結果をまだ書いていない・
    ハブに未処理の要求がある・予約の後に起動した子が生きている。予約と同じ（`pid`, `child_pid`）の子は予約より前からいる子で、数えない。
    ラッパーは `taken` と状態の `taking` を書いて要求を消した後、同じプロセスのまま子を起動し直し、起動し直した後に状態の `child_pid` を
    書き直す。起動し直している間は要求も子の違いも見えないので、状態の `taking` で見分ける（起動し直した後は `child_pid` の違いでも分かる）。
    ラッパーの状態は 1 回だけ読み、処理中の回答と子の違いの両方に使う。試行の記録は、状態の `taking` が予約の質問のときだけ読む。"""
    probe = leave_probe.installed()
    if probe.hub_pending(wrapper):
        return True
    if not probe.alive(wrapper):
        return False
    if probe.answer_request(wrapper) is not None:
        return True
    now = probe.state(wrapper)  # 状態は 1 回だけ読み、処理中の回答と子の違いの両方に使う
    if now is None:
        return False
    asked = {str(view.requests[k].body.get("tool_use_id")) for k in act.requests if k in view.requests}
    if now.taking is not None and now.taking[0] in asked and probe.taken(wrapper, now):
        return True
    return now.child != mark.child


def _settled_try(spec: dict[str, Any], view: lane.PlanView, act: Leave, wrapper: str, attempt: str | None) -> tuple[str, int | None]:
    """返送が未確定（`pending`）だった試行の続き。その試行の結果（試行の SSOT）が `entered` なら、受領として `answer_delivered`
    （経路 `reconcile`）を書いて `done`（先の受領の確かめの後に結果が入った場合。ラッパーは SSOT を `answer-result.json` より先に書くので、
    SSOT だけで決める）。ほかの結果なら入らないと確定したので `continue`。結果が無くラッパーが
    終わっていれば、残った要求を取り下げてから `continue`（取り下げられなければ `in-flight`）。ラッパーが動いている間は `in-flight`。"""
    asked = view.requests.get(act.requests[0]) if act.requests else None
    tool_use = str(asked.body.get("tool_use_id")) if asked is not None else ""
    outcome = leave_probe.installed().attempt_result(wrapper, tool_use, attempt) if attempt else None
    if outcome == "entered" and asked is not None:
        _record_received(spec, [asked.key])
        return "done", None
    if outcome is not None:
        return "continue", None
    if leave_probe.installed().alive(wrapper):
        return IN_FLIGHT, None
    left = leave_probe.installed().answer_request(wrapper)
    if attempt and left is not None and left.get("attempt") == attempt:
        if delivery.withdraw_attempt(wrapper, tool_use, attempt) == "busy":
            return IN_FLIGHT, None
    return "continue", None


def _plan_lanes(spec: dict[str, Any]) -> machine.PlanLanes:
    """計画のレーン（マシンの起動の排他の数え上げに渡す）を読み直す。"""
    with _conn(spec) as conn:
        return machine.lanes_of(*lane.read_view(conn, spec["plan_id"]))


@durable.step
def leave_standby(spec: dict[str, Any], leave: dict[str, Any]) -> dict[str, Any]:
    """待機を出る手を打つ耐久ステップ（#5151）。`leave` は `Leave` の項目の辞書。

    予約が無ければ `admitted(starts=False)` の中で `_reserve` を書き（予約でスロットを確保する）、続きの起動だけの手はそのまま同じ排他の
    中で起動する。引き継いだ予約（`reserved`）は、先に排他の外で `_check_inherited` する。返送はマシンの起動の排他の外で打ち（結果と
    取り下げの結果を待つ間、ほかの計画の起動を止めない）、返送の後の続きの起動と引き継いだ予約の起動は、許可を取り直さず `recounted` の
    中で数え直して打つ。どちらも直前に計画の排他の中で計画が
    動いていて予約が有効かを確かめる。残りの試行を使い切る失敗・一部だけの受領では、受領していないキーだけを `standby_returned` で戻す。
    結果の `sent` は返送か起動を打ったか。"""
    act = _leave_of(leave)
    plan_id = spec["plan_id"]
    wrapper = launch.wrapper_name(spec["repo"], spec["plan"], act.lane)
    if act.reserved is not None:
        ended, left, extra, launch_only = _inherited_verdict(spec, act)
        if ended is not None:
            return ended
        got = None
    else:
        left, extra, launch_only = act.left, {}, False
        got = machine.admitted(
            _plan_lanes(spec), wrapper, launch.wrappers, _reserving(spec, act, wrapper), machine.indexed_place(spec), starts=False
        )
        got = None if got.get(RESERVED) else got
    if got is None:
        got = _deliver_leave(spec, act, wrapper) if act.route == "deliver" and not launch_only else None
    if got is None:
        got = machine.recounted(_plan_lanes(spec), wrapper, launch.wrappers, lambda h, s: _launch_leave(spec, act, (h, s)))
    got = {"sent": False, **extra, **got} if got.get("waiting") else {**extra, **got}
    if not got.get("ok") and not got.get("waiting") and not got.get("stale") and (got.get("final") or left <= 1):
        with _conn(spec) as conn:
            _return_reservation(conn, plan_id, act, "spent")
    return got


def _reserving(spec: dict[str, Any], act: Leave, wrapper: str) -> machine.Go:
    """マシンの起動の排他（`admitted`）の中で予約を書く手。続きの起動だけの手は、同じ排他の中で数えた（`held`, `standby`）のまま
    続けて起動する（数え直さない）。返送の手は予約だけを書いて `reserved` を返し、返送は排他の外で打つ。"""

    def reserve(held: tuple[str, ...], standby: tuple[str, ...]) -> dict[str, Any]:
        with _conn(spec) as conn:
            if not _reserve(conn, spec["plan_id"], act, wrapper):
                return {"ok": False, "sent": False, "stale": True, "detail": "待ちが解けたままでなくなったので予約しない"}
        if act.route == "deliver":
            return {"ok": True, RESERVED: True}
        return _launch_leave(spec, act, (held, standby))

    return reserve


# `_reserving` が予約だけを書いて返したことを表す結果のキー
RESERVED = "reserved"


def _give_back(spec: dict[str, Any], act: Leave, cause: str) -> None:
    """計画の接続を開き、予約を `cause` の理由で戻す。"""
    with _conn(spec) as conn:
        _return_reservation(conn, spec["plan_id"], act, cause)


def _inherited_verdict(spec: dict[str, Any], act: Leave) -> tuple[dict[str, Any] | None, int, dict[str, Any], bool]:
    """引き継いだ予約を確かめ、（ここで終える結果か None, 残りの試行, 結果に足す値, 続きの起動だけか）を返す。"""
    verdict, number = _check_inherited(spec, act)
    left, extra = act.left, {}
    if verdict in ("done", "stale"):
        return {"ok": True, "sent": False, "stale": verdict == "stale", "detail": "予約はすべて受領済みか、もう無い"}, left, extra, False
    if verdict == VANISHED:
        _give_back(spec, act, VANISHED)
        detail = "画面へ渡した後に再開の記録が無いままラッパーが消えたので、予約を戻した（続きの起動で回復する）"
        return {"ok": True, "sent": False, VANISHED: True, "detail": detail}, left, extra, False
    if verdict == IN_FLIGHT:
        return {"ok": False, "sent": False, "waiting": {"reason": IN_FLIGHT}, "detail": "返送か起動した子の結果を待つ"}, left, extra, False
    if verdict == PARTIAL:
        _give_back(spec, act, PARTIAL)
        return (
            {"ok": True, "sent": False, PARTIAL: True, "detail": "一部だけ受領したので、受領していない待ちを戻した"},
            left,
            extra,
            False,
        )
    if verdict == "retry" and number != act.counted:
        left, extra = left - 1, {"unreceived": number}
    if left <= 0:
        _give_back(spec, act, "spent")
        return {"ok": False, "sent": False, "detail": "試行を使い切ったので予約を戻した", **extra}, left, extra, False
    return None, left, extra, verdict == "continue"
