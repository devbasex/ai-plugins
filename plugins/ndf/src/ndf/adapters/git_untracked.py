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
