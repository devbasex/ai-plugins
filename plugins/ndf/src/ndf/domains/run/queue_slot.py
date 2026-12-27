"""`ndf supervisor` が起動した `ndf run` のスロット: マージを待つ間は返し、AI の工程へ戻る前に取り直す（#6641）。

スロットの状態は、記録の保存先の `queue-slots/<Issue の番号>.json` に 1 つだけ持つ。どの状態からも、次の状態を書くのは片方だけなので、
2 つのプロセスが同じ時に書くことは無い。

- `held`: スロットを使っている。`ndf supervisor` が、`ndf run` を起動する前と、待っている `ndf run` にスロットを渡すときに書く
- `freed`: 返した。`ndf run` が、`merge` の工程に入るときに書く
- `wanted`: 取り直すのを待っている。`ndf run` が、マージの前に落ちて AI の工程へ戻るときに書き、`held` になるまで進まない。
  待つ間は `ndf supervisor` だけが、空きスロットがあるか（`room`）を書き足す（待ちの文が、空きが無いのか渡されるのを待つのかを分ける。#7000）

`ndf supervisor` の外で起動した `ndf run`（環境変数 `NDF_QUEUE_SLOT` が無い）は、スロットを渡す相手がいないので何も待たない。
進み具合の行（`ndf run --status`・`ndf supervisor --status`）は、流している Issue のスロットの状態を `slot` に出し、状態を書いていない
（計画の外で起動した）ものと、計画で流し直しを待つ続きはスロットを持たない（`no_slot`）と出す（#6766）。
"""

from __future__ import annotations

import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ndf.core.json_files import read_json, write_json
from ndf.domains.run import halt

# `ndf supervisor` が起動した `ndf run` であることを示す環境変数
ENV = "NDF_QUEUE_SLOT"
FOLDER = "queue-slots"
HELD, FREED, WANTED = "held", "freed", "wanted"
# 進み具合の行の `slot`: スロットを持たない（#6766）
NONE = "no_slot"
# 進み具合の行の `waiting` の種類（`order.waiting_text` が読む）
KIND = "queue_slot"
# 取り直すのを待つ間に `ndf supervisor` が書き足す、空きスロットがあるかの項目（`waiting` にも写す。#7000）
ROOM = "room"
# スロットを返す工程の実装の名前と、返したまま行う工程（AI もテストも動かさない）の実装の名前
FREEING = "merge"
WITHOUT = frozenset({"approve_merge", "play", "deploy", "wrap_up", "tidy"})


def _slot_file(folder: Path, number: int) -> Path:
    return folder / FOLDER / f"{number}.json"


def _write_slot(folder: Path, number: int, state: str) -> None:
    write_json(_slot_file(folder, number), {"state": state, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})


def slot_state(folder: Path, number: int) -> Optional[str]:
    """Issue `number` のスロットの状態。書いていなければ None（スロットを使っているとみなす）。"""
    found = read_json(_slot_file(folder, number))
    return None if found is None else str(found["state"])


def shown_state(folder: Path, number: int) -> str:
    """進み具合の行に出す、流している Issue `number` のスロットの状態。書いていなければ持たない（`NONE`。#6766）。"""
    return slot_state(folder, number) or NONE


def hold_slot(folder: Path, number: int) -> None:
    """スロットを渡す（`ndf supervisor` が書く）。"""
    _write_slot(folder, number, HELD)


def forget_stale(folder: Path, number: int) -> None:
    """`ndf supervisor` の外で起動した `ndf run` なら、前の実行が残した状態を消す。"""
    if ENV not in os.environ:
        _slot_file(folder, number).unlink(missing_ok=True)


def give_back(folder: Path, number: int) -> None:
    """使っているスロットを返す。渡されていなければ何もしない。"""
    if slot_state(folder, number) == HELD:
        _write_slot(folder, number, FREED)


def slot_returned(folder: Path, number: int) -> bool:
    """スロットを返していて、AI の工程の前に取り直す必要があるか。"""
    return slot_state(folder, number) in (FREED, WANTED)


def wait_slot(folder: Path, number: int) -> None:
    """返したスロットを求め、渡されるか `ndf run --stop` の求めがあるまで待つ（求めがあるかは呼び手が確かめる）。

    上限の時間で進まない。進むと、AI の工程が同時に流す数の上限を超えて動くためである。"""
    _write_slot(folder, number, WANTED)
    halt.wait_until(lambda: slot_state(folder, number) == HELD or halt.requested(folder, number), math.inf)


def note_room(folder: Path, number: int, room: bool) -> None:
    """取り直すのを待つ Issue `number` に、空きスロットがあるか（`room`）を書き足す（`ndf supervisor` が書く。#7000）。
    待っていないか、同じ値なら書かない。"""
    found = read_json(_slot_file(folder, number))
    if found is not None and found["state"] == WANTED and found.get(ROOM) != room:
        write_json(_slot_file(folder, number), {**found, ROOM: room})


def slot_waiting(folder: Path, number: int) -> Optional[dict[str, Any]]:
    """Issue `number` がスロットを取り直すのを待っていれば、待ち（種類・待ち始めた時刻）。待っていなければ None。"""
    found = read_json(_slot_file(folder, number))
    if found is None or found["state"] != WANTED:
        return None
    return {"kind": KIND, "issues": [], "since": found["at"], **({ROOM: found[ROOM]} if ROOM in found else {})}
