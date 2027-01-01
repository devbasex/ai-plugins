"""`ndf supervisor --wait`: 計画を見守る会話（オーガナイザー）が背景で打ち、急ぐ事象か、ためた急がない事象で戻る待ち（#5980・#8003）。

計画の記録を `queue.wait` の間隔で読み直し、番号 `--after` より後に急ぐ事象（`events.is_urgent`）が出るか、スーパーバイザーが
居なくなれば、すぐに戻る。急がない事象だけなら、前に会話へ渡してから `queue.wait` の秒を過ぎるまでためて、1 回で返す。1 件もたまって
いなければ、秒を過ぎても戻らない（会話を起床させない）。戻るたびに前の待ちからの変化（番号より後のすべての事象）と、次に打つ待ち（`next`）を
返し、流している Issue と回答を待つ質問は、前に渡したもの（`queue_window.TOLD`）から変わった分だけを出す。何も進めず、外の口も読まない。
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
from ndf.domains.queue import ask_target, events, operations, plan
from ndf.domains.relay import queue_window
from ndf.domains.run import spend
from ndf.domains.queue.shape import (
    APPROVALS,
    CONTINUES,
    RELEASE_ASK,
    RELEASE_RUN,
    REPEATED,
    VERIFYING,
    WAITING,
    initial,
    open_asks,
    release_state,
)

LIMIT = "queue.wait"
# 次の待ちを打つサブコマンドの名前（`ndf supervisor`。SSOT は `cli.COMMANDS`）
TOOL_NAME = cli.tool_of("ndf.domains.queue.cli")
# 戻った理由: 急ぐ事象・ためた急がない事象をまとめる間隔・スーパーバイザーが居ない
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
    """待ちの終わりに読んだ計画。`found` は番号 `after` より後の事象、`last` は最後の番号、`told` は `after` までを渡したときに伝えたもの
    （`queue_window.told_at`。分からなければ None）。"""

    state: dict[str, Any]
    found: list[dict[str, Any]]
    after: int
    last: int
    why: str
    told: Optional[Mapping[str, Any]] = None


def _read(folder: Path) -> dict[str, Any]:
    found = plan.last_cycle(folder)
    return found.data if found is not None and found.data else initial()


def following_wait(after: int) -> dict[str, Any]:
    """番号 `after` の後から待つコマンド。"""
    return result.command(TOOL_NAME, "--wait", "--after", str(after))


def first_unread(folder: Path) -> int:
    """新しい窓口が待ち始める番号。前の窓口へ渡していない人の回答があれば、その手前（#7633）。無ければ最後の番号。"""
    state, window = _read(folder), queue_window.last_window(folder)
    if window is not None:
        for event in events.events_of(state):
            if event["seq"] > window["after"] and event["kind"] in events.REPLIED:
                return int(event["seq"]) - 1
    return events.last_number(state)


def first_wait(folder: Path) -> dict[str, Any]:
    """最初の待ちのコマンド。窓口へ渡していない人の回答があれば、その手前から待つ（#7729）。"""
    return following_wait(first_unread(folder))


def wait_events(folder: Path, after: Optional[int], alive: Callable[[], bool]) -> Seen:
    """急ぐ事象が出る・スーパーバイザーが居なくなる・急がない事象がたまったまま、前に渡してからまとめる間隔を過ぎる、のどれかまで読み直す。

    `after` を省けば今の最後の番号から待つ。計画の記録が作り直されて番号が戻っていれば、今の最後の番号から待つ。"""
    started, seconds, told = time.monotonic(), limits.seconds(LIMIT), None
    first = True
    while True:
        running = alive()  # 先に確かめる。居なくなる直前に書いた事象を読み落とさない
        state = _read(folder)
        last = events.last_number(state)
        after = last if after is None else min(after, last)
        if first:  # 会話が話している間に待ちが張り直されても、まとめる間隔は前に渡した時刻から数える
            told, first = queue_window.told_at(folder, after), False
            seconds -= 0 if told is None else max(0, time.time() - told["at"])
        found = [e for e in events.events_of(state) if e["seq"] > after]
        if not running:
            return Seen(state, found, after, last, GONE, told)
        if any(events.is_urgent(e) for e in found):
            return Seen(state, found, after, last, EVENT, told)
        left = started + seconds - time.monotonic()
        if left <= 0 and any(e["kind"] != events.JUDGED for e in found):
            return Seen(state, found, after, last, TIMEOUT, told)
        interval = limits.value(LIMIT, "interval")
        time.sleep(min(interval, left) if left > 0 else interval)


def _issue_key(main: str, number: int) -> str:
    return f"{main}#{number}"


def told_of(state: Mapping[str, Any]) -> dict[str, list[str]]:
    """待ちの結果が会話へ伝える、流している Issue と回答を待つ質問の識別子。次の待ちが、変わった分だけを出すために比べる（#8003）。"""
    running, asks = [], []
    for main, entry in state["repos"].items():
        running += [_issue_key(main, n) for n in entry["running"]]
        asks += [
            f"{kind}|{main}#{key(a)}"
            for kind, rows, key in (
                ("ask", open_asks(entry), ask_target.ask_key),
                (APPROVALS, entry[APPROVALS], ask_target.approval_key),
            )
            for a in rows
        ]
        asks += [f"{RELEASE_ASK}|{main}"] if entry[RELEASE_ASK] is not None else []
        asks += [f"{RELEASE_RUN}|{main}"] if release_state(entry) == WAITING else []
    return {"running": running, "asks": asks}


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
        count = {k: event[k] for k in (events.NOT_RESUMED,) if k in event}  # 前のバージョンの事象は持たない
        return {"kind": event["name"], "name": event["name"], "result": event["kind"], "reason": event["reason"], **count}
    if event["kind"] == events.MAIN_DIR_BEHIND:
        return {"kind": events.MAIN_DIR, "name": event["repo"], **repo, "result": event["kind"], "reason": event["reason"]}
    released = event["kind"] in (events.RELEASED, events.ASKING, events.STUCK)
    kind = "issue" if event["name"].startswith("#") else "release" if released else "queue"
    more = {k: event[k] for k in ("title", operations.KEY) if k in event}  # Issue の題と、運用の Issue の次の手順（#7175）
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
        names = [_shown_name(e) + (f"（{e['title']}）" if "title" in e else "") for e in seen.found if e["kind"] == kind]
        if names:
            parts.append(f"{label}: {' '.join(dict.fromkeys(names))}")
    told = (events.CONNECTION_BACK, events.IDLE, events.PAUSED, events.STOCKTAKE, events.DISCOVERED, events.EFFECT_MEASURED)
    parts += [e["reason"] for e in seen.found if e["kind"] in told]
    changed = "。".join(parts) if parts else "前の待ちから変化は無い"
    now = f"流している {metrics['running']} 件・キュー {metrics['queued']} 件"
    if seen.told is None or set(seen.told["asks"]) != set(metrics[queue_window.TOLD]["asks"]):  # 前と同じ質問は繰り返さない
        now += f"・回答を待つ質問 {metrics['asking']} 件"
    gone = "計画を回しているプロセスが居ない（ndf supervisor --detach で回し直す）。" if seen.why == GONE else ""
    return f"{gone}{changed}。今は{now}"


def wait_result(tool: str, seen: Seen) -> dict[str, Any]:
    """状況報告の結果 JSON。スーパーバイザーが居なければ、待っても何も起きないので `next` は null。"""
    entries = list(seen.state["repos"].values())
    told = told_of(seen.state)
    metrics = {
        "woke_by": seen.why,
        "after": seen.after,
        "last_seq": seen.last,
        "running": sum(len(e["running"]) for e in entries),
        "queued": sum(len(e["queue"]) for e in entries),
        "asking": len(told["asks"]),
        queue_window.TOLD: told,
        # 前のバージョンが書いた事象には、従量の額とトークンの量が無いので 0 と数える（#6351）
        **spend.total({**spend.charged(None, spend.Spend()), **e} for e in seen.found),
    }
    items = [_item(e) for e in seen.found if e["kind"] != events.JUDGED]
    items += [
        {"kind": "issue", "name": f"#{n}", "repo": main, "result": "running", "reason": None}
        for main, entry in seen.state["repos"].items()
        for n in entry["running"]
        if seen.told is None or _issue_key(main, n) not in seen.told["running"]  # 前に渡した後に加わったものだけ（#8003）
    ]
    following = None if seen.why == GONE else following_wait(seen.last)
    return result.result(tool, result.OK, _summary(seen, metrics), items=items, metrics=metrics, next=following)
