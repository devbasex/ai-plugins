"""`.git` の配置からメインディレクトリを求める（`configured_main` のほかは git を起動しない）。

`git worktree list` の先頭は共通管理ディレクトリから末尾の `/.git` を除いた値なので、`--separate-git-dir` やサブモジュールでは
メインディレクトリを指さない（Git 2.53.0 の worktree.c の get_main_worktree）。ここでは `.git` が同じ共通管理ディレクトリを
指すと確かめた候補だけをメインディレクトリとみなす（文脈の量の guard と要求の工程が使う。#4735）。
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple, Optional

from ndf.adapters.git import Git


# worktree の `.git` ファイルの前置き（`gitdir: <Git 管理領域>`）
_GITDIR_PREFIX = "gitdir:"


class GitLayout(NamedTuple):
    """worktree の Git 管理領域（`gitdir`）と、その共通管理ディレクトリ（`common`。メインディレクトリなら `gitdir` と同じ）。"""

    gitdir: Path
    common: Path


def gitdir_of(dot: Path) -> Optional[Path]:
    """`.git`（`dot`）が指す Git 管理領域の実パス。ディレクトリならそれ自身、`gitdir: <X>` のファイルなら `X`（`.git` を持つ
    ディレクトリから解く）。読めない・形が違えば None。"""
    if dot.is_dir():
        return Path(os.path.realpath(dot))
    try:
        line = dot.read_text(encoding="utf-8").strip()
    except OSError:  # noqa: NDF401 ファイル: .git を読めなければ Git 管理領域は求められない
        return None
    if not line.startswith(_GITDIR_PREFIX):
        return None
    return Path(os.path.realpath(dot.parent / line[len(_GITDIR_PREFIX) :].strip()))


def layout_of(root: Path) -> Optional[GitLayout]:
    """`.git` を持つ `root` の Git 管理領域と共通管理ディレクトリ。`commondir` の無い管理領域（メインディレクトリ。`--separate-git-dir`
    とサブモジュールを含む）は共通管理ディレクトリを自身とする。求められなければ None。"""
    gitdir = gitdir_of(root / ".git")
    if gitdir is None:
        return None
    marker = gitdir / "commondir"
    if not marker.exists():
        return GitLayout(gitdir, gitdir)
    try:
        text = marker.read_text(encoding="utf-8")
    except OSError:  # noqa: NDF401 ファイル: commondir を読めなければ共通管理ディレクトリは求められない
        return None
    return GitLayout(gitdir, Path(os.path.realpath(gitdir / text.strip())))


def owned(candidate: Path, common: Path) -> bool:
    """`candidate` の `.git` が、共通管理ディレクトリ `common` を Git 管理領域として指すか（`candidate` がそのメインディレクトリか）。"""
    return gitdir_of(candidate / ".git") == common


def main_of(root: Path, configured: Optional[Callable[[Path], Optional[Path]]] = None) -> Optional[Path]:
    """`.git` を持つ `root` のメインディレクトリ。求められなければ None。

    `.git` がディレクトリの通常のチェックアウトは、管理領域を読まずに `root` を返す。linked worktree なら、共通管理ディレクトリの
    親が同じ管理領域に属するときはその親を返す。属さないとき（サブモジュールや、管理領域を別の場所に置いたリポジトリ）は、
    `configured` があれば共通管理ディレクトリを渡して候補を得て（`configured_main` は `core.worktree` を読む）、同じ管理領域に
    属するときだけ返す。メインディレクトリかの判定と候補の選び方は、文脈の量の guard と要求の工程がここを共有する。"""
    if (root / ".git").is_dir():
        return root
    found = layout_of(root)
    if found is None:
        return None
    if found.gitdir == found.common:
        return root
    parent = found.common.parent
    if owned(parent, found.common):
        return parent
    candidate = configured(found.common) if configured is not None else None
    return candidate if candidate is not None and owned(candidate, found.common) else None


# `git config --show-scope` の出力のうち、Git がメインディレクトリの `core.worktree` として読む範囲（後の行が勝つ）
_REPO_SCOPES = frozenset({"local", "worktree"})


def configured_main(common: Path) -> Optional[Path]:
    """共通管理ディレクトリ `common` の設定の `core.worktree` が指す位置（git の起動 1 回）。値が無ければ None。

    Git の設定の適用順に従い、`common/config` と、`extensions.worktreeConfig` が有効なら `common/config.worktree`
    （メインディレクトリの worktree ごとの設定）を読み、後の値を使う。`--git-dir` で `common` を指すので、Git が両方を読む。
    システムと利用者の設定の `core.worktree` は、Git がリポジトリの位置に使わないので数えない。`include` と `includeIf` で
    読み込む値も、Git がworktreeの位置を決めるときには展開しないので、`--no-includes` で読まない（展開すると、読み込んだ値にも
    元のファイルのスコープが付き、直接書いた値を上書きする）。相対の値は `common` から解く。"""
    done = Git(common).attempt(f"--git-dir={common}", "config", "--no-includes", "--show-scope", "--get-all", "core.worktree")
    if done.returncode != 0:
        return None
    found = [value for scope, _, value in (line.partition("\t") for line in done.stdout.splitlines()) if scope in _REPO_SCOPES and value]
    return Path(os.path.realpath(common / found[-1])) if found else None
