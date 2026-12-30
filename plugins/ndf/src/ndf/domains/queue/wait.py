"""`ndf supervisor --wait`: 計画を見守る会話（オーガナイザー）が背景で打ち、知らせる事象か上限の秒で戻る待ち（#5980）。

計画の記録を `queue.wait` の間隔で読み直し、番号 `--after` より後に待ちを終える事象（`events.WAKE`）が出るか、スーパーバイザーが
居なくなれば、すぐに戻る。何も起きなければ上限の秒で戻る。上限は、会話がプロンプトのキャッシュの寿命（1 時間）の内で報告するための値で、
戻るたびに前の待ちからの変化（番号より後のすべての事象）と、次に打つ待ち（`next`）を返す。何も進めず、外の口も読まない。
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import cli
from ndf.contracts import limits, result
from ndf.core import tracker
from ndf.domains.ask.files import REPORT
from ndf.domains.queue import events, operations, plan
from ndf.domains.relay import queue_window
from ndf.domains.run import spend
from ndf.domains.queue.shape import APPROVALS, CONTINUES, RELEASE_ASK, REPEATED, VERIFYING, WAITING, initial, open_asks, release_state

LIMIT = "queue.wait"
# 次の待ちを打つサブコマンドの名前（`ndf supervisor`。SSOT は `cli.COMMANDS`）
TOOL_NAME = cli.tool_of("ndf.domains.queue.cli")
# 戻った理由: 知らせる事象・上限の秒・スーパーバイザーが居ない
EVENT, TIMEOUT, GONE = "event", "timeout", "gone"
# 棚卸しの事象が持つ結果の値（直した件数・閉じた件数・人の判断待ち。#6439）
STOCKTAKE_KEYS = frozenset({"fixed", "closed", "pending"})
# 事象の `name` のうち、Issue か PR の番号
_NUMBER = re.compile(r"#[0-9]+")
# 要約に並べる事象の種類と見出し
_LABELS = (
    (events.RELEASED, "出したバージョン"),
    (events.DONE, "終わった"),
    (VERIFYING, "マージしたが確かめ待ち"),
    (CONTINUES, "マージしたが続きがある（残りの件数は reason）"),
    (events.STUCK, "止まった"),
    (REPEATED, "同じ失敗が続いた（止まった Issue は reason）"),
    (events.NDF_BUG, "NDF の不具合として起票した"),
    (events.FILED_OUTSIDE, "範囲の外に起票した（理由は reason）"),
    (events.ESCALATED, "オーガナイザーへ上げた（中身は reason）"),
    (events.HANDED, "渡された運用の Issue（次の手順は reason）"),
    (events.OPERATION_ANSWERED, "運用の Issue のリクエストに回答が来た（中身は reason）"),
    (events.HUMAN_ANSWERED, f"人の回答が届いた（中身は reason。{REPORT}）"),
    (events.THEME_HELD, "テーマの残りを待たせている（理由と件数は reason）"),
    (events.RERUN_WANTED, "止めた理由が無くなった（流し直しの頼みは reason）"),
    (events.MAIN_DIR_BEHIND, "メインディレクトリが遅れたまま（理由・遅れの数・塞いでいるファイルは reason）"),
    (events.OUT_OF_SCOPE, "範囲外の不具合か改善を見つけた（起票するかを決める。中身は reason）"),
    (events.ASKING, "人に問う"),
    (events.HUMAN_WORK, "人の作業待ち"),
    (events.WISH_REFUSED, "断った要望（理由は reason）"),
    (events.WISH_REFLECTED, "反映した要望（失敗した操作があれば reason）"),
)


class Seen(NamedTuple):
    """待ちの終わりに読んだ計画。`found` は番号 `after` より後の事象、`last` は最後の番号。"""

    state: dict[str, Any]
    found: list[dict[str, Any]]
    after: int
    last: int
    why: str


def _read(folder: Path) -> dict[str, Any]:
    found = plan.last_cycle(folder)
    return found.data if found is not None and found.data else initial()


def following_wait(after: int) -> dict[str, Any]:
    """番号 `after` の後から待つコマンド。"""
    return result.command(TOOL_NAME, "--wait", "--after", str(after))


def newest_seq(folder: Path) -> int:
    """今の計画の最後の事象の番号。"""
    return events.last_number(_read(folder))


def first_unread(folder: Path) -> int:
    """新しい窓口が待ち始める番号。前の窓口へ渡していない人の回答があれば、その手前（#7633）。無ければ最後の番号。"""
    state, window = _read(folder), queue_window.last_window(folder)
    if window is not None:
        for event in events.events_of(state):
            if event["seq"] > window["after"] and event["kind"] in events.REPLIED:
                return int(event["seq"]) - 1
    return events.last_number(state)


def first_wait(folder: Path) -> dict[str, Any]:
    """今の計画の最後の事象の後から待つ、最初の待ちのコマンド。"""
    return following_wait(newest_seq(folder))


def wait_events(folder: Path, after: Optional[int], alive: Callable[[], bool]) -> Seen:
    """知らせる事象が出る・スーパーバイザーが居なくなる・上限の秒を過ぎるのどれかまで読み直す。

    `after` を省けば今の最後の番号から待つ。計画の記録が作り直されて番号が戻っていれば、今の最後の番号から待つ。"""
    end = time.monotonic() + limits.seconds(LIMIT)
    while True:
        running = alive()  # 先に確かめる。居なくなる直前に書いた事象を読み落とさない
        state = _read(folder)
        last = events.last_number(state)
        after = last if after is None else min(after, last)
        found = [e for e in events.events_of(state) if e["seq"] > after]
        if not running:
            return Seen(state, found, after, last, GONE)
        if any(e["kind"] in events.WAKE for e in found):
            return Seen(state, found, after, last, EVENT)
        if (left := end - time.monotonic()) <= 0:
            return Seen(state, found, after, last, TIMEOUT)
        time.sleep(min(limits.value(LIMIT, "interval"), left))


def _item(event: Mapping[str, Any]) -> dict[str, Any]:
    repo = {} if event["repo"] is None else {"repo": event["repo"]}
    if STOCKTAKE_KEYS <= event.keys():  # 棚卸しの結果（#6439）
        found = {k: event[k] for k in STOCKTAKE_KEYS}
        result = events.DONE if event["kind"] == events.STOCKTAKE else event["kind"]
        return {"kind": events.STOCKTAKE, "name": event["name"], **repo, "result": result, "reason": event["reason"], **found}
    if event["kind"] in events.WISHES:  # 要望の結果。name は要望の文（#6486）
        placed = {events.POSITIONS: event[events.POSITIONS]} if events.POSITIONS in event else {}  # 前のバージョンの事象は持たない
        return {"kind": "wish", "name": event["name"], **repo, "result": events.WISHES[event["kind"]], "reason": event["reason"], **placed}
    if event["kind"] == events.CONNECTION_BACK:
        return {"kind": event["name"], "name": event["name"], "result": event["kind"], "reason": event["reason"]}
    if event["kind"] == events.MAIN_DIR_BEHIND:
        return {"kind": events.MAIN_DIR, "name": event["repo"], **repo, "result": event["kind"], "reason": event["reason"]}
    released = event["kind"] in (events.RELEASED, events.ASKING, events.STUCK)
    kind = "issue" if event["name"].startswith("#") else "release" if released else "queue"
    more = {k: event[k] for k in ("title", operations.KEY)} if operations.KEY in event else {}  # 運用の Issue の題と次の手順（#7175）
    return {"kind": kind, "name": event["name"], **repo, "result": event["kind"], "reason": event["reason"], **more}


def _shown_name(event: Mapping[str, Any]) -> str:
    """事象の `name` を、人が読む文に書く形。Issue の番号だけを管理先の書き方にし、PR の番号・要望の文・バージョンなどはそのまま（#7219）。"""
    name = str(event["name"])
    if event["repo"] is None or event["kind"] in events.WISHES or events.PULL in event or not _NUMBER.fullmatch(name):
        return name
    return tracker.shown_ref(event["repo"], int(name[1:]))


def _summary(seen: Seen, metrics: Mapping[str, Any]) -> str:
    """利用者への短い報告にそのまま使える要約。"""
    parts = []
    for kind, label in _LABELS:
        names = [_shown_name(e) for e in seen.found if e["kind"] == kind]
        if names:
            parts.append(f"{label}: {' '.join(dict.fromkeys(names))}")
    told = (events.CONNECTION_BACK, events.IDLE, events.PAUSED, events.STOCKTAKE, events.DISCOVERED)
    parts += [e["reason"] for e in seen.found if e["kind"] in told]
    changed = "。".join(parts) if parts else "前の待ちから変化は無い"
    now = f"流している {metrics['running']} 件・キュー {metrics['queued']} 件・回答を待つ質問 {metrics['asking']} 件"
    gone = "計画を回しているプロセスが居ない（ndf supervisor --detach で回し直す）。" if seen.why == GONE else ""
    return f"{gone}{changed}。今は{now}。この間の判断の使用量 {metrics[spend.USED]}"


def wait_result(tool: str, seen: Seen) -> dict[str, Any]:
    """状況報告の結果 JSON。スーパーバイザーが居なければ、待っても何も起きないので `next` は null。"""
    entries = list(seen.state["repos"].values())
    metrics = {
        "woke_by": seen.why,
        "after": seen.after,
        "last_seq": seen.last,
        "running": sum(len(e["running"]) for e in entries),
        "queued": sum(len(e["queue"]) for e in entries),
        "asking": sum(
            len(open_asks(e)) + len(e[APPROVALS]) + (e[RELEASE_ASK] is not None) + (release_state(e) == WAITING) for e in entries
        ),
        # 前のバージョンが書いた事象には、従量の額とトークンの量が無いので 0 と数える（#6351）
        **spend.total({**spend.charged(None, spend.Spend()), **e} for e in seen.found),
    }
    items = [_item(e) for e in seen.found if e["kind"] != events.JUDGED]
    items += [
        {"kind": "issue", "name": f"#{n}", "repo": main, "result": "running", "reason": None}
        for main, entry in seen.state["repos"].items()
        for n in entry["running"]
    ]
    following = None if seen.why == GONE else following_wait(seen.last)
    return result.result(tool, result.OK, _summary(seen, metrics), items=items, metrics=metrics, next=following)
