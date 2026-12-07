"""作業場所の中のパスとファイルの読み出し（#5300。人に聞く一覧・移行・片付けが共有する、ほかの記録の部品に依存しない部品）。"""

from __future__ import annotations

import hashlib
import os
import secrets
import stat
from pathlib import Path, PurePosixPath
from typing import Literal, Optional, Union


def file_bytes(root: Path, rel: str) -> Optional[bytes]:
    """作業場所の中の通常のファイルの中身。無い・途中か末尾がリンク・通常のファイルでなければ None。

    作業場所を起点に 1 つずつリンクをたどらずに開くので、親のディレクトリのリンクを介した作業場所の外のファイルを読まない。"""
    parts = PurePosixPath(rel).parts
    fd: Optional[int] = None
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        for name in parts[:-1]:
            inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = inner
        leaf = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except OSError:  # noqa: NDF401 利用者の入力: 無い・リンク・ディレクトリでないパスは、呼び手が invalid で断る
        return None
    finally:
        if fd is not None:
            os.close(fd)
    with os.fdopen(leaf, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None
        return f.read()


def _open_parent(root: Path, parts: tuple[str, ...], *, create: bool) -> int:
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


def _leaf_state(parent: int, name: str) -> Optional[tuple[os.stat_result, bytes]]:
    """親の記述子の中の `name` の（状態, 中身）。無ければ None。通常のファイルでなければ `IsADirectoryError` などの `OSError`。"""
    try:
        leaf = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い名前は無いものとして呼び手が扱う
        return None
    with os.fdopen(leaf, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"{name} が通常のファイルでない")
        return st, f.read()


def replace_verified(root: Path, rel: str, expected_sha256: Optional[str], body: bytes) -> bool:
    """作業場所の中のファイル `rel` を、今の中身の SHA-256 が `expected_sha256` のときだけ `body` に置き換える。置き換えれば真。

    `expected_sha256` が None なら、ファイルが無いときだけ作る（上書きしない）。途中か末尾がリンク・通常のファイルでない・中身が違う
    ときは何も書かずに偽を返す。親は作業場所から 1 つずつリンクをたどらずに開き、同じ親の中の一時のファイルへ書いてから、名前を
    変える直前にもう一度、確かめたファイル（同じ i ノードと中身）のままかを見る。モードは元のファイルのままにする。"""
    parts = PurePosixPath(rel).parts
    try:
        parent = _open_parent(root, parts, create=expected_sha256 is None)
    except OSError:  # noqa: NDF401 ファイル: 親がリンク・ディレクトリでない・無いときは書かずに、利用者の変更として呼び手へ返す
        return False
    name = parts[-1]
    try:
        seen = _checked_leaf(parent, name)
        if seen is False or (seen is None) != (expected_sha256 is None):
            return False
        if seen is not None and hashlib.sha256(seen[1]).hexdigest() != expected_sha256:
            return False
        return _write_over(parent, name, seen, body)
    finally:
        os.close(parent)


def _write_over(parent: int, name: str, seen: Optional[tuple[os.stat_result, bytes]], body: bytes) -> bool:
    """`body` をこの呼び出しだけが使う一時のファイルへ書き、`seen` が None なら `name` が無いときだけ作る。`seen` があれば、名前を
    変える直前にもう一度、確かめたファイル（同じ i ノードと中身）のままかを見てから置き換える。書けば真。"""
    # 新しいファイルは umask に従うモード、置き換えるファイルは元のモード
    tmp, fd = _own_temp(parent, name, 0o600 if seen is not None else 0o666)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(body)
            out.flush()
            os.fsync(out.fileno())
            if seen is not None:
                os.fchmod(out.fileno(), stat.S_IMODE(seen[0].st_mode))
        if seen is None:
            try:
                os.link(tmp, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
            except FileExistsError:  # noqa: NDF401 ファイル: 確かめた後に現れたファイルは上書きせず、利用者の変更として返す
                return False
            return True
        again = _checked_leaf(parent, name)
        if not again or (again[0].st_dev, again[0].st_ino) != (seen[0].st_dev, seen[0].st_ino) or again[1] != seen[1]:
            return False
        os.rename(tmp, name, src_dir_fd=parent, dst_dir_fd=parent)
        return True
    finally:  # この呼び出しが作った一時のファイルだけを片付ける（作れなかった名前は、ほかのファイルなので消さない）
        try:
            os.unlink(tmp, dir_fd=parent)
        except FileNotFoundError:  # noqa: S110 ファイル: 名前を変えた後は一時のファイルが無い
            pass


def _own_temp(parent: int, name: str, mode: int) -> tuple[str, int]:
    """親の記述子の中に、この呼び出しだけが使う一時のファイルを排他的に作り、（名前, 記述子）を返す。名前が既にあれば別の名前で作り直す。"""
    while True:
        tmp = f".{name}.ndf-refs.{secrets.token_hex(8)}"
        try:
            return tmp, os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=parent)
        except FileExistsError:  # noqa: S112 ファイル: 同じ名前のほかのファイルには触れず、別の名前で作り直す
            continue


def _checked_leaf(parent: int, name: str) -> Union[tuple[os.stat_result, bytes], None, Literal[False]]:
    """`_leaf_state` の値。リンク・通常のファイルでないときは False（書かずに利用者の変更として返す）。"""
    try:
        return _leaf_state(parent, name)
    except OSError:  # noqa: NDF401 ファイル: リンクや通常のファイルでない名前は書き換えない
        return False


def relative_inside(rel: str) -> bool:
    """作業場所の中を指す、正規化した形（`./`・連続する `/`・末尾の `/` が無い）の相対パスか。"""
    p = PurePosixPath(rel)
    return bool(p.parts) and p.as_posix() == rel and not p.is_absolute() and ".." not in p.parts and "\\" not in rel
