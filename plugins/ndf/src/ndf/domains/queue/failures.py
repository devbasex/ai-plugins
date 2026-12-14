"""`ndf queue` の同じ失敗の数え方: 止まりを種類ごとに数え、続いたら原因の Issue を起票してその種類を流すのをやめる。

同じ種類の失敗（同じ工程・同じ理由の止まり）が `queue.same_failures` 回続いたら、その種類で止まった Issue を待ち行列へ戻さず、
原因の Issue を 1 件だけ起票して計画の `repeated` に残す（#5893）。種類の違う Issue は流し続ける。人が `ndf run --stop` で止めたものは
失敗ではないので、止まりとして判断へ渡すだけで数えない。前のバージョンが数えた分は計画から外す（`forget_user_stops`。#6017）。

NDF の新しいバージョンのための止まりも失敗ではない。前のバージョンの `ndf queue` が同じ失敗として数えた分は計画から外す
（`release_version_stops`。#5966）。
"""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Optional

from ndf.domains.queue.shape import FAILURES, REPEATED, VERIFYING, held_here, repeated_issues
from ndf.domains.run import halt

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 前のバージョンの `ndf queue` が失敗として計画に残した、新しいバージョンのための止まりの理由（`flow.Relaunch` の文）
_VERSION_STOP = re.compile(r"NDF の新しいバージョン \S+ がある（動いているのは ")


def _same_failure_key(step: Optional[str], reason: Optional[str]) -> str:
    """失敗の種類（同じ工程・同じ理由）。"""
    return f"{step}: {reason}"


def count_failure(world: World, main: str, entry: dict[str, Any], number: int, step: Optional[str], reason: Optional[str]) -> list[str]:
    """止まりを種類ごとに数え、`queue.same_failures` 回に達したら原因の Issue を 1 件だけ起票する。判断へ渡す出来事を返す。"""
    kind = _same_failure_key(step, reason)
    repeated = entry[REPEATED]
    for item in repeated:
        if item["kind"] == kind:  # 起票済みの種類: 止まった Issue を加えるだけ
            item["issues"] = sorted({*item["issues"], number})
            return []
    failures = entry[FAILURES]
    failures.setdefault(kind, []).append(number)
    limit = int(world.limits(main)["same_failures"])
    if len(failures[kind]) < limit:
        return []
    issues = sorted(set(failures[kind]))
    try:
        cause = world.umbrella(main, _cause_title(kind), _cause_body(step, reason, failures[kind], limit))
    except Exception as exc:  # noqa: BLE001 外部コマンド: 起票できなければ数を残し、次の止まりで起票し直す
        return [f"同じ失敗（{kind}）が {limit} 回続いたが、原因の Issue を起票できない: {exc}"]
    del failures[kind]
    repeated.append({"kind": kind, "step": step, "reason": reason, "issues": issues, "cause": cause})
    numbers = " ".join(f"#{n}" for n in issues)
    message = f"同じ失敗（{kind}）が {limit} 回続いた。{numbers} を流すのをやめ、原因の Issue #{cause} を起票した"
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


def _cause_title(kind: str) -> str:
    return f"ndf queue: 同じ失敗が続いた（{kind[:80]}）"


def _cause_body(step: Optional[str], reason: Optional[str], stops: Sequence[int], limit: int) -> str:
    listed = "\n".join(f"- #{n}" for n in stops)
    return (
        f"同じ工程・同じ理由の止まりが {limit} 回続いたので、ndf queue はこの種類で止まった Issue を流すのをやめた（#5893）。\n\n"
        f"- 工程: {step}\n- 理由: {reason}\n\n## 止まった Issue（止まった順）\n\n{listed}\n"
    )
