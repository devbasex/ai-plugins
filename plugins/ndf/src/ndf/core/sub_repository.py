"""リポジトリをサブリポジトリとして扱うか（`is_sub_repository`。#7103・#7273）。版上げ・分割・棚卸し・本人への割り当て・`ndf supervisor` のすべてが使う。

メインリポジトリの設定（`queue.sub_patrols`）を読めるのは、計画のリポジトリをすべて知る `ndf supervisor` だけなので、計画が周ごとに
リポジトリの記録（`RULE`）へ決まりを残し、判定はその記録を読む。記録があるのは、メインリポジトリの設定で決まるサブリポジトリだけである。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Optional

from ndf.core import places
from ndf.core.json_files import write_json
from ndf.core.settings import Settings

KEY = "queue.sub_repository"
# メインリポジトリの共有の設定で、サブリポジトリごとの巡回を決めるキーと、それを使うかのフィーチャートグル（`features.<名前>`）
PATROLS_KEY, PATROLS_FEATURE = "queue.sub_patrols", "sub_patrols"
# 個人設定だけで決めるサブリポジトリでも動く巡回の種類（棚卸しと文書の巡回）
STOCKTAKE, DOCS = "stocktake", "docs"
KEPT_PATROLS = (STOCKTAKE, DOCS)
# 計画が残す決まりのファイル（`ndf run` の記録の保存先の中。リポジトリごとに 1 つ）
RULE = "debt-rule.json"


def write_rule(folder: Path, measured: Optional[bool]) -> None:
    """メインリポジトリの設定で決まる、このサブリポジトリの負債を測るかを残す。その設定で決めない（None）なら消す（#7270）。"""
    if measured is None:
        (folder / RULE).unlink(missing_ok=True)
        return
    write_json(folder / RULE, {"measured": measured})


def read_rule(folder: Path) -> Optional[bool]:
    """`write_rule` が残した、負債を測るか。メインリポジトリの設定で決めないなら None。"""
    path = folder / RULE
    return bool(json.loads(path.read_text(encoding="utf-8"))["measured"]) if path.is_file() else None


def is_sub_repository(main: Path, env: Mapping[str, str]) -> bool:
    """メインディレクトリ `main` のリポジトリをサブリポジトリとして扱うか。メインリポジトリの設定で決まるなら、個人設定によらず真。
    決まらなければ個人設定 `queue.sub_repository` の値。設定のファイルが読めなければ `SettingsError`。"""
    if (main / ".git").exists() and read_rule(places.resolve("ndf-run", main, env)) is not None:
        return True
    root = main if main.is_dir() else None
    return bool(Settings(root, root, env).resolve(KEY).value)
