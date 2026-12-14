"""計画のリポジトリの優先: マシンごとの値を `priority.json` に持ち、リポジトリの間の順を決める（#5947）。"""

from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ndf.core.plan.files import read_json, write_json

# リポジトリのメインディレクトリごとの優先（#5947）
PRIORITY = "priority.json"
# 計画のリポジトリの優先の項目
RANK = "priority"


def priorities(folder: Path) -> dict[str, int]:
    """このマシンでのリポジトリの優先（メインディレクトリ → 優先）。決めていないリポジトリは入らない。"""
    found = read_json(folder / PRIORITY)
    return {} if found is None else found


def set_priority(folder: Path, main: str, priority: int) -> None:
    """リポジトリの優先を決める。回っている計画は次の読み直しで使う。"""
    write_json(folder / PRIORITY, {**priorities(folder), main: priority})


def by_priority(repos: Mapping[str, Any]) -> list[tuple[str, Any]]:
    """リポジトリを優先の高い順に並べる。同じ優先は加えた順、優先の無いものは最後。"""
    ranks = {main: entry.get(RANK) for main, entry in repos.items()}  # 前の形の計画の途中の周には項目が無い
    return sorted(repos.items(), key=lambda item: math.inf if ranks[item[0]] is None else ranks[item[0]])
