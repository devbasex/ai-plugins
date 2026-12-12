"""未追跡のファイルと、コミットが追跡するパスとの重なりを読む（`ndf.adapters.git` の行数の上限のため分けた）。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from ndf.adapters.git import Git
from ndf.adapters.git_parse import nul_paths, status_entries_z

# `git status --porcelain` の、無視するパスの状態
_IGNORED = "!!"
# 作り直せる生成物（退避せずに捨てる。パスのどこかのディレクトリがこの名前なら、その下ごと当たる）
REGENERABLE = frozenset({".venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})
# 名前だけでは生成物と決められないディレクトリと、同じ階層にあれば生成物とみなす作り直しの設定
MANIFEST_REGENERABLE = {"target": ("Cargo.toml", "pom.xml", "dbt_project.yml")}

# Python と検査の Tool が自分で書くキャッシュのファイル（ディレクトリの名前でなく、ファイル 1 つずつのパスで見分ける）
_CACHE_FILE = re.compile(
    r"(?:^|/)(?:__pycache__/[^/]+\.pyc"
    r"|\.pytest_cache/(?:README\.md|\.gitignore|CACHEDIR\.TAG|v/cache/(?:lastfailed|nodeids|stepwise))"
    r"|\.ruff_cache/(?:\.gitignore|CACHEDIR\.TAG|[0-9.]+/[0-9]+))"
)


def tracked_files(g: Git, commit: str) -> list[str]:
    """コミットのツリーの追跡ファイル。"""
    return nul_paths(g.run("ls-tree", "-r", "--name-only", "-z", commit))


def untracked_paths(g: Git, *paths: str, directories: bool = False, ignored: bool = True) -> list[str]:
    """未追跡のパス（無視するものも含む。`ignored` が偽なら除く）。`paths` を渡すと、その下だけ。入れ子のリポジトリは末尾が `/` になる。

    `directories` が真なら、未追跡のディレクトリは中を並べずディレクトリ 1 件（末尾が `/`。空のディレクトリも含む）で返す。
    """
    flags = [*(["--directory"] if directories else []), *([] if ignored else ["--exclude-standard"])]
    return nul_paths(g.run("ls-files", "--others", *flags, "-z", "--", *paths))


def untracked_entries(g: Git) -> list[str]:
    """追跡していないパス（無視したものを含む。ディレクトリは 1 件にまとめ、末尾の `/` を外す）。"""
    return [p.rstrip("/") for p in untracked_paths(g, directories=True)]


def regenerable(worktree: Path, rel: str) -> bool:
    """`rel` が作り直せる生成物のディレクトリの下（またはそのディレクトリ）か。"""
    parts = Path(rel).parts
    for i, part in enumerate(parts):
        if part in MANIFEST_REGENERABLE:
            parent = worktree.joinpath(*parts[:i])
            if not any((parent / m).is_file() for m in MANIFEST_REGENERABLE[part]):
                continue
        elif part not in REGENERABLE:
            continue
        if i < len(parts) - 1 or (worktree / rel).is_dir():
            return True
    return False


def _only_caches(worktree: Path, rel: str) -> bool:
    """`rel`（ファイルかディレクトリ）の中身が、Tool が書いたキャッシュのファイルだけか。リンクがあれば偽。"""
    top = worktree / rel
    for path in (top, *top.rglob("*")):
        if path.is_symlink():
            return False
        if not path.is_dir() and _CACHE_FILE.search(path.relative_to(worktree).as_posix()) is None:
            return False
    return True


def not_disposable(g: Git, worktree: Path) -> list[str]:
    """作業場所 `worktree` を消すと失うパス: 未コミットの変更・未追跡のファイル・無視するファイル。git の起動は 1 回。

    無視するもののうち、中身が Tool のキャッシュのファイルだけと確かめられたものは除く。`.venv` などは利用者が設定を置いて
    いても名前では分からないので、失うものに数える（消すかは人が決める）。
    """
    out = g.run("status", "--porcelain=v1", "-z", "--untracked-files=normal", "--ignored=traditional")
    return [path for state, path in status_entries_z(out) if state != _IGNORED or not _only_caches(worktree, path)]


def untracked_in_the_way(g: Git, commit: str, since: Optional[str] = None) -> list[str]:
    """未追跡のファイル（ignored を含む）のうち、`commit` が追跡するパスと重なる（`commit` へ reset すると上書き・削除される）もの。

    `since` を渡すと、`since` との分岐点から `commit` までに足すか変えるパス（改名は新しいパス）だけと照らす。

    親子のパスも重なりとして数える（追跡されるファイルの親のディレクトリにある未追跡のファイル、未追跡のファイルの下に追跡されるパス）。
    マージと cherry-pick は無視するファイルを黙って上書きするので、収束ループの同期とロールバック（#4566）、開き直した設計の
    作り直し（#4520）が前に確かめる。
    """
    untracked = untracked_paths(g)
    if not untracked:
        return []
    changed = tracked_files(g, commit) if since is None else g.changed_files(since, commit, "--diff-filter=d")
    files = set(changed)
    dirs = {d for f in files for d in _parents(f)}
    return [p for p in untracked if _clashes(p, files, dirs)]


def _parents(path: str) -> list[str]:
    """`path` の親のディレクトリ（根に近い順。`a/b/c` なら `a` と `a/b`）。"""
    parts = path.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def _clashes(path: str, files: set[str], dirs: set[str]) -> bool:
    """`path` が追跡されるファイルかディレクトリと同じか、追跡されるファイルを親に持つか。"""
    return path in files or path in dirs or any(p in files for p in _parents(path))
