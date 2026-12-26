"""`ndf supervisor` の同じ失敗の数え方: 止まりを種類ごとに数え、続いたらその種類を流すのをやめて人に知らせる。

同じ種類の失敗（同じ工程・同じ理由の止まり。時刻・所要時間など実行ごとに変わる値は除いて比べる）が `queue.same_failures` 回続いたら、その種類で止まった Issue をキューへ戻さず、
計画の `repeated` に残す（#5893）。1 つの Issue だけで続く間は共通の原因とみなさず、レフェリーの回数（`referee.TRIES`）で扱う（#7331）。続いたことだけでは原因が NDF のコードにあると確かめられないので、Issue は起票しない
（起票は `ndf_bug`。#6075）。種類の違う Issue は流し続ける。人が `ndf run --stop` で止めたものは
失敗ではないので、止まりとして判断へ渡すだけで数えない。前のバージョンが数えた分は計画から外す（`forget_user_stops`。#6017）。

NDF の新しいバージョンのための止まりも失敗ではない。前のバージョンの `ndf supervisor` が同じ失敗として数えた分は計画から外す
（`release_version_stops`。#5966）。

流すのをやめた種類には、数えた NDF のバージョンを残す。NDF のバージョンが変われば直った見込みがあるので、人の操作無しで
その種類を外し、止めていた Issue をキューの先頭へ戻す（`release_older_repeated`。#6292）。
原因が環境（認証・ネットワーク・ディスク）ならバージョンを待っても直らないので、人の要望が `#番号` で挙げ、判断が流すと決めた Issue の種類も
同じく外して数え直す（`release_named_repeated`。#6364）。閉じた Issue はキューへ戻さない。
数えるのは、直近の `_WINDOW` の中に起きた、開いている Issue の失敗だけにする。閉じた Issue と、後で済んだ（`done`・`partial`・`closed`）実行の
前の失敗は、続いた失敗ではないので数えず、流すのをやめた種類の Issue にも入れない（`forget_issue`・`drop_closed_failures`。#6679）。
AI が何も変えなかったなど、原因が Issue ごとに違う理由（`_PER_ISSUE`）は種類に束ねず、止まりとして判断へ渡すだけにする。
流すのをやめた種類に後から加わった Issue も、判断へ渡す出来事にする（知らせは `notices` が Issue の並びごとに出す）。
"""

from __future__ import annotations

import re
import sys
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Optional

from ndf.domains.queue.shape import FAILURES, LOST_RUNS, REPEATED, VERIFYING, held_here, issue_name, repeated_issues, replace_row
from ndf.domains.run import halt, record, stops, upgrade

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 前のバージョンの `ndf supervisor` が失敗として計画に残した、新しいバージョンのための止まりの理由（`flow.Relaunch` の文）
_VERSION_STOP = re.compile(r"NDF の新しいバージョン \S+ がある（動いているのは ")
# 原因が Issue ごとに違う止まりの理由の頭。後ろに満たされない受け入れ条件が続くことがある（#6457）。同じ失敗として数えない（#6292）
_PER_ISSUE = (stops.NO_CHANGE,)
# 同じ失敗として数える失敗の起きた時刻の幅。これより前の失敗は、続いた失敗に数えない（#6679）
_WINDOW = timedelta(days=1)
# 実行ごとに変わる値（色の制御文字・日時・時刻・大きさ・所要時間・Issue ごとのパスの番号・プロセスの番号）と、比べるときの置き換え。上から順に置き換える（#6245・#6292）
_VARYING = (
    (re.compile(r"\x1b\[[0-9;?]*[A-Za-z]"), ""),
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"), "<日時>"),
    (re.compile(r"\b\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:\s?[AaPp][Mm])?"), "<時刻>"),
    (re.compile(r"~?\d+(?:\.\d+)?\s?(?:bytes?|[KMGT]i?B|B)\b"), "<大きさ>"),
    (re.compile(r"\b\d+(?:\.\d+)?\s?(?:ns|µs|us|ms|s|m|h)\b"), "<所要時間>"),
    (re.compile(r"\d+(?:\.\d+)?\s?(?:秒|分|時間)"), "<所要時間>"),
    (re.compile(r"(?<=/)\d+\b"), "<番号>"),
    (re.compile(r"(?<=プロセス )\d+\b"), "<番号>"),
)


def _steady(reason: Optional[str]) -> Optional[str]:
    """理由 `reason` から、実行ごとに変わる値を除いた文。"""
    if reason is None:
        return None
    for pattern, put in _VARYING:
        reason = pattern.sub(put, reason)
    return reason


def same_failure_key(step: Optional[str], reason: Optional[str]) -> str:
    """失敗の種類（同じ工程・実行ごとに変わる値を除いて同じ理由）。"""
    return f"{step}: {_steady(reason)}"


def count_failure(world: World, main: str, entry: dict[str, Any], number: int, step: Optional[str], reason: Optional[str]) -> list[str]:
    """止まりを種類ごとに数え、複数の Issue にまたがって `queue.same_failures` 回に達したらその種類を流すのをやめる。判断へ渡す出来事を返す。"""
    if reason is not None and reason.startswith(_PER_ISSUE):
        return []
    kind = same_failure_key(step, reason)
    repeated = entry[REPEATED]
    for item in repeated:
        if item["kind"] == kind:  # 流すのをやめた種類: 止まった Issue を加える
            if number in item["issues"]:
                return []
            item["issues"] = sorted({*item["issues"], number})
            return [f"同じ失敗（{kind}）で流すのをやめた種類に {issue_name(entry, number)} が加わった"]
    failures = entry[FAILURES]
    failures[kind] = [
        *_recent_open_failures(world, main, entry, failures[kind] if kind in failures else []),
        {"issue": number, "at": record.now()},
    ]
    count = len(failures[kind])
    issues = sorted({row["issue"] for row in failures[kind]})
    if count < int(world.limits(main)["same_failures"]) or len(issues) == 1:  # 1 つの Issue だけの繰り返しはレフェリーが扱う（#7331）
        return []
    del failures[kind]
    repeated.append({"kind": kind, "step": step, "reason": reason, "issues": issues, "version": upgrade.OWN_VERSION})
    message = f"同じ失敗（{kind}）が {count} 回続いた。{' '.join(issue_name(entry, n) for n in issues)} を流すのをやめた"
    print(message, file=sys.stderr, flush=True)
    return [message]


def note_lost(entry: dict[str, Any], number: int, step: Optional[str], retries: int) -> bool:
    """プロセスが消えた（`report.LOST`）Issue `number` の続きを起動してよいか。よければ、工程 `step` で続けて起動した回数に数える。
    同じ工程で `retries` 回起動していれば、数えずに偽を返す（#7330）。"""
    times = next((row["times"] for row in entry[LOST_RUNS] if row["issue"] == number and row["step"] == step), 0)
    if times >= retries:
        return False
    replace_row(entry, LOST_RUNS, {"issue": number, "step": step, "times": times + 1})
    return True


def forget_lost_elsewhere(entry: dict[str, Any], number: int, step: Optional[str]) -> None:
    """読んだ工程 `step` が前に落ちた工程と違えば、工程が進んだので、Issue `number` の落ちた回数を外して数え直す（#7330）。
    動いている間の状態は工程を持たない（None）ので、外さない。"""
    if step is not None:
        entry[LOST_RUNS] = [row for row in entry[LOST_RUNS] if row["issue"] != number or row["step"] == step]


def lost_reason(reason: Optional[str]) -> str:
    """プロセスが消えた止まりの理由。終わった理由の記録（`stops.ENDED`）があればその文（`reason`）、無ければ無いことを書く（#7330）。"""
    return f"同じ工程で続けて落ちた: {reason or 'ndf run のプロセスが、終わった理由を残さずに消えた'}"


def _recent_open_failures(world: World, main: str, entry: dict[str, Any], rows: list[Any]) -> list[dict[str, Any]]:
    """種類の前の失敗 `rows` のうち、`_WINDOW` の中に起きた、開いている Issue のもの。前の形の計画の失敗は番号だけで時刻を持たないので外す。"""
    since = datetime.now(timezone.utc) - _WINDOW
    recent = [row for row in rows if isinstance(row, dict) and datetime.fromisoformat(row["at"]) >= since]
    closed = {row["issue"] for row in recent if _failed_issue_closed(world, main, entry, row["issue"])}
    return [row for row in recent if row["issue"] not in closed]


def _failed_issue_closed(world: World, main: str, entry: dict[str, Any], number: int) -> bool:
    """Issue `number` が閉じているか。読めなければ開いているとみなし、今までどおり数える。"""
    try:
        return world.issue_closed(main, number)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 読めなくても失敗の数え方を止めない
        print(f"{issue_name(entry, number)} が閉じているかを読めない。開いているとみなして数える: {exc}", file=sys.stderr, flush=True)
        return False


def forget_issue(entry: dict[str, Any], number: int) -> None:
    """実行が済んだか（#6679）、オーガナイザーへ上げた（#7331）Issue `number` の前の失敗を、失敗の数から外す。"""
    _forget(entry, {number})


def drop_closed_failures(entry: dict[str, Any], closed: set[int]) -> None:
    """閉じた Issue `closed` を、失敗の数と流すのをやめた種類から外す。Issue が残らない種類は外す（#6679）。"""
    _forget(entry, closed)
    drop_repeated(entry, closed)


def drop_repeated(entry: dict[str, Any], numbers: set[int]) -> None:
    """流すのをやめた種類から Issue `numbers` を外す。Issue が残らない種類は外す。"""
    for item in entry[REPEATED]:
        item["issues"] = [n for n in item["issues"] if n not in numbers]
    entry[REPEATED] = [r for r in entry[REPEATED] if r["issues"]]


def _forget(entry: dict[str, Any], numbers: set[int]) -> None:
    """失敗の数から、Issue `numbers` の失敗を外す。失敗が残らない種類は外す。"""
    kept = {kind: [row for row in rows if _failure_issue(row) not in numbers] for kind, rows in entry[FAILURES].items()}
    entry[FAILURES] = {kind: rows for kind, rows in kept.items() if rows}


def _failure_issue(row: Any) -> int:
    """失敗の行の Issue の番号（前の形の計画の行は番号だけ）。"""
    return int(row["issue"]) if isinstance(row, dict) else int(row)


def release_version_stops(entry: dict[str, Any]) -> None:
    """新しいバージョンのための止まりを失敗の数と流すのをやめた種類から外し、止めていた Issue をキューの先頭へ戻す（#5966）。"""
    entry[FAILURES] = {kind: stops for kind, stops in entry[FAILURES].items() if not _VERSION_STOP.search(kind)}
    freed = {n for r in entry[REPEATED] if _VERSION_STOP.search(r["kind"]) for n in r["issues"]}
    freed |= {s["issue"] for s in entry["stuck"] if _VERSION_STOP.search(str(s["reason"]))}
    if not freed:
        return
    entry[REPEATED] = [r for r in entry[REPEATED] if not _VERSION_STOP.search(r["kind"])]
    entry["stuck"] = [s for s in entry["stuck"] if not _VERSION_STOP.search(str(s["reason"]))]
    _requeue(entry, freed)


def release_older_repeated(entry: dict[str, Any]) -> None:
    """ほかの NDF のバージョンが数えた、流すのをやめた種類を外し、止めていた Issue をキューの先頭へ戻す（#6292）。"""
    older = [r for r in entry[REPEATED] if r.get("version") != upgrade.OWN_VERSION]  # 前の形の計画の種類はバージョンを持たない
    _release(entry, older, set())


def release_named_repeated(entry: dict[str, Any], wanted: set[int], closed: set[int]) -> None:
    """流し直すと人が頼んだ Issue（`wanted`）を持つ、流すのをやめた種類を外し、止めていた Issue のうち閉じていない（`closed` に無い）ものを
    キューの先頭へ戻す（#6364）。外した種類の数は 0 から数え直すので、同じ失敗がまた続けば同じ回数でやめる。"""
    _release(entry, [r for r in entry[REPEATED] if wanted.intersection(r["issues"])], closed)


def _release(entry: dict[str, Any], kinds: list[dict[str, Any]], closed: set[int]) -> None:
    """流すのをやめた種類 `kinds` を外し、止めていた Issue のうち `closed` に無いものをキューの先頭へ戻す。"""
    if not kinds:
        return
    freed = {n for r in kinds for n in r["issues"]}
    entry[REPEATED] = [r for r in entry[REPEATED] if r not in kinds]
    entry["stuck"] = [s for s in entry["stuck"] if s["issue"] not in freed]
    _requeue(entry, freed - closed)


def _requeue(entry: dict[str, Any], freed: set[int]) -> None:
    """外した Issue `freed` のうち、計画がほかの所で持たないものをキューの先頭へ戻す。"""
    held = {*held_here(entry), *repeated_issues(entry), *(v["issue"] for v in entry[VERIFYING])}
    entry["queue"] = [*sorted(freed - held), *entry["queue"]]


def forget_user_stops(entry: dict[str, Any]) -> None:
    """人の `ndf run --stop` による止まりを、失敗の数と流すのをやめた種類から外す。人が意図して止めたのでキューへは戻さず、
    判断が入れたときに流す（#6017）。"""
    entry[FAILURES] = {kind: stops for kind, stops in entry[FAILURES].items() if not kind.endswith(same_failure_key("", halt.REASON))}
    entry[REPEATED] = [r for r in entry[REPEATED] if r["reason"] != halt.REASON]
