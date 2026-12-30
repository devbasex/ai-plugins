"""Issue ごとの確かめの覚え（`run.issue_admission.admit` の `kept`）を、`ndf run` の記録の保存先に残す（#7597）。

同じ内容の確かめと知らせを重ねないために、計画と棚卸し（`stocktake_wanted`）が同じ覚えを使う。承認の根拠にはしない。
Issue ごとに 1 つのファイルにし、計画と棚卸しの子プロセスが別の Issue の覚えを消し合わないようにする。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ndf.core.json_files import read_json, write_json

FOLDER = "issue-checks"


def _note_path(folder: Path, number: int) -> Path:
    return folder / FOLDER / f"{number}.json"


def read_checks(folder: Path, number: int) -> dict[str, Any]:
    """Issue `number` の覚え。まだ無ければ空。`folder` は `ndf run` の記録の保存先。"""
    kept = read_json(_note_path(folder, number))
    return {} if kept is None else kept


def write_checks(folder: Path, number: int, kept: dict[str, Any]) -> None:
    write_json(_note_path(folder, number), kept)
