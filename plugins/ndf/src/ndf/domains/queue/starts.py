"""`ndf queue` が流す `ndf run` を選ぶ: アカウントの使用率で絞る値・起動するものの順・起動の結果の計画への写し。

アカウントの使用率（5 時間・7 日の窓。`World.usage`）は休みの読み直しのたびに読み、計画の `usage` に残す（#5891）。登録した
すべてのアカウントが上限なら、新しい `ndf run`（続きとバージョンを出すものを含む）を始めず、いちばん早いリセットの時刻を
`usage.reset_at` に出して休む。すべてが `ndf run` の呼び出しの見込みの量（中継の `relay.launch-need` の call）を残りに入れられないなら、同時に流す数を
`NEAR_SLOTS` に減らす。リセットを過ぎると窓は 0% として読まれるので、次の読み直しで止めずに続きから流す。流している `ndf run` は止めない。

止まりを判断の AI が NDF の不具合と回答したら（`ndf_bugs`）、NDF のリポジトリへ起票し（同じ題なら本文に追記）、止まった Issue の
blocked by に足して待ち行列から外す（計画の `blocked` に入り、ほかの blocked by と同じく流さない）。起票元のラベルのある Issue（`foreign`）は、
起票したリポジトリをこのマシンの計画が持てば待ち行列の先頭へ出し、持たなければ後ろに置いて、ほかに流す Issue が無くスロットが空いたときだけ
流す。起票から `queue.foreign` の秒を過ぎても開いていれば、ほかの Issue と同じ順で流す（#5897）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, Optional

from ndf.contracts import limits
from ndf.domains.queue.port import World
from ndf.domains.queue.shape import AGAIN, ANSWERS, BASE_RED, LIMITED, NEAR, RESETS, START, fix_of, locked_issues, slots_used

# ほかのリポジトリが起票した Issue を後ろに置く秒（#5897）
FOREIGN = "queue.foreign"
# 承認待ちの `ndf run` へ人の回答を渡して続きを起動する種類（`ndf run <番号> --approve`・`--reject <理由>`。#5918）。
# ほかの種類は `shape` の `AGAIN`・`START` と、バージョンの幅の `ndf run --release`
APPROVE, REJECT = "approve", "reject"
# すべてのアカウントが見込みの量を残りに入れられないときに同時に流す数
NEAR_SLOTS = 1


def throttle(rows: Sequence[Mapping[str, Any]], concurrency: int) -> Optional[dict[str, Any]]:
    """アカウントの使用率の行（`limited`・`near`・上限が戻る時刻 `reset_at` の Unix 秒）から、絞る値。絞らなければ None。

    すべてが上限なら同時に流す数は 0 で、`reset_at` はいちばん早いリセットの時刻（分からなければ None）。
    すべてが見込みの量を残りに入れられなければ `NEAR_SLOTS`（`concurrency` より大きくしない）。アカウントが無ければ絞らない。"""
    if not rows:
        return None
    if all(r["limited"] for r in rows):
        resets = [float(r[RESETS]) for r in rows if r[RESETS] is not None]
        at = datetime.fromtimestamp(min(resets)).astimezone().isoformat(timespec="minutes") if resets else None
        return {"state": LIMITED, "slots": 0, RESETS: at}
    if all(r["limited"] or r["near"] for r in rows):
        return {"state": NEAR, "slots": min(NEAR_SLOTS, concurrency), RESETS: None}
    return None


def plan_starts(state: Mapping[str, Any], world: World, resting: bool) -> list[tuple[str, int, str]]:
    """これから起動するもの。止まった `ndf run` の続き・承認の回答を渡す続き・バージョンを出す・待ち行列の先頭の順。中断の間（`resting`）と、すべてのアカウントが上限の間は空。

    バージョンを出す `ndf run --release` は、流している Issue を待たずに起動する。版上げの PR は main から切って
    バージョンの数字だけを変えるので流している PR とぶつからず、流している PR は後からマージされて次のバージョンに入る（#5938）。
    版上げが動いている間は 2 本目を起動しない。"""
    usage = state.get("usage")
    if resting or (usage is not None and usage["state"] == LIMITED):
        return []
    out: list[tuple[str, int, str]] = []
    free = (world.concurrency if usage is None else usage["slots"]) - slots_used(state)
    ready = {main: entry for main, entry in state["repos"].items() if not entry.get("auth")}  # 認証が切れたリポジトリは始めない
    for main, entry in ready.items():
        out += [(main, n, AGAIN) for n in entry[AGAIN]]
        out += [(main, a["issue"], APPROVE if a["approved"] else REJECT) for a in entry[ANSWERS]]
        free -= len(entry[ANSWERS])
        if entry["release"] and not entry[BASE_RED] and not world.releasing(main):
            out.append((main, 0, str(entry["release"])))
    later: list[tuple[str, int, str]] = []
    own = {e["name"] for e in state["repos"].values() if e["name"]}
    for main, entry in ready.items():
        if entry["leaving"] or world.releasing(main):
            continue
        skip = locked_issues(entry) | set(entry["blocked"])  # 他のマシンが流している・開いた blocked by が残る
        queue = entry["queue"]
        fix = fix_of(entry)
        # 流している ndf run はマージで待つので、スロットが空かなくても起動する
        if fix is not None and queue[:1] == [fix] and fix not in skip:
            out.append((main, fix, START))
            free, queue = free - 1, queue[1:]
        queue = [n for n in queue if n not in skip]
        mine, others = _foreign_split(entry, own)
        later += [(main, n, START) for n in queue if n in others]
        queue = [n for n in queue if n in mine] + [n for n in queue if n not in mine | others]
        for number in queue[: max(free, 0)]:
            out.append((main, number, START))
            free -= 1
    return out + later[: max(free, 0)]  # ほかのリポジトリが起票した Issue は、流す Issue が尽きてスロットが空いたときだけ


def _foreign_split(entry: Mapping[str, Any], own: set[str]) -> tuple[set[int], set[int]]:
    """起票元のラベルのある Issue を、このマシンの計画のリポジトリが起票したもの（先頭へ出す）と、ほかのリポジトリが起票して
    `queue.foreign` の秒を過ぎていないもの（後ろに置く）に分ける（#5897）。"""
    mine: set[int] = set()
    others: set[int] = set()
    now = datetime.now(timezone.utc)
    for item in entry["foreign"]:
        if item["from"] in own:
            mine.add(item["issue"])
        elif (now - datetime.fromisoformat(str(item["at"]).replace("Z", "+00:00"))).total_seconds() < limits.seconds(FOREIGN):
            others.add(item["issue"])
    return mine, others


def answer_reason(entry: Mapping[str, Any], number: int) -> Optional[str]:
    """却下の回答の理由。理由の無い却下にも、却下したことが分かる理由を渡す。"""
    found = next(a for a in entry[ANSWERS] if a["issue"] == number)
    return found["reason"] or "人が却下した（理由の記載なし）"


def settle_start(state: dict[str, Any], main: str, number: int, kind: str, failed: Optional[str]) -> dict[str, Any]:
    """起動の結果を計画へ写す（耐久ステップの出力から決まるので、回復でも同じ計画になる）。"""
    entry = state["repos"][main]
    if kind == AGAIN:
        entry[AGAIN] = [n for n in entry[AGAIN] if n != number]
        if failed is not None:
            entry["running"] = [n for n in entry["running"] if n != number]
    elif kind == START:
        entry["queue"] = [n for n in entry["queue"] if n != number]
        if failed is None:
            entry["running"].append(number)
    elif kind in (APPROVE, REJECT):  # 起動できなければ回答を捨てて止まりにする（承認を残したまま流し直さない）
        entry[ANSWERS] = [a for a in entry[ANSWERS] if a["issue"] != number]
        if failed is None:
            entry["running"].append(number)
    else:
        entry["release"] = None
    if failed is not None:
        entry["stuck"].append({"issue": number, "state": "launch", "reason": failed})
    return state
