"""コミットとインデックスが追跡するファイルを読む（`ndf.adapters.git` の行数の上限のため分けた）。"""

from __future__ import annotations

from ndf.adapters.git import Git
from ndf.adapters.git_parse import nul_paths


def tracked_files(g: Git, commit: str) -> list[str]:
    """コミットのツリーの追跡ファイル。"""
    return nul_paths(g.run("ls-tree", "-r", "--name-only", "-z", commit))


def indexed_files(g: Git, *pathspecs: str) -> list[str]:
    """インデックスにある追跡ファイルのうち、`pathspecs`（`:(glob)` などの magic を含む）に合うもの。"""
    return nul_paths(g.run("ls-files", "-z", "--", *pathspecs))


def file_sizes(g: Git, commit: str) -> dict[str, int]:
    """コミットのツリーの追跡ファイル → 大きさ（バイト）。サブモジュールは大きさを持たないので除く。"""
    rows = (row.split("\t", 1) for row in nul_paths(g.run("ls-tree", "-r", "-l", "-z", commit)))
    return {path: int(size) for head, path in rows if (size := head.split()[-1]) != "-"}


def untracked_files(g: Git) -> list[str]:
    """追跡していない、無視の対象でないファイルのパス（フォルダは中のファイルまで開く）。"""
    return nul_paths(g.run("ls-files", "--others", "--exclude-standard", "-z"))
