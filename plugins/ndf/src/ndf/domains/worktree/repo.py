"""リポジトリの中の位置と worktree の一覧（git は `adapters.git.Git` を通して読む）。

- `locate`: メインディレクトリと、今の位置が worktree の中か。サブモジュールの中は通常のリポジトリとして扱う
- `dev_worktrees`: `git worktree list` の一覧（`adapters.git.Git.worktrees`）を保存先 `.worktrees/` の下だけに絞る
  （保存先の名前は事実の表 `locations` の `worktrees` から引く）
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from ndf import identity
from ndf.adapters.git import Git, GitError, WorktreeEntry, repo_roots
from ndf.core import places

# マージ済みと認められなかったブランチを残すときに添える文（`-D` は NDF が打たず、人が確かめて打つ。C4）
MANUAL_FORCE = "消すなら人が確かめて -D で消す"


def worktrees_dir(cwd: Path) -> Path:
    """開発 worktree を置くディレクトリ（メインディレクトリの下）を用意して返す（中の `.gitignore` が git に無視させる）。"""
    return places.prepare("worktrees", cwd)


def worktree_path(cwd: Path, branch: str) -> Path:
    """ブランチの worktree の保存先 `<メインディレクトリ>/.worktrees/<ブランチ>`（親のディレクトリを用意する）。"""
    return worktrees_dir(cwd) / branch


@dataclass(frozen=True)
class Location:
    """今の位置。`top` は今の worktree（かメインディレクトリ）の根。"""

    main_dir: Path
    top: Path

    @property
    def in_worktree(self) -> bool:
        return self.top != self.main_dir


def locate(git: Git) -> Location:
    """`git.cwd` の位置。リポジトリの外か、メインディレクトリを求められなければ `GitError`。"""
    cwd = git.cwd if git.cwd is not None else Path.cwd()
    try:
        main = places.main_dir(cwd)
    except places.PlaceError as exc:
        raise GitError(str(exc)) from exc
    return Location(main, repo_roots(cwd).top)


# `git worktree list` の 1 件（一覧は `Git.worktrees`。読み方は git のアダプターが持つ）
Worktree = WorktreeEntry


def dev_worktrees(main_dir: Path, items: Iterable[Worktree]) -> list[Worktree]:
    """保存先 `.worktrees/` の下（その下の `.ndf/` の作業用を除く）の worktree。一覧を絞るだけなので保存先は作らない。"""
    root = os.path.realpath(places.resolve("worktrees", main_dir))
    scratch = os.path.join(root, identity.FIXED_WORDS["ndf_settings_dir"])
    picked = []
    for item in items:
        path = os.path.realpath(item.path)
        if path.startswith(root + os.sep) and not (path == scratch or path.startswith(scratch + os.sep)):
            picked.append(item)
    return picked


def contained_in_production(main: Git, branch: str, production: Optional[str], remote: str) -> Optional[bool]:
    """ブランチが `<remote>/<本番ブランチ>` に含まれるか。確かめられなければ `None`。

    リモート名は呼び手がエントリポイントで 1 回求めて渡す（`Git.remote()` は呼ぶたびに `git worktree list` を打つ）。
    """
    if not production:
        return None
    try:
        return main.is_ancestor(f"refs/heads/{branch}", f"refs/remotes/{remote}/{production}")
    except GitError:  # noqa: NDF401 外部コマンド: 参照が無い（取得していない本番ブランチ）なら確かめられないとして残す側へ倒す
        return None


def current_branch(git: Git) -> Optional[str]:
    """今チェックアウトしているブランチ。detached HEAD なら `None`。"""
    name = git.head_name()
    return None if name == "HEAD" else name


def dirty_paths(git: Git, untracked: bool = False) -> list[str]:
    """未コミットの変更の `<状態> <パス>`（既定は追跡しているファイルだけ）。"""
    mode = "--untracked-files=normal" if untracked else "--untracked-files=no"
    return [line for line in git.run("status", "--porcelain", mode).splitlines() if line.strip()]


def delete_merged_branch(git: Git, branch: str) -> Optional[str]:
    """`git branch -d` でブランチを消す（`-D` は使わない）。消せたら `None`、git が断ったらその標準エラー。"""
    done = git.attempt("branch", "-d", branch)
    return None if done.returncode == 0 else done.stderr.strip()
