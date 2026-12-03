"""まとめたリリースの承認の後（#4304 の詳細設計の「まとめたリリースの組み立て」）。

承認の後の手（マージの起動・結果の記録・却下の後の片付け）を、外への呼び出しを `release_assemble.Ports` から受けて 1 周に 1 つ進める
（`advance_settle`）。進みの語・判断の関数・計画を読み書きする部品は `release_assemble` が持つ。
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, Optional

from ndf.contracts.worker_kinds import DELIVERY
from ndf.progress import lane, model
from ndf.progress import plan as table
from ndf.progress.lane.types import RELEASE_STUCK
from ndf.progress.plan import RELEASED
from ndf.progress.plan import release_assemble as ra
from ndf.progress.plan.run_acts import SETTLE_PHASES
from ndf.progress.plan.run_decide import WATCHED_STATES


@contextlib.contextmanager
def _settling(spec: Mapping[str, Any], ready: str) -> Iterator[Optional[tuple[Any, lane.PlanView, lane.Lanes]]]:
    """計画の排他の中で読み直し、`ready` の承認の後の手を進められる間だけ（接続, 計画, 順番表）を渡す。ほかは None。"""
    with ra._plan_conn(spec) as conn:
        lane.lock_plan(conn, spec["plan_id"])
        view, rows = lane.read_view(conn, spec["plan_id"])
        yield (conn, view, rows) if _can_settle(view, ready) else None


def _can_settle(view: lane.PlanView, ready: str) -> bool:
    now = ra.phase(view)
    return view.state in WATCHED_STATES and now["phase"] in SETTLE_PHASES and now["ready"] == ready


def _without_result(view: lane.PlanView, batch: Sequence[str]) -> list[str]:
    """まとめたリクエストのうち、結果の記録（`release_recorded`）が無いもの。"""
    return [k for k in batch if k in view.requests and view.requests[k].release is None]


def _close_waiting(conn: Any, plan_id: str, view: lane.PlanView) -> None:
    """承認の後の手が進んだら、開いたままの `release_waiting` を閉じる。"""
    if (waiting := ra._open_of(view, ra.RELEASE_WAITING)) is not None:
        table.close_request(conn, plan_id, waiting.key, "まとめたリリースが進んだ", actor=ra.ACTOR)


def _open_settling(spec: Mapping[str, Any], ready: str, body: dict[str, Any], reason: str) -> Optional[str]:
    """承認の後の知らせを開いてキーを返す。同じ種類の開いた知らせがあれば重ねない。進みが変わっていれば書かずに None。"""
    with _settling(spec, ready) as got:
        if got is None:
            return None
        conn, view, _rows = got
        if (told := ra._open_of(view, body["kind"])) is not None:
            return told.key
        if body["kind"] != ra.RELEASE_WAITING:
            _close_waiting(conn, spec["plan_id"], view)
        return table.open_request(conn, spec["plan_id"], body, reason, ra.ACTOR)


def _merge_stuck(spec: Mapping[str, Any], ready: lane.Request, reason: str) -> dict[str, Any]:
    """承認の後のマージの止まり（`release_stuck`）を開く。閉じると、起動の記録が無効になってマージを起動し直す。"""
    kept = {k: ready.body.get(k) for k in ("batch", "pr", "branch", "recorded_head")}
    body = {
        "kind": RELEASE_STUCK,
        "step": ra.MERGE,
        "reason": reason,
        "ready": ready.key,
        "generation": ready.body.get("generation"),
        **kept,
    }
    key = _open_settling(spec, ready.key, body, f"承認の後のマージが止まった: {reason}")
    return ra._told("stuck", key, ra._SETTLE_MOVED)


def _dispatch_merge(spec: Mapping[str, Any], ready: lane.Request, ports: ra.Ports) -> dict[str, Any]:
    """CD の workflow を `step=merge` で起動し、起動の記録（`release_dispatched`）を書く。起動の失敗は `release_stuck` にする。"""
    # この起動の実行は、起動の前の最新の実行より後のものである（組み立ての実行を数えない）
    after = ports.latest_run()
    try:
        at = ports.dispatch({"step": ra.MERGE, "pr": ready.body["pr"]})
    except ra.PortError as exc:
        return _merge_stuck(spec, ready, str(exc))
    with _settling(spec, ready.key) as got:
        if got is None:
            return ra._moved_on("観測の後にまとめたリリースの進みが変わった")
        conn, view, _rows = got
        body = {"step": ra.MERGE, "after": after, "at": at}
        table._append(conn, spec["plan_id"], [model.EventDraft("release_dispatched", ra.ACTOR, ready.key, payload=body)])
        _close_waiting(conn, spec["plan_id"], view)
    return {"ok": True, "step": ra.MERGE}


def _recorded_result(ready: lane.Request, released: Optional[Mapping[str, Any]], ports: ra.Ports) -> dict[str, Any]:
    """`release_recorded` に載せる値。`released` はそろったリリース記録（却下なら None）。"""
    batch = list(ready.body["batch"])
    if released is None:
        return {"result": table.REJECTED, "version": None, "release": None, "batch": batch}
    version = str(released["version"])
    if errs := table.release_answer_errors(RELEASED, version):
        raise ra.PortError(f"リリース記録のバージョン {version!r} が 1 行のリリースの識別子でない: {'; '.join(errs)}")
    store_kind, delivery = table.released_where(ports.strategy())
    done = {"result": RELEASED, "version": version, "release": str(released["release"]), "batch": batch, "store": store_kind}
    return done if delivery is None else {**done, DELIVERY: delivery}


def _record(spec: Mapping[str, Any], ready: lane.Request, done: Mapping[str, Any]) -> dict[str, Any]:
    """結果の無い各リクエストへ `release_recorded` を書き、開いたリクエストはレーンの作業へ回答を載せる（閉じない。I1）。"""
    with _settling(spec, ready.key) as got:
        if got is None:
            return ra._moved_on("観測の後にまとめたリリースの進みが変わった")
        conn, view, rows = got
        reason = ready.answer["reason"] if ready.answer is not None else None
        for key in _without_result(view, done["batch"]):
            table._append(conn, spec["plan_id"], [model.EventDraft("release_recorded", ra.ACTOR, key, payload=dict(done))])
            request = view.requests[key]
            found = table.answered_row(conn, spec["plan_id"], rows, request) if request.closed is None else None
            if found is not None:
                lane.record_answer(conn, found[1], {"answer": done["result"], "request": key, "reason": reason}, ra.ACTOR)
        _close_waiting(conn, spec["plan_id"], view)
    return {"ok": True, "step": "record", "result": done["result"]}


def _finish_release(spec: Mapping[str, Any], ready: lane.Request, step: str, leftover: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """`release_ready` を閉じる。`leftover`（削除できないブランチ）があれば、同じトランザクションで `release_leftover` を開く。"""
    with _settling(spec, ready.key) as got:
        if got is None:
            return ra._moved_on("観測の後にまとめたリリースの進みが変わった")
        conn, view, _rows = got
        _close_waiting(conn, spec["plan_id"], view)
        out: dict[str, Any] = {"ok": True, "step": step}
        if leftover is not None:
            reason = f"承認されなかったリリースのブランチを削除できない: {leftover['reason']}"
            out["request"] = table.open_request(conn, spec["plan_id"], leftover, reason, ra.ACTOR)
        table.close_request(conn, spec["plan_id"], ready.key, "まとめたリリースの結果を記録した", actor=ra.ACTOR)
    return out


def _cleanup_rejected(spec: Mapping[str, Any], ready: lane.Request, ports: ra.Ports) -> dict[str, Any]:
    done, reason = ra.cleanup_bump(ready.body, ports)
    if done:
        return _finish_release(spec, ready, ra.CLEANUP)
    branch = str(ready.body.get("branch"))
    kept = {k: ready.body.get(k) for k in ("batch", "pr", "branch", "recorded_head")}
    leftover = {"kind": ra.RELEASE_LEFTOVER, "ready": ready.key, "current_head": ports.branch_head(branch), "reason": reason, **kept}
    return _finish_release(spec, ready, ra.CLEANUP, leftover)


def _close_released(spec: Mapping[str, Any], ready: lane.Request, ports: ra.Ports) -> dict[str, Any]:
    """出し終えた版上げを片付けて `release_ready` を閉じる。

    `strict` の squash で閉じた PR のブランチは GitHub が消さないので、ここで消す。条件に当たらず残る場合も止めない。
    開いたままの PR は閉じない。
    """
    got = ports.pull(int(ready.body["pr"]))
    if got is not None and got["state"] != ra.PR_OPEN:
        done, reason = ra.cleanup_bump(ready.body, ports)
        if not done:
            ra.log.warning("出し終えた版上げのブランチを残す", extra={"ready": ready.key, "reason": reason})
    return _finish_release(spec, ready, "close")


def _settle_seen(ready: lane.Request, to_record: bool, ports: ra.Ports) -> dict[str, Any]:
    """承認の後の観測（`ra.next_settle` の `seen`）と、そろったリリース記録 `released`・実行が一覧に現れない `unlisted`。
    外を読むのは要る分だけで、リリース記録は承認で結果の記録が残る間だけ読む。"""
    answer = ready.answer["result"] if ready.answer is not None else None
    dispatched = ready.dispatched
    runs: Sequence[Mapping[str, Any]] = []
    released: Optional[Mapping[str, Any]] = None
    if answer == ra.APPROVED and to_record:
        # 実行を先に読む。逆の順では、読む間に実行が終わって記録がそろうと、止まりと読み違える
        if dispatched is not None:
            runs = ports.cd_runs(int(dispatched["after"]))
        got = ports.pull(int(ready.body["pr"]))
        # `strict` の squash で本番へ入れた版上げの PR は、マージ済みにならず閉じる。本番へ入ったかは記録の読みが確かめる
        if got is not None and got["state"] != ra.PR_OPEN:
            released = ports.release_record(int(ready.body["pr"]))
    return {
        "open": True,
        "answer": answer,
        ra.DISPATCHED: dispatched is not None,
        "landed": released is not None,
        "runs_done": bool(runs) and all(r["status"] == ra.RUN_COMPLETED for r in runs),
        "to_record": to_record,
        "released": released,
        "unlisted": answer == ra.APPROVED and to_record and dispatched is not None and not runs and ports.overdue(str(dispatched["at"])),
    }


def _waiting_body(ready: lane.Request, step: str, detail: str) -> dict[str, Any]:
    return {"kind": ra.RELEASE_WAITING, "batch": list(ready.body["batch"]), "step": step, "reason": detail, "ready": ready.key}


def _tell_unlisted_merge(spec: Mapping[str, Any], ready: lane.Request) -> dict[str, Any]:
    detail = "起動したマージの実行が、CD の workflow の実行の一覧に現れない"
    reason = f"{detail}。Actions の画面で起動を確かめる。待ちは続けるので、実行が現れれば自動で進む"
    key = _open_settling(spec, ready.key, _waiting_body(ready, ra.MERGE, detail), reason)
    return ra._told("waiting", key, ra._SETTLE_MOVED)


def give_up_settle(spec: Mapping[str, Any], ready: str, failure: Mapping[str, Any]) -> dict[str, Any]:
    """失敗が続いた承認の後の手を `release_waiting` で知らせる。進みは変えず、打ち直しは続ける（マージと記録は打ち直せる）。"""
    request = ra._plan_view(spec).requests.get(ready)
    if request is None:
        return ra._moved_on("まとめたリリースの承認の質問が無い")
    step, detail = failure.get("step"), failure.get("detail")
    reason = f"承認の後のまとめたリリースが失敗し続けている（{step}）: {detail}。打ち直しは続けるので、直れば自動で進む"
    key = _open_settling(spec, ready, _waiting_body(request, str(step), str(detail)), reason)
    return ra._told("waiting", key, ra._SETTLE_MOVED)


def advance_settle(spec: Mapping[str, Any], ready: str, ports: ra.Ports) -> dict[str, Any]:
    """回答を記録したまとめたリリース（`release_ready` のキー `ready`）を、`ra.next_settle` の 1 つだけ進める（マージの起動・待ち・
    止まり・結果の記録・クローズ・却下の後の片付け）。

    計画が動いていない・進みが回答の後でない・`ready` が違うときは何もせずに `stale` を返す。外への呼び出しの失敗
    （`ra.PortError`）は、何も書かずに `{"ok": False, "step": …, "detail": …}` を返す（次の観測で打ち直す）。
    """
    view = ra._plan_view(spec)
    if not _can_settle(view, ready):
        return ra._moved_on("承認の後の手を進める進みでない")
    request = view.requests[ready]
    unrecorded = _without_result(view, request.body["batch"])
    step = ra.SETTLE
    try:
        seen = _settle_seen(request, bool(unrecorded), ports)
        step = ra.next_settle(seen)
        if step == ra.MERGE:
            return _dispatch_merge(spec, request, ports)
        if step == "record":
            return _record(spec, request, _recorded_result(request, seen["released"], ports))
        if step == "close":
            return _close_released(spec, request, ports)
        if step == ra.CLEANUP:
            return _cleanup_rejected(spec, request, ports)
        if step == "stuck":
            return _merge_stuck(spec, request, "CD の workflow のマージの実行がすべて終わったのに、リリース記録がそろわない")
        return _tell_unlisted_merge(spec, request) if seen["unlisted"] else {"ok": True, "step": step}
    except ra.PortError as exc:
        return {"ok": False, "step": step, "detail": str(exc)}
