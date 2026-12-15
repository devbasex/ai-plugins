"""`ndf queue` の同じ失敗の数え方: 止まりを種類ごとに数え、続いたらその種類を流すのをやめて人に知らせる。

同じ種類の失敗（同じ工程・同じ理由の止まり。時刻・所要時間など実行ごとに変わる値は除いて比べる）が `queue.same_failures` 回続いたら、その種類で止まった Issue を待ち行列へ戻さず、
計画の `repeated` に残す（#5893）。続いたことだけでは原因が NDF のコードにあると確かめられないので、Issue は起票しない
（起票は `ndf_bug`。#6075）。種類の違う Issue は流し続ける。人が `ndf run --stop` で止めたものは
失敗ではないので、止まりとして判断へ渡すだけで数えない。前のバージョンが数えた分は計画から外す（`forget_user_stops`。#6017）。

NDF の新しいバージョンのための止まりも失敗ではない。前のバージョンの `ndf queue` が同じ失敗として数えた分は計画から外す
（`release_version_stops`。#5966）。
"""

from __future__ import annotations

import re
import sys
from typing import TYPE_CHECKING, Any, Optional

from ndf.domains.queue.shape import FAILURES, REPEATED, VERIFYING, held_here, repeated_issues
from ndf.domains.run import halt

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 前のバージョンの `ndf queue` が失敗として計画に残した、新しいバージョンのための止まりの理由（`flow.Relaunch` の文）
_VERSION_STOP = re.compile(r"NDF の新しいバージョン \S+ がある（動いているのは ")
# 実行ごとに変わる値（色の制御文字・日時・時刻・大きさ・所要時間）と、比べるときの置き換え。上から順に置き換える（#6245）
_VARYING = (
    (re.compile(r"\x1b\[[0-9;?]*[A-Za-z]"), ""),
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"), "<日時>"),
    (re.compile(r"\b\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:\s?[AaPp][Mm])?"), "<時刻>"),
    (re.compile(r"~?\d+(?:\.\d+)?\s?(?:bytes?|[KMGT]i?B|B)\b"), "<大きさ>"),
    (re.compile(r"\b\d+(?:\.\d+)?\s?(?:ns|µs|us|ms|s|m|h)\b"), "<所要時間>"),
)


def _steady(reason: Optional[str]) -> Optional[str]:
    """理由 `reason` から、実行ごとに変わる値を除いた文。"""
    if reason is None:
        return None
    for pattern, put in _VARYING:
        reason = pattern.sub(put, reason)
    return reason


def _same_failure_key(step: Optional[str], reason: Optional[str]) -> str:
    """失敗の種類（同じ工程・実行ごとに変わる値を除いて同じ理由）。"""
    return f"{step}: {_steady(reason)}"


def count_failure(world: World, main: str, entry: dict[str, Any], number: int, step: Optional[str], reason: Optional[str]) -> list[str]:
    """止まりを種類ごとに数え、`queue.same_failures` 回に達したらその種類を流すのをやめる。判断へ渡す出来事を返す。"""
    kind = _same_failure_key(step, reason)
    repeated = entry[REPEATED]
    for item in repeated:
        if item["kind"] == kind:  # 流すのをやめた種類: 止まった Issue を加えるだけ
            item["issues"] = sorted({*item["issues"], number})
            return []
    failures = entry[FAILURES]
    failures.setdefault(kind, []).append(number)
    limit = int(world.limits(main)["same_failures"])
    if len(failures[kind]) < limit:
        return []
    issues = sorted(set(failures.pop(kind)))
    repeated.append({"kind": kind, "step": step, "reason": reason, "issues": issues})
    message = f"同じ失敗（{kind}）が {limit} 回続いた。{' '.join(f'#{n}' for n in issues)} を流すのをやめた"
    print(message, file=sys.stderr, flush=True)
    return [message]


def release_version_stops(entry: dict[str, Any]) -> None:
    """新しいバージョンのための止まりを失敗の数と流すのをやめた種類から外し、止めていた Issue を待ち行列の先頭へ戻す（#5966）。"""
    entry[FAILURES] = {kind: stops for kind, stops in entry[FAILURES].items() if not _VERSION_STOP.search(kind)}
    freed = {n for r in entry[REPEATED] if _VERSION_STOP.search(r["kind"]) for n in r["issues"]}
    freed |= {s["issue"] for s in entry["stuck"] if _VERSION_STOP.search(str(s["reason"]))}
    if not freed:
        return
    entry[REPEATED] = [r for r in entry[REPEATED] if not _VERSION_STOP.search(r["kind"])]
    entry["stuck"] = [s for s in entry["stuck"] if not _VERSION_STOP.search(str(s["reason"]))]
    held = {*held_here(entry), *repeated_issues(entry), *(v["issue"] for v in entry[VERIFYING])}
    entry["queue"] = [*sorted(freed - held), *entry["queue"]]


def forget_user_stops(entry: dict[str, Any]) -> None:
    """人の `ndf run --stop` による止まりを、失敗の数と流すのをやめた種類から外す。人が意図して止めたので待ち行列へは戻さず、
    判断が入れたときに流す（#6017）。"""
    entry[FAILURES] = {kind: stops for kind, stops in entry[FAILURES].items() if not kind.endswith(_same_failure_key("", halt.REASON))}
    entry[REPEATED] = [r for r in entry[REPEATED] if r["reason"] != halt.REASON]
