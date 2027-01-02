"""`ndf run` の待機の記録: 渡されたが、同時に流す数のスロットが空かずにまだ始めていない Issue を残す（#6343）。

`ndf run 567 1005 401 --concurrency 1` なら、流し始めた 567 の後ろで 1005 と 401 が待つ。Issue の記録（`record`）は流し始めるまで
作られないので、記録の保存先の `not_started/<Issue の番号>.json` に、並び順（`order`）と待たせているプロセス（`pid`・`pid_start`・`host`）を
残し、`ndf run --status` が別のプロセスから読む。流し始めるとき・`ndf run` が終わるときに消す。消せずに落ちた（kill など）記録は、
待たせているプロセスがもう無いので `--status` が読まない（`report.progress_rows`）。
"""

from __future__ import annotations

import os
import socket
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ndf import process_start
from ndf.core.json_files import delete_by_number, path_by_number, read_by_number, write_json
from ndf.domains.run import record

FOLDER = "not_started"


def write(folder: Path, numbers: Sequence[int]) -> None:
    """Issue `numbers` を、渡された順の並びで、このプロセスが待たせている Issue として残す。"""
    me = dict(pid=os.getpid(), pid_start=process_start.recorded_start(os.getpid()), host=socket.gethostname())  # Issue の記録と同じ項目
    at = record.now()
    for order, number in enumerate(dict.fromkeys(numbers)):
        write_json(path_by_number(folder / FOLDER, number), {"issue": number, "order": order, **me, "at": at})


def dequeue(folder: Path, numbers: Sequence[int]) -> None:
    """Issue `numbers` の待機の記録を消す（流し始めた・`ndf run` が終わった）。"""
    delete_by_number(folder / FOLDER, numbers)


def read(folder: Path, numbers: Sequence[int] = ()) -> dict[int, dict[str, Any]]:
    """待機の記録を Issue の番号ごとに読む。`numbers` を渡せばその Issue だけ。書きかけ・壊れたものは読まない。"""
    return {number: note for number, note in read_by_number(folder / FOLDER, numbers).items() if isinstance(note.get("order"), int)}


def positions(notes: dict[int, dict[str, Any]]) -> dict[int, int]:
    """待機の記録の、待たせているプロセスごとの並び順（次に始まるものが 1）。"""
    out: dict[int, int] = {}
    groups: dict[tuple[Any, Any], list[tuple[int, int]]] = {}
    for number, note in notes.items():
        groups.setdefault((note.get("host"), note.get("pid")), []).append((note["order"], number))
    for group in groups.values():
        for rank, (_order, number) in enumerate(sorted(group), start=1):
            out[number] = rank
    return out
