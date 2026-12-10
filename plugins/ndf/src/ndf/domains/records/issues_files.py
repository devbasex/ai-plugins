"""作業場所の中のパスとファイルの読み出し（#5300。人に聞く一覧・移行・片付けが共有する、ほかの記録の部品に依存しない部品）。

確かめた中身のときだけ置き換える操作は、移行の記録に退避の対応を書くので `issues_replace` に置く。"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
from pathlib import Path, PurePosixPath
from typing import Optional


def file_bytes(root: Path, rel: str) -> Optional[bytes]:
    """作業場所の中の通常のファイルの中身。無い・途中か末尾がリンク・通常のファイルでなければ None。

    作業場所を起点に 1 つずつリンクをたどらずに開くので、親のディレクトリのリンクを介した作業場所の外のファイルを読まない。"""
    parts = PurePosixPath(rel).parts
    try:
        parent = open_parent(root, parts, create=False)
    except OSError:  # noqa: NDF401 利用者の入力: 無い・リンク・ディレクトリでないパスは、呼び手が invalid で断る
        return None
    try:
        leaf = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    except OSError:  # noqa: NDF401 利用者の入力: 無い・リンク・ディレクトリでないパスは、呼び手が invalid で断る
        return None
    finally:
        os.close(parent)
    with os.fdopen(leaf, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None
        return f.read()


def open_parent(root: Path, parts: tuple[str, ...], *, create: bool) -> int:
    """`root` から `parts` の親までを 1 つずつリンクをたどらずに開き、親のディレクトリの記述子を返す。`create` なら無い要素を作る。"""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in parts[:-1]:
            if create:
                _make_dir(fd, name)
            inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = inner
    except BaseException:
        os.close(fd)
        raise
    return fd


def _make_dir(fd: int, name: str) -> None:
    """親の記述子の中に `name` のディレクトリを作る。既にあれば何もしない（次に O_NOFOLLOW で開けるディレクトリかを確かめる）。"""
    try:
        os.mkdir(name, 0o777, dir_fd=fd)
    except FileExistsError:  # noqa: S110 ファイル: 既にある名前は、開く側がリンクでないディレクトリかを確かめる
        pass


def content_sha256(data: bytes) -> str:
    """中身の SHA-256（16 進）。人に聞く一覧・移行・片付けが中身の一致を確かめる値。"""
    return hashlib.sha256(data).hexdigest()


NOT_EMPTY = (errno.ENOTEMPTY, errno.EEXIST)  # `rmdir` が空でないディレクトリに返す errno（OS で違う）


def remove_empty_dir(dir_fd: int, name: str, keep: tuple[int, ...] = ()) -> bool:
    """開いたディレクトリ `dir_fd` の直下の `name` を `rmdir` で消し、消したら真。

    空でなければ（`NOT_EMPTY`）か、呼び出し側が許す errno（`keep`。無い `ENOENT`・ディレクトリでない `ENOTDIR` など）なら
    残して偽。ほかの失敗は `OSError` のまま上げる。`rmdir` は空のディレクトリしか消さず、リンクもたどらない。"""
    try:
        os.rmdir(name, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno not in NOT_EMPTY + keep:
            raise
        return False
    return True


def relative_inside(rel: str) -> bool:
    """作業場所の中を指す、正規化した形（`./`・連続する `/`・末尾の `/` が無い）の相対パスか。"""
    p = PurePosixPath(rel)
    return bool(p.parts) and p.as_posix() == rel and not p.is_absolute() and ".." not in p.parts and "\\" not in rel
