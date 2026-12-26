"""`ndf supervisor` が利用者向けの文書を巡回する時期と、終わった巡回の扱い（#7224）。巡回の中身は `doc_patrol_run` が持つ。

設定 `workflow.doc_patrol` に目次を書いたリポジトリだけを、次のすべてに当たるとき、子プロセス（`ndf supervisor --doc-patrol`）で 1 回巡回する。
契機はリポジトリごとに数える。オーナーの要望なので、自分で Issue を探さないサブリポジトリ（#7103）でも、設定があれば巡回する。

| 条件 | 中身 |
| --- | --- |
| 契機 | 前の巡回から、ベースブランチへ入ったコードの変更が決めた行数を超えたか、本番のリリースを出した。記録が無ければ、起点を決めるために 1 回巡回する |
| 間隔 | 前の巡回（失敗した巡回も）から最短の間隔がたった |
| コードが変わった | 前の巡回から後にコードが変わった。変わっていなければ、リリースが出ても始めない |
| 重ねない | 巡回を流しておらず、前の巡回の Issue も流していない（流している Issue の本文に足しても直らない） |
| 使える | 中断・計画から外す途中・認証が切れている・すべてのアカウントが使用率の上限、のどれでもない |

メインリポジトリの設定（`sub_patrols`）で決まるサブリポジトリでは、文書の巡回を選んだもの（設定に書いていないものを含む）だけを、その設定の行数に
達したときに始める。リリースの契機と最短の間隔は、サブリポジトリの設定のままにする。前の巡回はほかの計画と共有する（`World.share_docs`。#7271）。

AI を呼ぶのは数日に 1 回なので、同時に流す数には数えない。巡回が作るか足した Issue は、サブリポジトリでも流してよい範囲へ入れ、判断へ出来事と
して渡す。目次だけの直しを作ったほかのリポジトリが計画にあれば、そのリポジトリの範囲へ入れる。
結果は計画の `DOC_LAST`（`--status` の `doc_patrol`）と計画の履歴に残す。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from ndf.domains.queue import elapsed, events, history, periodic_file
from ndf.domains.queue.doc_patrol_run import KEY
from ndf.domains.queue.patrol_rules import finish_shared, patrol_rule
from ndf.domains.queue.sub_patrols import DOCS, LINES
from ndf.domains.run import record

if TYPE_CHECKING:
    from ndf.domains.queue.sub_patrols import Patrol
    from ndf.domains.queue.world import World

# 計画のリポジトリの、流している巡回（起動した時刻と契機）と、最後に終わった巡回の結果の項目
DOC_RUN, DOC_LAST = "doc_patrol_run", KEY
FIRST = "まだ巡回していない"


def observe_docs(world: World, state: dict[str, Any], main: str, entry: dict[str, Any], paused: bool = False) -> list[str]:
    """終わった巡回の結果を計画へ反映し、流していなければ、契機に当たれば起動する。判断へ渡す出来事を返す。"""
    if entry.get(DOC_RUN) is not None:  # 前のバージョンの計画は項目を持たない
        return [] if world.doc_running(main) else _settle_doc_run(world, state, main, entry)
    used_up = state["usage"] is not None and state["usage"]["slots"] == 0
    if entry["leaving"] or paused or entry["auth"] or used_up:
        return []
    try:
        rule = patrol_rule(world, state, main, entry, DOCS)
        trigger = _due_trigger(world, main, entry) if rule is None else _claimed_trigger(world, main, entry, rule)
        if trigger is not None:
            world.doc_patrol(main, trigger)
            entry[DOC_RUN] = {"at": record.now(), "trigger": trigger}
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git のどの失敗でも、計画は止めずに次の周で決め直す
        print(f"{main} の文書を巡回するかを決められない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    return []


def _claimed_trigger(world: World, main: str, entry: dict[str, Any], rule: Patrol) -> Optional[str]:
    """メインリポジトリの設定で決まるサブリポジトリの契機の文。前の巡回をほかの計画と共有し、始めると書けたときだけ返す（#7271）。"""
    if not rule.runs or world.doc_setting(main) is None:
        return None
    shared = world.share_docs(main)
    trigger = _due_trigger(world, main, entry, rule.frequency[LINES], None if shared is None else shared.at)
    return trigger if trigger is not None and world.begin_patrol(main, DOCS, shared) else None


def _due_trigger(
    world: World, main: str, entry: dict[str, Any], lines: Optional[float] = None, shared_at: Optional[str] = None
) -> Optional[str]:
    """巡回を始める契機の文。始めないなら None。安く読めるものから順に確かめる。
    `lines` はメインリポジトリの設定で決まる行数で、達したら始める（None なら自分の設定の行数を超えたら）。`shared_at` はほかの計画と共有する前の巡回の時刻。"""
    setting = world.doc_setting(main)
    if setting is None:
        return None
    least = lines if lines is not None else setting.changed_lines + 1 if setting.changed_lines > 0 else 0
    past, last = world.doc_record(main), entry.get(DOC_LAST)
    if any(_within(at, setting.min_seconds) for at in (past and past["at"], failed_at(last), shared_at)) or _issue_running(entry, last):
        return None
    return FIRST if past is None else _changed_trigger(world, main, setting.on_release, least, past)


def failed_at(last: Optional[Mapping[str, Any]]) -> Optional[str]:
    """最後に終わった巡回 `last` が失敗なら、その時刻。"""
    return str(last["at"]) if last is not None and last["error"] is not None else None


def _changed_trigger(world: World, main: str, on_release: bool, least: float, past: dict[str, Any]) -> Optional[str]:
    """前の巡回からの変化による契機の文。`least` は巡回を始める変更の行数で、0 なら行数では始めない。"""
    lines, version = world.doc_changes(main, past["commit"])
    released = version != past["version"]
    if lines == 0:
        if released:
            world.note_doc_version(main, version)
        return None
    if on_release and released:
        return f"リリース {version}"
    return f"コードの変更 {lines} 行" if 0 < least <= lines else None


def _within(at: Optional[str], seconds: float) -> bool:
    return elapsed.looked_lately({"at": at}, seconds)


def _issue_running(entry: dict[str, Any], last: Optional[dict[str, Any]]) -> bool:
    """前の巡回の、このリポジトリの Issue を流しているか。"""
    return last is not None and any(f["number"] in entry["running"] for f in last["filed"] if f["repo"] == entry["name"])


def _settle_doc_run(world: World, state: dict[str, Any], main: str, entry: dict[str, Any]) -> list[str]:
    got, began = world.doc_result(main), entry[DOC_RUN]
    past = world.doc_record(main) if got["error"] is None else None
    finish_shared(world, main, DOCS, None if past is None else past["commit"])
    seconds = (datetime.now(timezone.utc) - datetime.fromisoformat(began["at"])).total_seconds()
    entry[DOC_RUN], entry[DOC_LAST] = None, {**got, "trigger": began["trigger"]}
    row = history.Row(history.DOC_PATROL, history.END, None, seconds, began["trigger"], got["error"], history.child_usage(got))
    history.keep_ended(entry, row)
    if got["error"] is not None:
        events.add_event(state, events.STUCK, main, KEY, str(got["error"]))
        return []
    names = {other["name"]: other for other in state["repos"].values() if not other["leaving"]}
    for filed in got["filed"]:
        planned = names.get(filed["repo"])
        if planned is not None:
            periodic_file.plan_filed(planned, [filed["number"]], wished=True)
    shown = [f"{f['repo']}#{f['number']}" for f in got["filed"]]
    return [f"文書の巡回が、直す所を {'・'.join(shown)} に載せた（ほかの Issue と同じく、待機へ入れるかを決める）"] if shown else []
