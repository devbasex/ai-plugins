"""`ndf supervisor` が課題発見（`ndf discover --plan`。#6576）を呼ぶ時期と結果。

周ごとに次のすべてに当たるとき、キューの新しい Issue を起動して残った空きで、課題発見を子プロセスで 1 本起動する（流せる Issue を待たせない）。

| 条件 | 中身 | 設定のキー |
| --- | --- | --- |
| 止めていない | 計画からの呼び出しを設定で止めていない（人が Skill から呼ぶのは止めない） | `queue.discover_enabled` |
| きっかけ | 着手できる待機の Issue がしきい値を下回るか、前回から決まった時間がたった | `queue.discover_below`・`queue.discover_interval_seconds` |
| 最短の間隔 | 前回（人の呼び出しを含む）から最短の間隔が過ぎた。起票の無かった回（GitHub を読めずに止まった回を含む）が続くと、続いた回数だけ倍にする（上限はきっかけの時間） | `queue.discover_min_seconds` |
| 重ねない | このリポジトリで課題発見を流していない | — |

前回の時刻と起票の無かった回の続いた数は、`ndf discover` が残す回の記録（人の呼び出しでも進む）と、計画が起動した時刻の新しいほうで数える
（結果を出さずに落ちた回も、最短の間隔の中では起動し直さない）。

終わった回が起票していれば、起票した Issue を流してよい範囲へ入れ、差分の棚卸しを待たせてその番号に順位を付けさせ、判断へ出来事として渡す。
判断はほかの Issue と同じく、その Issue を待機へ入れるかを決める。終わった回は、その 1 行と、起票した Issue の観点ごとの数と割合の 1 行を
人への知らせ（Slack）で 1 回知らせる（#6602）。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from ndf.core import settings
from ndf.domains.queue import discover_run, events, history, stocktake
from ndf.domains.queue.scope import INSIDE, SCOPE
from ndf.domains.queue.shape import (
    DISCOVER_LAST,
    DISCOVER_RANKS,
    DISCOVER_RUN,
    RETRYING,
    RUNNING,
    STOCKTAKE_RUN,
    discovering,
    last_result,
    retry_text,
    tried,
)
from ndf.domains.run import discovered, upgrade

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 起動の種類・項目の種類（`--status` の items の kind）・名前（サブコマンドの名前と同じ）
KIND = discover_run.TOOL
# 終わった回を人へ知らせる種類（`ndf notify` の kind）
NOTICE = "done"
# 呼ぶ時期の設定（`ndf discover` の側が持つ。計画の外の口からも読む）
Timing, timing_of = discover_run.Timing, discover_run.timing_of


def gap(timing: Timing, empty: int) -> float:
    """最短の間隔の秒。起票の無かった回が `empty` 回続いたら、その回数だけ倍にする（上限はきっかけの時間）。"""
    return min(timing.min_seconds * 2 ** max(empty, 0), timing.interval)


def _last_launch_or_run(*stamps: Optional[str]) -> Optional[datetime]:
    got = [datetime.fromisoformat(s) for s in stamps if s]
    return max(got) if got else None


def discover_reason(timing: Timing, record: Mapping[str, Any], launched: Optional[str], ready: int, now: datetime) -> Optional[str]:
    """呼ぶ理由。呼ばなければ None。`record` は `ndf discover` の回の記録、`launched` は計画が最後に起動した時刻、`ready` は着手できる待機の Issue の数。"""
    if not timing.enabled:
        return None
    last = _last_launch_or_run(record["at"], launched)
    since = float("inf") if last is None else (now - last).total_seconds()
    if since < gap(timing, int(record["empty"])):
        return None
    if ready < timing.below:
        return f"着手できる待機の Issue が {ready} 件で、しきい値 {timing.below} 件を下回った"
    if since >= timing.interval:
        return f"前回から {timing.interval:g} 秒がたった" if last is not None else "まだ課題発見を流していない"
    return None


def launched_at(entry: Mapping[str, Any]) -> Optional[str]:
    """計画が最後に課題発見を起動した（か起動に失敗した）時刻。"""
    last = entry.get(DISCOVER_LAST)
    return None if last is None else str(last["at"])


def discover_startable(main: str, entry: Mapping[str, Any], world: World, ready: int) -> bool:
    """課題発見を起動するか（空きの数は呼び手が見る）。流していれば 2 本目を起動しない。設定か記録を読めなければ起動しない。"""
    if entry["leaving"] or discovering(entry) or world.discovering(main):
        return False
    try:
        timing, record = world.discover_timing(main), world.discover_record(main)
    except (settings.SettingsError, OSError, ValueError) as exc:  # 設定と記録の誤り: 計画は止めずに課題発見だけを起動しない
        print(f"{main} の課題発見の時期を決められない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return False
    return discover_reason(timing, record, launched_at(entry), ready, datetime.now(timezone.utc)) is not None


def settle_discover_launch(state: dict[str, Any], main: str, failed: Optional[str]) -> None:
    """起動の結果を計画へ写す。起動できなければ理由を結果と事象に残す（最短の間隔の後にまた起動する）。"""
    entry = state["repos"][main]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if failed is None:
        entry[DISCOVER_RUN] = {"state": RUNNING, "at": now}
        return
    entry[DISCOVER_RUN] = None
    error = f"課題発見を起動できない: {failed}"
    last = {"at": now, "filed": [], "dropped": [], "private": 0, "error": error}
    entry[DISCOVER_LAST] = {**last, **tried(entry.get(DISCOVER_LAST), error, upgrade.OWN_VERSION)}
    events.add_event(state, events.STUCK, main, KIND, entry[DISCOVER_LAST]["error"])


def observe_discover(world: World, state: dict[str, Any], main: str, entry: dict[str, Any]) -> list[str]:
    """終わった課題発見の結果を読み、起票した Issue を範囲へ入れて順位を付ける棚卸しを待たせる。判断へ渡す出来事を返す。"""
    happened: list[str] = []
    if discovering(entry) and not world.discovering(main):
        got = world.discover_result(main)
        history.note_end(entry, KIND, None, got["error"], history.child_usage(got))
        entry[DISCOVER_RUN] = None
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        entry[DISCOVER_LAST] = {"at": at, **got, **tried(entry.get(DISCOVER_LAST), got["error"], upgrade.OWN_VERSION)}
        events.add_event(state, events.STUCK if got["error"] else events.DISCOVERED, main, KIND, discover_text(got))
        _notify_ended(world, main, got)
        filed = [int(n) for n in got["filed"]]
        for number in filed:
            _put_in_scope(world, main, entry, number)
        kept = entry[DISCOVER_RANKS] if DISCOVER_RANKS in entry else []  # 前の形の計画には項目が無い
        entry[DISCOVER_RANKS] = sorted({*kept, *filed})
        if filed:
            happened.append(f"課題発見が {'・'.join(f'#{n}' for n in filed)} を起票した（ほかの Issue と同じく、待機へ入れるかを決める）")
    _settle_by_hand(world, main, entry)
    _rank_filed(world, main, entry)
    return happened


def _settle_by_hand(world: World, main: str, entry: dict[str, Any]) -> None:
    """最後の回が失敗で、その後に `ndf discover`（人の呼び出しを含む）が結果を出して終わっていれば、その回で失敗の記録を替える（#6633）。"""
    last = entry.get(DISCOVER_LAST)
    if last is None or last["error"] is None:
        return
    try:
        at = world.discover_record(main)["at"]
    except (OSError, ValueError) as exc:  # 記録の誤り: 読めなければ失敗の記録を残し、次の周で読み直す
        print(f"{main} の課題発見の回の記録を読めない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return
    if at is None or datetime.fromisoformat(at) <= datetime.fromisoformat(str(last["at"])):
        return
    said = f"課題発見が {at} に結果を出して終わったので、前の失敗の記録を替えた"
    entry[DISCOVER_LAST] = {
        "at": at,
        "filed": [],
        "dropped": [],
        "private": 0,
        "error": None,
        "summary": said,
        **tried(None, None, upgrade.OWN_VERSION),
    }


def _notify_ended(world: World, main: str, got: Mapping[str, Any]) -> None:
    """終わった回の 1 行と、起票した Issue の観点ごとの数と割合の 1 行（読めた回だけ）を人へ知らせる。止まった回は止まりの知らせに任せる。"""
    if got["error"] is not None:
        return
    counts = got.get(discover_run.COUNTS)  # 前のバージョンの結果と、数を読めなかった回には無い
    text = discover_text(got) + (f"\n{discovered.counts_line(counts)}" if counts else "")
    try:
        world.notify(main, NOTICE, text)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 知らせの失敗で計画を止めない
        print(f"{main} の課題発見の結果を知らせられない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def _put_in_scope(world: World, main: str, entry: dict[str, Any], number: int) -> None:
    """起票した Issue を流してよい範囲へ入れる（範囲を決めていなければ計画の範囲の中にだけ足す）。"""
    try:
        if entry.get(SCOPE) is not None:
            world.put_in_scope(main, number, entry[SCOPE])
    except Exception as exc:  # noqa: BLE001 外部コマンド: 範囲へ入れられなくても、ほかの Issue と計画は続ける
        print(f"{main} の #{number} を流してよい範囲へ入れられない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return
    entry[INSIDE] = sorted({*entry[INSIDE], number})


def _rank_filed(world: World, main: str, entry: dict[str, Any]) -> None:
    """順位を付けさせる番号があり、待たせている・流している棚卸しが無ければ、今の先頭を起点に差分の棚卸しを待たせる。"""
    if not entry.get(DISCOVER_RANKS) or entry.get(STOCKTAKE_RUN) is not None or entry["leaving"]:
        return
    try:
        head = world.head(main)
    except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、計画は止めずに次の周で待たせ直す
        print(f"{main} の課題発見の後の棚卸しの起点を測れない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return
    shown = "・".join(f"#{n}" for n in entry[DISCOVER_RANKS])
    entry[STOCKTAKE_RUN] = stocktake.due_row(head, f"課題発見が {shown} を起票したので、順位を付ける")


def discover_text(got: Mapping[str, Any]) -> str:
    """終わった回の 1 文。"""
    if got["error"] is not None:
        return str(got["error"])
    return str(got["summary"])


def discover_items(main: str, entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`--status` の課題発見の項目: 流している課題発見と、最後に終わった回の 1 行。失敗した回は、続けて決めた回数失敗するまで止まりでなく
    流し直す（`RETRYING`）として出し、前のバージョンで起きた失敗は出さない（#6633）。"""
    items = []
    if discovering(entry):
        items.append(
            {
                "kind": KIND,
                "name": KIND,
                "repo": main,
                "result": "running",
                "reason": f"課題発見を流している（{entry[DISCOVER_RUN]['at']} から）",
            }
        )
    if (last := entry.get(DISCOVER_LAST)) is not None and (shown := last_result(last, upgrade.OWN_VERSION)) is not None:
        said = discover_text(last)
        reason = retry_text(last, "次の空きで課題発見を", said) if shown == RETRYING else said
        items.append({"kind": KIND, "name": KIND, "repo": main, "result": shown, "reason": reason})
    return items
