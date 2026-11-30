"""cross 系の作業場所の保存先（#3106）。

保存先は表の行 `cross-work`（リポジトリのメインディレクトリの `.ndf/var/work`）。`/tmp` は別のコンテナ（マウントの名前空間）と
共有されず、そちらで打った `git worktree prune` に作業場所が無いと見なされて登録が消えるため、リポジトリと同じ所に置く。
環境変数 `NDF_WORKTREE_BASE`（行の列 `env`）があればその保存先を使う。
"""

from __future__ import annotations

from pathlib import Path

from ndf.adapters import git
from ndf.core import places


def work_root(g: git.Git, tool_dir: str) -> Path:
    """1 回の作業の作業場所の根（`<保存先>/<tool_dir>`。例: `rf3101`）。保存先を用意する。求められなければ `places.PlaceError`。"""
    return places.prepare("cross-work", g.cwd if g.cwd is not None else Path.cwd()) / tool_dir
