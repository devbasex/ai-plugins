"""メインディレクトリの排他: index か HEAD を動かす git の操作（マージ・クリーンアップ・ブランチの追従）を 1 本ずつにする。

並列開発計画のレーンが同じメインディレクトリを同時に動かすと `.git/index.lock` が衝突する（#2436）。排他のファイルは
保存先の表の行 `ndf-locks` の `main.lock` で、`flock` で取る（シェルの `flock` と互いを待つ）。待つ上限はコントラクトの
`merged.main-lock` の秒である。
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from filelock import FileLock

from ndf.adapters.git import Git, GitError
from ndf.contracts import limits
from ndf.core import places

# 排他のファイルの名前（保存先の表の行 `ndf-locks` の下）
LOCK_NAME = "main.lock"
# 待つ上限のコントラクトの名前
POLICY = "merged.main-lock"


def lock_file(git: Git) -> Path:
    """排他のファイルの保存先（`<メインディレクトリ>/.ndf/var/locks/main.lock`。フォルダを用意する）。求められなければ `GitError`。"""
    try:
        return places.prepare("ndf-locks", git.cwd if git.cwd is not None else Path.cwd()) / LOCK_NAME
    except places.PlaceError as exc:
        raise GitError(str(exc)) from exc


@contextmanager
def held(git: Git, timeout: Optional[float] = None) -> Iterator[None]:
    """排他を取って中を実行する。上限まで取れなければ `filelock.Timeout`。"""
    wait = limits.seconds(POLICY) if timeout is None else timeout
    with FileLock(str(lock_file(git)), timeout=wait):
        yield
