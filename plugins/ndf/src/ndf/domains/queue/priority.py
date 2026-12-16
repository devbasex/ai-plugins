"""計画のリポジトリの優先: それぞれの clone の個人設定のキー `queue.priority` に持ち、リポジトリの間の順を決める（#5947・#6247）。

前のバージョンが状態の保存先に覚えた値（`queue/priority.json`。メインディレクトリ → 優先）は `adopt_old_ranks` がそれぞれの clone へ移して消す。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.core import settings
from ndf.core.json_files import read_json
from ndf.domains.settings import write

KEY = "queue.priority"
# 前のバージョンが状態の保存先に覚えた優先のファイル
OLD_FILE = "priority.json"
# 計画のリポジトリの優先の項目
RANK = "priority"


def repo_settings(main: str, env: Mapping[str, str]) -> settings.Settings:
    """メインディレクトリ `main` から見た設定。ディレクトリが無ければ、リポジトリと個人設定の無い設定。"""
    path = Path(main)
    return settings.Settings(path, path, env) if path.is_dir() else settings.Settings(None, None, env)


def rank_of(main: str, env: Mapping[str, str]) -> Optional[int]:
    """リポジトリの優先。決めていなければ None。設定のファイルが読めなければ `settings.SettingsError`。"""
    got = repo_settings(main, env).resolve(KEY)
    return None if got.scope == settings.DEFAULT else int(got.value)


def set_priority(main: str, priority: int, env: Mapping[str, str]) -> None:
    """リポジトリの優先を、その clone の個人設定に書く。回っている計画は次の読み直しで使う。"""
    write.change_key(repo_settings(main, env), KEY, settings.LOCAL, priority)


def adopt_old_ranks(folder: Path, env: Mapping[str, str]) -> None:
    """前のバージョンが覚えた優先を、それぞれの clone の個人設定へ移して消す。移す先に値があれば移す先を残し、無くなった clone の値は捨てる。"""
    found = read_json(folder / OLD_FILE)
    for main, rank in ({} if found is None else found).items():
        if Path(main).is_dir():
            write.adopt(repo_settings(main, env), KEY, settings.LOCAL, rank)
    (folder / OLD_FILE).unlink(missing_ok=True)


def by_priority(repos: Mapping[str, Any]) -> list[tuple[str, Any]]:
    """リポジトリを優先の高い順に並べる。同じ優先は加えた順、優先の無いものは最後。"""
    ranks = {main: entry.get(RANK) for main, entry in repos.items()}  # 前の形の計画の途中の周には項目が無い
    return sorted(repos.items(), key=lambda item: math.inf if ranks[item[0]] is None else ranks[item[0]])
