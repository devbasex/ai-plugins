"""設定のキーの改名表の行の振り分けと、worktree の設定を使えるかの規則（#3613・#3672・#4882・#5059）。

hook（`ndf.contracts` を import しない）と CLI（`ndf worktree guard` ほか）が同じ規則で設定を判断するため、表の読み込みを
持たない純粋な関数だけをここに置く。表は呼び手が読んで行の並びを渡す（CLI は `ndf.contracts.settings_renames.rows`、
hook は `ndf.domains.hooks.tables.load`）。

- 行の振り分け（`removes`・`drops_in_place`・`moves_into_section`・`renames_in_place`）の説明は
  `ndf.contracts.settings_renames` にある
- `worktree_usable`: 共有の worktree の設定（`.ndf/worktree.json`）の版が読める版で、ブランチ戦略へ移した旧いキーが
  残っていないか。`ndf_settings.load` はこれが偽なら理由を添えて止め、hook の guard `main-dir-write` は何も出さない
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from ndf import identity
from ndf.core import json_pointer

# 改名表（コントラクトの保存先からの相対パス）
TABLE = "data/ndf-settings-renames.json"
# ブランチ戦略のセクションの名前（`.ndf/project.json` の最上位のキー）
SECTION = identity.BRANCH_STRATEGY_SECTION
# ブランチ戦略の旧いキーが残りうる 4 か所（表 ndf-files の ID）
LEGACY_FILES = ("project", "worktree", "supervise", "release")
# 読める worktree の設定の版
WORKTREE_VERSION = 1


def removes(row: Mapping[str, Any]) -> bool:
    """セクションへ移した後に消す旧いキーの行（`new` が null で、キー `new_file` を持つ）。"""
    return row.get("new") is None and "new_file" in row


def drops_in_place(row: Mapping[str, Any]) -> bool:
    """同じファイルの中で項目を消す行（`new` が null で、キー `new_file` を持たない）。"""
    return row.get("new") is None and "new_file" not in row


def moves_into_section(row: Mapping[str, Any]) -> bool:
    """`.ndf/project.json` のセクション `branch_strategy` の下へ移す行。"""
    new = row.get("new")
    return row.get("new_file") == "project" and isinstance(new, str) and (new == f"/{SECTION}" or new.startswith(f"/{SECTION}/"))


def renames_in_place(row: Mapping[str, Any]) -> bool:
    """`ndf settings migrate` が扱う行（ブランチ戦略のセクションへ移す行と、移した後に消す行を除く）。"""
    return not removes(row) and not moves_into_section(row)


def concerns_section(row: Mapping[str, Any]) -> bool:
    """旧い設定の検査が読む行（セクションへ移す行と、旧い 4 か所の移した後に消す行）。"""
    if removes(row):
        return row.get("file") in LEGACY_FILES
    return moves_into_section(row)


def worktree_usable(data: Mapping[str, Any], rows: Iterable[Mapping[str, Any]]) -> bool:
    """共有の worktree の設定 `data` を使えるか（版が読める版で、ブランチ戦略へ移した旧いキーが残っていない）。"""
    if data.get("version") != WORKTREE_VERSION:
        return False
    olds = (r.get("old") for r in rows if isinstance(r, Mapping) and r.get("file") == "worktree" and concerns_section(r))
    return not any(isinstance(old, str) and json_pointer.has(data, old) for old in olds)
