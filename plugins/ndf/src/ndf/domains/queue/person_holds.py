"""人が保留した Issue（`ndf supervisor --hold`。#6986）: 判断の AI を通さずに、`--unhold` まで流さない。

保留の SSOTは計画の保存先の `person-holds.json`（リポジトリ → 番号 → 保留した時刻）で、コマンドが排他のロックを取って書く。
計画のメッセージで届けると、判断の間は反映されず、頼んだ後に実行が始まるためである。

- 起動の直前に同じロックの中で読み（`start_guard`）、保留した Issue は起動しない。コマンドが戻った後に新しい実行は始まらない
- 周ごとに計画の `person_holds` へ写し（`copy_holds`）、キュー・止まり・人への質問から外す（`park`）。判断・着手の条件・要望がキューへ
  入れても、キューを並べるたびに外す。外したことは行の `queued` に残し、保留を外したらキューの先頭へ戻す
- 流している `ndf run` は中断と同じく工程の境目で止まる（`ask_stop`）。停止理由によらず止まりにしない（`park_stopped`）
- 閉じた・流し終えた Issue の保留は外す（`forget_ended`）
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

from ndf.core import durable_locks
from ndf.core.json_files import read_json, write_json
from ndf.domains.queue.shape import (
    AGAIN,
    CONTINUES,
    ESCALATED,
    FACTS,
    NEWER_VERSION,
    PATROL,
    PERSON_HOLDS,
    STUCK,
    STUCK_KIND,
    drop_number,
    drop_rows,
    escalated_rows,
    held_here,
    person_held,
    verifying_issues,
)
from ndf.domains.run import halt, report, transfers

FILE, LOCK = "person-holds.json", "person-holds.lock"
# 起動の直前に保留を見つけて起動しなかったことを示す、起動のステップの返り（起動の失敗として数えない）
NOT_STARTED = "person_held"
# 人が保留した Issue の、`--status` の項目の result と理由
ON_HOLD = "on_hold"
WHY = "保留中（人が ndf supervisor --hold で保留した。ndf supervisor --unhold で外す）"
STOPPING_WHY = f"{WHY}。流している実行が工程の境目で止まるのを待っている"


# --- SSOT（ファイル）-----------------------------------------------------------------------


def _all(folder: Path) -> dict[str, dict[str, str]]:
    found = read_json(folder / FILE)
    return {} if found is None else found


def held_since(folder: Path, main: str) -> dict[int, str]:
    """リポジトリ `main` の、人が保留した Issue の番号 → 保留した時刻（保留した順）。"""
    found = _all(folder)
    return {int(n): at for n, at in found[main].items()} if main in found else {}


def _write_holds(folder: Path, main: str, rows: Mapping[int, str]) -> None:
    rest = {key: value for key, value in _all(folder).items() if key != main}
    write_json(folder / FILE, {**rest, **({main: {str(n): at for n, at in rows.items()}} if rows else {})})


def add_holds(folder: Path, main: str, numbers: Iterable[int], at: str) -> None:
    """Issue `numbers` を保留する。起動の最中なら、その起動が終わるまで待つ。もう保留しているものは前の時刻のまま。"""
    with durable_locks.exclusive_lock(folder / LOCK):
        _write_holds(folder, main, {**dict.fromkeys(numbers, at), **held_since(folder, main)})


def remove_holds(folder: Path, main: str, numbers: Optional[Collection[int]] = None) -> list[int]:
    """Issue `numbers`（省けばすべて）の保留を外し、外した番号を返す。"""
    with durable_locks.exclusive_lock(folder / LOCK):
        rows = held_since(folder, main)
        gone = [n for n in rows if numbers is None or n in numbers]
        if gone:
            _write_holds(folder, main, {n: at for n, at in rows.items() if n not in gone})
    return gone


@contextmanager
def starts_waiting(folder: Path) -> Iterator[None]:
    """この中の間、計画に Issue の起動を待たせる。起動の最中なら、その起動が終わるまで待つ。"""
    with durable_locks.exclusive_lock(folder / LOCK):
        yield


@contextmanager
def start_guard(folder: Path, main: str, number: int) -> Iterator[bool]:
    """Issue `number` を起動する間、保留と引き渡しの書き込みを待たせる。どちらもしていなくて、起動してよいかを渡す。"""
    with starts_waiting(folder):
        yield number not in {*held_since(folder, main), *transfers.group_by_issue(transfers.groups_at(main))}


def ask_stop(run_folder: Path, numbers: Iterable[int]) -> None:
    """流している Issue に、工程の境目で止まる求めを書く。先にある求めは書き換えない。"""
    for number in numbers:
        halt.request_pause(run_folder, number, halt.HOLD_REASON)


def withdraw_stop(run_folder: Path, numbers: Iterable[int], reason: str = halt.HOLD_REASON) -> None:
    """まだ止まっていない Issue の、保留か引き渡し（`reason`）で書いた止まる求めを消す。人の `--stop` と中断の求めは残す。"""
    for number in numbers:
        asked = halt.read(run_folder, number)
        if asked is not None and asked["reason"] == reason:
            halt.withdraw_request(run_folder, number)


# --- 計画への反映 --------------------------------------------------------------------------


def copy_holds(entry: dict[str, Any], since: Mapping[int, str]) -> list[int]:
    """SSOT の保留 `since` を計画へ写す。保留が外れた Issue のうち、キューか止まりから外していたものはキューの先頭へ戻し
    （`ndf run` は止まった工程の続きから進む）、計画のどこにも無いものは、判断に候補として渡すために返す。"""
    before = {row["issue"]: row for row in entry[PERSON_HOLDS]} if PERSON_HOLDS in entry else {}
    entry[PERSON_HOLDS] = [{"issue": n, "at": at, "queued": n in before and before[n]["queued"]} for n, at in since.items()]
    freed = [n for n in before if n not in since and n not in held_here(entry)]
    back = [n for n in freed if before[n]["queued"]]
    entry["queue"] = [*back, *entry["queue"]]
    return [n for n in freed if n not in back]


def park(entry: dict[str, Any]) -> None:
    """保留した Issue をキュー・止まり・オーガナイザーへ上げた止まり・人への質問から外す。流すはずだったものは `queued` に残す。"""
    held = person_held(entry)
    if not held:
        return
    stops = [e["issue"] for e in escalated_rows(entry) if e["kind"] == STUCK_KIND]
    moving = {*entry["queue"], *(s["issue"] for s in entry["stuck"]), *stops}
    for row in entry[PERSON_HOLDS]:
        row["queued"] = row["queued"] or row["issue"] in moving
    entry["queue"] = [n for n in entry["queue"] if n not in held]
    drop_rows(entry, "stuck", held)
    drop_rows(entry, "asks", held)
    entry[ESCALATED] = [e for e in escalated_rows(entry) if e["kind"] != STUCK_KIND or e["issue"] not in held]


def park_stopped(entry: dict[str, Any], number: int, got: Optional[str]) -> bool:
    """流していた Issue `number` が状態 `got` で止まり、保留しているので止まりにも続きにもしないか。保留を外すと続きから流す。"""
    if number not in person_held(entry) or got not in {*STUCK, report.LOST, NEWER_VERSION}:
        return False
    _put_hold_row(entry, number)
    return True


def _put_hold_row(entry: dict[str, Any], number: int, queued: bool = True) -> None:
    """Issue `number` の行を置く。`queued` なら保留を外すとキューの先頭へ戻す。周が写す前に保留したものは行を足す。"""
    rows = entry[PERSON_HOLDS] if PERSON_HOLDS in entry else []
    row = next((r for r in rows if r["issue"] == number), {"issue": number, "at": None, "queued": False})
    entry[PERSON_HOLDS] = [*(r for r in rows if r["issue"] != number), {**row, "queued": row["queued"] or queued}]


def settle_not_started(entry: dict[str, Any], number: int) -> None:
    """起動の直前に保留を見つけて起動しなかった Issue を、続きとキューから外す。承認の回答は残し、保留を外したら渡す。"""
    waited = number in entry[AGAIN]
    for key in ("running", AGAIN, PATROL) if waited else ():
        drop_number(entry, key, number)
    _put_hold_row(entry, number, waited)
    park(entry)


def parked(entry: Mapping[str, Any]) -> set[int]:
    """保留を外すとキューの先頭へ戻す Issue。"""
    return {row["issue"] for row in entry[PERSON_HOLDS] if row["queued"]} if PERSON_HOLDS in entry else set()


def forget_ended(folder: Path, main: str, entry: dict[str, Any], before: Sequence[int]) -> None:
    """閉じた Issue と、保留した後に最後の工程まで流し終えた Issue（`before` は前の周で流していたもの）の保留を外す。"""
    held = person_held(entry)
    left = {*parked(entry), *entry["running"], *verifying_issues(entry), *(c["issue"] for c in entry[CONTINUES])}
    closed = {f["issue"] for f in entry[FACTS] if f.get("closed")}
    ended = held & (closed | (set(before) - left))
    if ended:
        remove_holds(folder, main, ended)
        drop_rows(entry, PERSON_HOLDS, ended)
