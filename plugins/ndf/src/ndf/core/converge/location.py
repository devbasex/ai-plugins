"""cross 系の作業場所の保存先（#3106）。

既定の保存先はリポジトリのメインディレクトリの `.worktrees/.ndf`。`/tmp` は別のコンテナ（マウントの名前空間）と共有されず、
そちらで打った `git worktree prune` に作業場所が無いと見なされて登録が消えるため、リポジトリと同じ所に置く。
`.` で始まる名前はブランチ名に使えず、開発の worktree（`.worktrees/<ブランチ>`）と重ならない。
環境変数 `NDF_WORKTREE_BASE` があればその保存先を使う。
"""

from __future__ import annotations

import os
from pathlib import Path

from ndf import identity
from ndf.adapters import git
from ndf.contracts import facts
from ndf.core import places
from ndf.core.route import WORKTREES

BASE_ENV = facts.value("locations", "cross-work", "env")


def default_base(main: Path) -> Path:
    """作業場所の親ディレクトリ。`main` はリポジトリのメインディレクトリ。"""
    declared = os.environ.get(BASE_ENV, "")
    if declared:
        return Path(declared)
    return main / WORKTREES / identity.FIXED_WORDS["ndf_settings_dir"]


def work_root(g: git.Git, tool_dir: str) -> Path:
    """1 回の作業の作業場所の根（`<保存先>/<tool_dir>`。例: `rf3101`）。メインディレクトリを求められなければ `places.PlaceError`。"""
    return default_base(places.main_dir(g.cwd if g.cwd is not None else Path.cwd())) / tool_dir
