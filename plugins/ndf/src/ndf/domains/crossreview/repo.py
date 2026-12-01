"""レビューの対象のリポジトリを決める（#1707）。

順は `--repo` → 状態ファイルの `repo` → cwd のリモート名のリモートの 1 つだけである。どれでも決まらなければ `RepoUnresolved` を
投げ、cwd が git リポジトリでないか・そのリモートが GitHub でないかを理由に書く。`gh repo view` のような、cwd の外の
既定へ落ちる道は持たない（Skill のディレクトリで打つと別のリポジトリを指しうる）。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple, Optional

from ndf.adapters import git

# 決めた出所
ARG = "arg"
STATE = "state_file"
# cwd のリモート名のリモート
REMOTE = "remote"


class RepoUnresolved(Exception):
    """対象のリポジトリを決められない。"""


class RepoTarget(NamedTuple):
    """対象のリポジトリ（`<所有者>/<リポジトリ>`）と、決めた出所（`ARG`・`STATE`・`REMOTE`）。"""

    slug: str
    source: str


# 所有者とリポジトリの名前に使える字。状態の保存先のパスの部品になるので、`.`・`..` とパスの区切りは通さない
_PART = re.compile(r"[A-Za-z0-9_.-]+")


def _part_ok(part: str) -> bool:
    return part not in (".", "..") and _PART.fullmatch(part) is not None


def _valid(slug: str) -> bool:
    owner, _, name = slug.partition("/")
    return _part_ok(owner) and _part_ok(name)


def require_valid(slug: str, source: str) -> str:
    """`slug` が `<所有者>/<リポジトリ>` の形で、どちらの部品も保存先の外を指さなければそのまま返す。違えば `RepoUnresolved`。"""
    if not _valid(slug):
        raise RepoUnresolved(f"{source} のリポジトリの形が <所有者>/<リポジトリ> でない: {slug!r}")
    return slug


def _from_remote(cwd: Path, make: Callable[[Path], git.Git]) -> RepoTarget:
    g = make(cwd)
    try:
        inside = g.run("rev-parse", "--is-inside-work-tree").strip() == "true"
    except git.GitError as exc:
        raise RepoUnresolved(f"cwd（{cwd}）が git リポジトリでない。対象のリポジトリで打つか --repo を渡す: {exc}") from None
    if not inside:
        raise RepoUnresolved(f"cwd（{cwd}）が worktree の中でない。対象のリポジトリで打つか --repo を渡す")
    try:
        slug = g.remote_repo()
    except git.GitError as exc:
        raise RepoUnresolved(f"cwd（{cwd}）のリモートから GitHub のリポジトリを決められない。--repo を渡す: {exc}") from None
    return RepoTarget(require_valid(slug, REMOTE), REMOTE)


def resolve_target_repo(
    repo_arg: Optional[str], state_repo: Optional[str], cwd: Path, make: Callable[[Path], git.Git] = git.Git
) -> RepoTarget:
    """対象のリポジトリを `--repo`・状態ファイル・cwd のリモート名のリモートの順で決める。形の誤った値は `RepoUnresolved`。"""
    for value, source in ((repo_arg, ARG), (state_repo, STATE)):
        if not value:
            continue
        return RepoTarget(require_valid(value, source), source)
    return _from_remote(cwd, make)
