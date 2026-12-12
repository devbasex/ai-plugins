"""用語集のファイルを、一時ファイルへ書いてからまとめて名前を変えて置き換える（#2884）。"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Optional

from ndf.domains.records import glossary_access as access
from ndf.domains.records.glossary_temps import WriteLog, remove_temps


class ReplaceError(OSError):
    """`replace_files` が名前の変更の途中で止まった。`replaced` は名前を変え終えたパス、`failed` は失敗したパス。"""

    def __init__(self, message: str, replaced: list[Path], failed: Path, changed: bool = False) -> None:
        super().__init__(message)
        self.replaced = replaced
        self.failed = failed
        self.changed = changed


def _file_digest(path: Path) -> Optional[str]:
    """本文の SHA-256。無ければ `None`。通常ファイルでなければ（リンクを含む）、たどらずにどの本文とも一致しない空文字を返す。"""
    try:
        info = os.lstat(path)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無いことを `None` で表す
        return None
    if not stat.S_ISREG(info.st_mode):
        return ""
    with open(path, "rb", opener=lambda p, flags: os.open(p, flags | getattr(os, "O_NOFOLLOW", 0))) as f:
        return hashlib.sha256(f.read()).hexdigest()


def replace_files(
    pairs: Sequence[tuple[Path, str]], private: bool = False, expected: Optional[Mapping[Path, Optional[str]]] = None
) -> None:
    """渡したファイルをすべて一時ファイルへ書いてから、まとめて名前を変える。

    `expected`（書く先 → 前提の本文の SHA-256。新しいファイルは `None`）を渡すと、名前を変える直前に読み直して確かめ、
    違えば残りをやめて `ReplaceError`（`changed=True`）にする。`private=True` は作成者だけが読み書きできる状態で書く。
    """
    with WriteLog() as log:
        _replace_logged(log, pairs, private, {} if expected is None else expected)


def _replace_logged(log: WriteLog, pairs: Sequence[tuple[Path, str]], private: bool, expected: Mapping[Path, Optional[str]]) -> None:
    staged: list[tuple[Path, Path]] = []
    try:
        for dest, text in pairs:
            staged.append((_stage_file(log, dest, text, private), dest))
    except BaseException:
        remove_temps(t for t, _ in staged)
        raise
    done: list[Path] = []
    for i, (tmp, dest) in enumerate(staged):
        try:
            if dest in expected and _file_digest(dest) != expected[dest]:
                raise ReplaceError(f"書き換える直前に変わっていた: {dest}", done, dest, changed=True)
            os.replace(tmp, dest)
        except BaseException as exc:
            remove_temps(t for t, _ in staged[i:])
            if isinstance(exc, ReplaceError):
                raise
            if isinstance(exc, OSError):
                raise ReplaceError(f"名前を変えられない: {dest}: {exc}", done, dest) from exc
            raise
        done.append(dest)


def _stage_file(log: WriteLog, dest: Path, text: str, private: bool) -> Path:
    """書く先と同じディレクトリへ一時ファイルを作り、アクセス権を整えてから本文を書く。"""
    try:
        old: Optional[os.stat_result] = os.lstat(dest)
    except FileNotFoundError:
        old = None
    if old is not None and stat.S_ISLNK(old.st_mode):
        raise OSError(errno.ELOOP, "シンボリックリンクは置き換えない", str(dest))
    fd, tmp = log.create(dest, restricted=private or old is not None)
    try:
        with os.fdopen(fd, "wb") as f:
            if private:
                access.make_private(tmp)
            elif old is not None:
                access.match_access(dest, tmp, old)
            f.write(text.encode("utf-8"))
            f.flush()
            if old is not None and not private:
                access.confirm_mode(tmp, stat.S_IMODE(old.st_mode))
    except BaseException:
        remove_temps([tmp])
        raise
    return tmp
