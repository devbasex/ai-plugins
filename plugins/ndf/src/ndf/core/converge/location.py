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
from ndf.core.route import WORKTREES

BASE_ENV = facts.value("locations", "cross-work", "env")


def default_base(main: Path) -> Path:
    """作業場所の親ディレクトリ。`main` はリポジトリのメインディレクトリ。"""
    declared = os.environ.get(BASE_ENV, "")
    if declared:
        return Path(declared)
    return main / WORKTREES / identity.FIXED_WORDS["ndf_settings_dir"]


def main_dir(g: git.Git) -> Path:
    """`g` の作業場所（linked worktree でもよい）が属するリポジトリのメインディレクトリ。"""
    return g.common_dir().parent


def main_worktree(g: git.Git) -> Path:
    """`g` のリポジトリの主 worktree（`git worktree list` の先頭）のパス。Git の共通ディレクトリの親とはみなさない
    （`--separate-git-dir` で管理ディレクトリを別に置いたリポジトリでは親が主 worktree でない。PR 3944 の r6-2）。
    先頭が bare・報告されたパスが worktree の最上位でない・同じ共通ディレクトリを持たない（Git が主 worktree を
    特定できない）なら `git.GitError`。"""
    entries = g.worktrees()
    if not entries or not entries[0].head:
        raise git.GitError("主 worktree が無い（bare のリポジトリか、git worktree list が空）")
    main = entries[0].path
    probe = git.Git(main)
    top = Path(os.path.realpath(probe.toplevel()))  # 比べる前に実体のパスへそろえる
    if top != Path(os.path.realpath(main)) or probe.common_dir() != g.common_dir():
        raise git.GitError(f"git worktree list が報告した主 worktree {main} が、このリポジトリの worktree の最上位でない")
    return main


def work_root(g: git.Git, tool_dir: str) -> Path:
    """1 回の作業の作業場所の根（`<保存先>/<tool_dir>`。例: `rf3101`）。"""
    return default_base(main_dir(g)) / tool_dir
