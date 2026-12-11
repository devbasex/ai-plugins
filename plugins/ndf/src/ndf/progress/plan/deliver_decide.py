"""計画を進める耐久ワークフローの、返送（回答か結果を記録した開いたリクエストをレーンへ返す手）の判断（#4304）。

`run_decide` から切り出した判断で、知らせの書き出し（`_reportable`）・返送の手（`_deliveries`）・返送の回数と猶予の数え直し
（`_tick_deliveries`）・返送の結果の反映（`_after_deliver`）を持つ。DB も DBOS も読まない純粋な関数である。判断の決まりは
`run_decide` の docstring にある。
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from ndf.progress.plan.run_acts import DELIVERY_FAILED, LANE_STALLED, LAUNCH_FAILED, Deliver, Report, _of_work, instruction_sprint
from ndf.progress.plan.run_snapshot import Snapshot
from ndf.progress.plan.run_state import WATCHED_STATES, Policy, RunState, _snap
from ndf.progress.lane.types import PAUSED, RUNNING


def _reportable(state: RunState, snap: Snapshot) -> list[Report]:
    """いま書く知らせ。動いている計画ではすべて、区切りで止めた計画では止まりと、前の起動の記録を忘れた再開の指示を持つ
    作業の続きの起動の失敗（#4575）と、待機レーンの作業（待機を出る手・消えた待機レーンの `/goal` の入れ直し。写しの `standby`・
    `waiting`）の続きの起動の失敗（#5151）だけ（ほかの起動できなかった起動は再開してから）。待機レーンの行も区切りの後に流すので、
    知らせないと理由が届かないまま `paused` で終われない。知らせを閉じればもう一度起動できる（`_reopen_closed`）。"""
    if snap.state == RUNNING:
        return list(state.unreported)
    if snap.state == PAUSED:
        sids = {instruction_sprint(t) for t in state.forgotten}
        sids |= {str(item["sid"]) for item in snap.standby} | {str(sid) for sid in snap.waiting}
        instructed = [u for u in state.unreported if u.kind == LAUNCH_FAILED and any(_of_work(u.key, s) for s in sids)]
        return [u for u in state.unreported if u.kind in (LANE_STALLED, DELIVERY_FAILED) or u in instructed]
    return []


def _standing_lanes(snap: Snapshot) -> set[str]:
    """待機を出る手の対象のレーンと、待ちが残る待機レーン（写しの `waiting` のスプリントを `running` で引く）。"""
    waiting = {str(sid) for sid in snap.waiting}
    return {str(item["lane"]) for item in snap.standby} | {str(lane) for lane, _row, sid in snap.running if str(sid) in waiting}


def _deliveries(state: RunState, snap: Snapshot, policy: Policy) -> list[Deliver]:
    """返送する・閉じるリクエストの手（#4304）。閉じる手を先に、それぞれ計画の並びの順に返す。

    受け取った記録のあるリクエストと、レーンの作業が空で渡した記録のあるリクエストは閉じる。ほかは、`delivery_failed` が
    開いておらず、失敗が上限に達しておらず、渡した記録が無いか渡してからの猶予（`Policy.deliver_grace`）を過ぎたものを返送する。"""
    if snap.state not in WATCHED_STATES:
        return []
    closing: list[Deliver] = []
    sending: list[Deliver] = []
    standing = _standing_lanes(snap)
    # 予約に覆われたリクエストは、画面へ渡した後も予約の手のキーを持つ `row_resumed` が揃うまで待機を出る手だけが扱う（#5151）
    covered = {str(k) for k in snap.covered}
    for request, lane, row, delivered, resumed, failed_open in snap.deliveries:
        if resumed or (not row and delivered):
            closing.append(Deliver(request, lane, row, close=True))
            continue
        if lane in standing or request in covered:
            continue
        fails, waits = state.delivery(request)
        if failed_open or fails >= policy.deliver_attempts:
            continue
        if delivered and waits * policy.poll < policy.deliver_grace:
            continue
        sending.append(Deliver(request, lane, row))
    return closing + sending


def _counted(state: RunState, request: str, fails: int, waits: int) -> RunState:
    rest = tuple(d for d in state.delivered if d[0] != request)
    return replace(state, delivered=(*rest, (request, fails, waits)))


def _delivery_failure(state: RunState, request: str, lane: str, detail: str, policy: Policy) -> RunState:
    """返送の失敗を 1 回数える。上限に達したら `delivery_failed` の知らせを `unreported` に置く。"""
    fails, waits = state.delivery(request)
    fails += 1
    error = f"{request}: {detail}"
    state = replace(_counted(state, request, fails, waits), errors=(*state.errors, error))
    if fails < policy.deliver_attempts:
        return state
    notice = Report(lane, request, f"リクエスト {request} の回答をレーン {lane} へ返送できない: {detail}", DELIVERY_FAILED)
    return replace(state, unreported=(*state.unreported, notice))


def _tick_deliveries(state: RunState, policy: Policy) -> RunState:
    """読み直しの直後に、返送の回数と猶予を数え直す。写しに無い（閉じた）リクエストの回数は捨てる。

    渡した記録があって受け取った記録が無いリクエストは、渡してからの観測の回数を 1 つ進め、猶予を過ぎた観測で失敗を 1 回数える。
    上限に達して知らせた `delivery_failed` が閉じたら（開いておらず、書く前の知らせにも無ければ）、回数を 0 に戻す。"""
    before = state
    state = replace(state, delivered=())
    queued = {u.key for u in before.unreported if u.kind == DELIVERY_FAILED}
    for request, lane, row, delivered, resumed, failed_open in _snap(before).deliveries:
        fails, waits = before.delivery(request)
        expired = False
        if not failed_open and fails >= policy.deliver_attempts and request not in queued:
            fails, waits = 0, 0
        elif not failed_open and delivered and row and not resumed:
            waits += 1
            expired = (waits - 1) * policy.poll < policy.deliver_grace <= waits * policy.poll
        state = _counted(state, request, fails, waits)
        if expired:
            state = _delivery_failure(state, request, lane, "渡してからの猶予の内にレーンが受け取らない", policy)
    return state


def _after_deliver(state: RunState, act: Deliver, value: dict[str, Any], policy: Policy) -> RunState:
    """返送の結果を数え、写しからそのリクエストを外す（1 回の読み直しで同じ手を 2 回出さない）。渡せたら猶予を数え直し、
    渡せなければ失敗を 1 回数える。マシンの上限で待たされた・写しが古かった返送は数えない。"""
    snap = _snap(state)
    state = replace(state, snapshot=replace(snap, deliveries=[d for d in snap.deliveries if d[0] != act.request]))
    if act.close or value.get("waiting") or value.get("stale"):
        return state
    if value["ok"]:
        fails, _ = state.delivery(act.request)
        return _counted(state, act.request, fails, 0)
    return _delivery_failure(state, act.request, act.lane, str(value["detail"]), policy)
