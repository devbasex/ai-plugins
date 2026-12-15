"""リポジトリの識別子。モデルと effort の実験の記録（`model_choice`）と集計が、行を対象のリポジトリへ結び付けるのに使う。"""

from __future__ import annotations

import os
from pathlib import Path

from ndf.adapters import git
from ndf.adapters.private_rows import canonical_sha


def repo_key(root: Path) -> str:
    """リポジトリのキー: git の共通ディレクトリの実体の絶対パス（リンクされた worktree は同じキー）。git の外は `root` の実体。"""
    try:
        return str(git.Git(root).common_dir())
    except (git.GitError, OSError):
        return os.path.realpath(root)


def repo_digest(key: str) -> str:
    """リポジトリのキーから作る、パスを含まない識別子。使用量ログと `ndf models report` の結果は、共有されるのでキーでなくこれを持つ。"""
    return canonical_sha(key)[:16]
