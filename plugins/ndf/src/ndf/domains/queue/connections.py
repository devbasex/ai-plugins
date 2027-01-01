"""計画の接続の見張り（#7642）: Issue の管理先か AI の API に接続できない間、その相手を使う作業を新しく始めず、戻ったら 1 回だけ知らせる。

- 確かめ（`watch_connections`）: 周の読み直しと起動の直前に、AI を呼ばない軽い要求（`outage.is_connected`）で相手ごとに確かめる。
  1 回つながらなければ切れたとみなし、`run.outage` の間隔を空けて続けて決まった回数つながるまで戻ったとみなさない。
  短い間に切れたりつながったりする間は、始めては止まることを繰り返さない
- 待たせるもの: AI の API が切れていれば、AI を使う起動（`starts.AI_KINDS`）と判断。管理先が切れていれば、そのリポジトリの起動と判断。
  スロットの渡しは、流れている `ndf run` が続くだけなので待たせない。流れている `ndf run` は自分で待って続く（#7640）
- GitHub の GraphQL の要求が上限で断られたときも（`QUOTA`。#7856）、管理先が切れたときと同じく、どのリポジトリの起動も判断も待たせる。
  GitHub の残りの点数の表示は使わず、Issue を読む照会が再び通ったかで戻ったとみなす
- 知らせ（`tell_restored`）: 計画の `OUTAGE` に切れた相手を、リポジトリの `CUT` に接続の切れで待ったか止まった Issue を貯め、すべての相手が
  戻って続きの起動を済ませた次の読み直しで、1 件の事象にまとめる。`CUT` の Issue の止まりは、それまで Issue ごとの事象にしない
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from ndf.contracts import limits
from ndf.domains.queue import events
from ndf.domains.queue.shape import AGAIN, CUT, OUTAGE, issue_name, locked_issues
from ndf.domains.run import outage
from ndf.domains.run.outage import AI, LABELS, QUOTA, TRACKER

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# `--status` の項目の `kind` と `result`
KIND, DISCONNECTED = "connection", "disconnected"
# `--status` の、まだ流していない Issue が待っている理由の種類
AI_WAIT, TRACKER_WAIT, QUOTA_WAIT = "ai_disconnected", "tracker_disconnected", "graphql_limited"
WAITS = {AI: AI_WAIT, TRACKER: TRACKER_WAIT, QUOTA: QUOTA_WAIT}


def is_lost(state: Mapping[str, Any], place: str, main: str) -> bool:
    """リポジトリ `main` が使う相手 `place` を使えないか。GraphQL の上限で断られている間は、管理先も使えない。"""
    lost = _lost_places(state, main)
    return place in lost or (place == TRACKER and QUOTA in lost)


def _lost_places(state: Mapping[str, Any], main: str) -> set[str]:
    return {row["place"] for row in lost_rows(state) if row["repo"] in (None, main)}


def is_cut(state: Mapping[str, Any], main: str) -> bool:
    """リポジトリ `main` が使う相手のどれかに接続できないか。判断と巡回は両方を使う。"""
    return is_lost(state, AI, main) or is_lost(state, TRACKER, main)


def lost_rows(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """今つながらない相手（`place`・`repo`・`since`）。前の形の計画には項目が無い。"""
    found = state.get(OUTAGE)
    return [] if found is None else [row for row in found["places"] if row["back_at"] is None]


def watch_connections(world: World, state: dict[str, Any]) -> None:
    """計画が使う相手への接続を確かめ、計画の `OUTAGE` に写す。切れている間は、前の確かめから間隔が過ぎるまで確かめない。"""
    found, now = state.get(OUTAGE), datetime.now(timezone.utc)
    if found is None:
        for entry in state["repos"].values():  # 切れを知らせ終えたか、計画が見る前に戻っていた
            entry[CUT] = []
    elif (now - datetime.fromisoformat(found["checked"])).total_seconds() < limits.value(outage.LIMIT, "interval"):
        return
    before = {} if found is None else {(row["place"], row["repo"]): row for row in found["places"]}
    rows = [_checked_row(world, state, place, repo, before.get((place, repo)), now) for place, repo in _watched_places(state)]
    places = [row for row in rows if row is not None]
    settling = found is not None and found["settling"] and all(row["back_at"] for row in places)
    state[OUTAGE] = {"places": places, "checked": now.isoformat(), "settling": settling} if places else None


def _watched_places(state: Mapping[str, Any]) -> list[tuple[str, Optional[str]]]:
    """確かめる相手。AI の API と GraphQL の上限は計画で 1 つ（リポジトリは None）、管理先はリポジトリごと。"""
    mains = list(state["repos"])
    return [(AI, None), (QUOTA, None), *((TRACKER, main) for main in mains)] if mains else []


def _checked_row(
    world: World, state: Mapping[str, Any], place: str, repo: Optional[str], row: Optional[Mapping[str, Any]], now: datetime
) -> Optional[dict[str, Any]]:
    """相手 1 つを確かめた後の行。切れていなければ None。`row` は前の確かめの行。"""
    mains = [repo] if repo is not None else list(state["repos"])
    connected = _probe_place(world, mains[0], place)
    if row is None:
        return (
            None
            if connected
            else {"place": place, "repo": repo, "since": _lost_since(world, mains, place, now), "streak": 0, "back_at": None}
        )
    if not connected:
        return {**row, "streak": 0, "back_at": None}
    streak = row["streak"] + 1
    back = row["back_at"] or (now.isoformat() if streak >= limits.value(outage.LIMIT, "count") else None)
    return {**row, "streak": streak, "back_at": back}


def _probe_place(world: World, main: str, place: str) -> bool:
    try:
        return world.is_connected(main, place)
    except Exception as exc:  # noqa: BLE001 ネットワーク: 確かめられないのは切れとみなさず、今までどおり進める
        print(f"{LABELS[place]}への接続を確かめられない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return True


def _lost_since(world: World, mains: Sequence[str], place: str, now: datetime) -> str:
    """切れ始めた時刻。同じ相手を先に待ち始めた `ndf run` があれば、その時刻。"""
    waits = [wait["since"] for main in mains for wait in world.outage_waits(main).values() if wait["place"] == place]
    return min([now, *map(datetime.fromisoformat, waits)]).isoformat()


def note_waiting(world: World, state: Mapping[str, Any], main: str, entry: dict[str, Any]) -> None:
    """接続が戻るのを待っている、流している Issue を `CUT` に足す。"""
    if state.get(OUTAGE) is not None:
        entry[CUT] = sorted({*entry[CUT], *(n for n in world.outage_waits(main) if n in entry["running"])})


def tell_restored(world: World, state: dict[str, Any]) -> None:
    """すべての相手が戻っていれば、切れていた長さと、続きから動かした・続けられなかった Issue を 1 件の事象にする。
    戻ったと分かった読み直しでは、待たせた続きをまだ起動していないので、次の読み直しまで待つ。まだ待っている `ndf run` があれば、その後にする。"""
    found = state.get(OUTAGE)
    if found is None or lost_rows(state):
        return
    if not found["settling"]:
        found["settling"] = True
        return
    if any(n in entry[CUT] for main, entry in state["repos"].items() for n in world.outage_waits(main)):
        return
    text, not_resumed = _restored_notice(state, found["places"])
    events.add_event(state, events.CONNECTION_BACK, None, KIND, text)
    state[events.EVENTS][-1][events.NOT_RESUMED] = not_resumed
    state[OUTAGE] = None


def _restored_notice(state: Mapping[str, Any], places: Sequence[Mapping[str, Any]]) -> tuple[str, int]:
    """接続が戻った知らせの文と、続けられなかった Issue の数。"""
    spans = []
    for place in dict.fromkeys(row["place"] for row in places):
        rows = [row for row in places if row["place"] == place]
        since, back = min(row["since"] for row in rows), max(row["back_at"] for row in rows)
        minutes = (datetime.fromisoformat(back) - datetime.fromisoformat(since)).total_seconds() / 60
        spans.append(f"{LABELS[place]}（{f'{minutes:.0f} 分' if minutes >= 1 else '1 分未満'}。{since} から）")
    resumed, failed = [], []
    for entry in state["repos"].values():
        for number in entry[CUT]:
            why = _why_not_resumed(entry, number)
            (resumed if why is None else failed).append(issue_name(entry, number) + ("" if why is None else f"（{why}）"))
    lines = [f"切れていた接続が戻った: {'・'.join(spans)}", f"続きから動かした Issue: {' '.join(resumed) or '無し'}"]
    return "。".join([*lines, f"続けられなかった Issue: {'・'.join(failed) or '無し'}"]), len(failed)


def _why_not_resumed(entry: Mapping[str, Any], number: int) -> Optional[str]:
    """接続の切れで待ったか止まった Issue を続けられていない理由。続いているか終わっていれば None。"""
    stopped = next((s for s in entry["stuck"] if s["issue"] == number), None)
    if stopped is not None:
        return str(stopped["reason"])
    if number in entry[AGAIN]:
        return "まだ起動していない。起動できるようになれば続きから流す"
    return "ほかのマシンが流している" if number in locked_issues(entry) else None


def wait_kinds(state: Mapping[str, Any], main: str) -> list[str]:
    """リポジトリ `main` のまだ流していない Issue が、接続できないために待っている理由の種類。"""
    lost = _lost_places(state, main)
    return [kind for place, kind in WAITS.items() if place in lost]


def _lost_text(place: str, since: str = "") -> str:
    """相手を使えない理由の文。`since` は間に入れる、いつからか。"""
    return f"{LABELS[place]}で{since}断られている" if place == QUOTA else f"{LABELS[place]}に{since}接続できない"


def outage_items(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`--status` の、接続できない相手と切れ始めた時刻の項目。"""
    return [
        {
            **{"kind": KIND, "name": row["place"], "result": DISCONNECTED, "since": row["since"]},
            **({} if row["repo"] is None else {"repo": row["repo"]}),
            "reason": f"{_lost_text(row['place'])}。戻るまで、これを使う作業を新しく始めない",
        }
        for row in lost_rows(state)
    ]


def outage_said(state: Mapping[str, Any]) -> str:
    """`--status` の要約に足す、接続できない相手と切れ始めた時刻の文。どれもつながっていれば空。"""
    lost = lost_rows(state)
    since = {row["place"]: min(r["since"] for r in lost if r["place"] == row["place"]) for row in lost}
    return "".join(f"。{_lost_text(place, f' {at} から')}ので、戻るまでこれを使う作業を新しく始めない" for place, at in since.items())
