"""名前が読んだときのままのときだけ、新しい内容のファイルと入れ替える（`replace_unchanged`。`worker_paths` の上の層）。

一時ディレクトリ・アクセス権のコピー・後始末は `worker_paths` の部品を使い、名前の入れ替えは `worker_paths_open.exchange` を使う。
"""

from __future__ import annotations

import contextlib
import os
from typing import Literal, NamedTuple, Optional

from ndf.contracts.worker_paths import (
    EntryError,
    EntryUnsafe,
    RetiredKept,
    WorkDir,
    _clean_tmp,
    _fill_data,
    _lstat_or_none,
    _make_tmp_dir,
    _open_file,
    _tmp_location,
    _tmp_owned,
    _unsafe_kind,
    check_writable,
    has_acl,
)
from ndf.contracts.worker_paths_open import exchange as _exchange

__all__ = ["ContentChanged", "replace_unchanged"]


class ContentChanged(EntryError):
    """`replace_unchanged` の対象が、呼び手の読んだ内容から変わっていた（または無くなった）。何も上書きしていない。"""

    def __init__(self, name: str) -> None:
        super().__init__(f"{name} が読んだ後に変わった")
        self.name = name


def replace_unchanged(wd: WorkDir, name: str, expected: bytes, text: str) -> None:
    """`name` が呼び手の読んだ `expected` のままのときだけ、`text` の新しい inode で置き換える。変わっていれば `ContentChanged`。

    照らしてから `os.replace` で置き換えると、その間に別の手（同じ利用者のエディタなど）が保存した内容を黙って上書きする。
    名前を一時ディレクトリへ移してから照らすと、移している間に強制終了したとき、元の名前から読めなくなる。
    そのため、`name` を開いた記述子を持ったまま、新しい inode と `name` を 1 回の操作で入れ替え（`exchange`。名前は
    空かない）、外れた側を確かめ直す。外れた側が開いた inode と同じで、その中身・所有者・グループ・モード・拡張 ACL の
    有無が読んだときのままなら、置き換えは済んでいる。開いたままの記述子への上書き保存・別のファイルを名前へ移す保存・
    権限の変更のどれかが間に入っていれば、名前がまだ新しい inode を指すときだけ入れ替えを戻して `ContentChanged` を上げる。
    名前が既に別のファイルに変わっていて戻せなければ、どちらも上書きせずに外れた側を一時ディレクトリに残し、
    `ContentChanged` を原因にした `RetiredKept`（回収先のパスを持つ）を上げる。入れ替えた後の確かめが落ちたときも同じく残す。
    どの時点で止まっても、`name` は読んだ内容か新しい内容のどちらかを指す（強制終了の後も元の名前から読め、打ち直せば
    続きから進む）。確かめた後（関数が戻った後）に、前から開いていた記述子へ書いた内容は外れた inode へ入る。これは
    名前を新しい inode へ置き換えるどの方式でも同じで、保存のたびに名前を開き直すエディタには当たらない。
    入れ替えに対応しないファイルシステムでは、何も変えずに `OSError` を上げる。新しい inode のアクセス権は開いた記述子の
    `stat` からコピーし、置き換えを拒む条件は `write_file` と同じである。
    """
    check_writable(wd, name)
    ofd = _open_file(wd, name)
    if ofd is None:
        raise ContentChanged(name)
    try:
        before = os.fstat(ofd)
        kind = _unsafe_kind(before)
        if kind:
            raise EntryUnsafe(name, kind)
        if _read_fd(ofd) != expected:
            raise ContentChanged(name)
        _swap_into_name(wd, name, _Read(ofd, before, expected), text.encode("utf-8"))
    finally:
        os.close(ofd)


class _Read(NamedTuple):
    """`replace_unchanged` が開いた記述子と、開いたときの `stat` と、読んだ中身。"""

    fd: int
    st: os.stat_result
    data: bytes


def _swap_into_name(wd: WorkDir, name: str, read: _Read, data: bytes) -> None:
    """`data` の新しい inode を私有の一時ディレクトリに作り、`name` と入れ替えて確かめる（`replace_unchanged`）。"""
    tmp, tmp_fd = _make_tmp_dir(wd)
    created = published = False
    owned: Optional[os.stat_result] = None
    kept_error: Optional[RetiredKept] = None
    try:
        owned = _tmp_owned(tmp, tmp_fd)
        fd = os.open("data", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=tmp_fd)
        created = True
        _fill_data(wd, fd, name, data, read.st)
        ours = os.stat("data", dir_fd=tmp_fd, follow_symlinks=False)
        try:
            _exchange(tmp_fd, "data", wd.fd, name)
            outcome = _verify_swapped(wd, tmp_fd, name, read, ours)
        except BaseException as exc:
            # 入れ替わった後に止まったら（`data` が新しい inode でない）、外れた側を消さずに残す
            if _holds_ours(tmp_fd, ours):
                raise
            kept_error = _swapped_kept(tmp_fd, name)
            raise kept_error from exc
        if outcome == "kept":
            kept_error = _swapped_kept(tmp_fd, name)
            raise kept_error from ContentChanged(name)
        if outcome == "swapped_back":
            raise ContentChanged(name)
        published = True
    finally:
        # 一時の名前 `data` は、公開できたときは外れた古い inode、戻したときは新しい inode を指すので、どちらも片付けで消す。
        # 外れた側を残すとき（`kept_error`）は一時ディレクトリを消さずに記述子だけを閉じる
        if kept_error is None:
            _clean_tmp(wd, tmp_fd, tmp, owned, created=created, published=published)
        else:
            os.close(tmp_fd)


def _verify_swapped(wd: WorkDir, tmp_fd: int, name: str, read: _Read, ours: os.stat_result) -> Literal["published", "swapped_back", "kept"]:
    """入れ替えた後に、外れた側（一時の名前 `data`）が読んだときのままかを確かめ、違えば入れ替えを戻す。

    読んだときのままなら `published`。違っていて戻せたら `swapped_back`（`data` は新しい inode）。名前がもう新しい inode を
    指さない、または戻した後の `data` が新しい inode でなければ `kept`（`data` に残したものを上書きしない）。
    """
    moved = os.stat("data", dir_fd=tmp_fd, follow_symlinks=False)
    if _same_inode(moved, read.st) and _still_as_read(read):
        return "published"
    if not _same_inode(_lstat_or_none(wd, name), ours):
        return "kept"
    _exchange(tmp_fd, "data", wd.fd, name)
    back = os.stat("data", dir_fd=tmp_fd, follow_symlinks=False)
    return "swapped_back" if _same_inode(back, ours) else "kept"


def _holds_ours(tmp_fd: int, ours: os.stat_result) -> bool:
    """一時の名前 `data` がまだ新しい inode を指すか（入れ替わっていないか）。確かめられなければ偽（残す側へ倒す）。"""
    with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 確かめられなければ外れた側を消さずに残す
        return _same_inode(os.stat("data", dir_fd=tmp_fd, follow_symlinks=False), ours)
    return False


def _same_inode(a: Optional[os.stat_result], b: os.stat_result) -> bool:
    return a is not None and (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _still_as_read(read: _Read) -> bool:
    """開いた inode の中身・所有者・グループ・モード・更新時刻が読んだときのままで、拡張 ACL が付いていないか。

    名前の入れ替えは inode の変更時刻（ctime）を変えるので、ctime では比べない。所有者・グループ・モードと ACL の有無を
    個別に比べ、権限を絞った・広げた変更を見落とさない（読んだときに拡張 ACL があれば `_fill_data` が置き換えを拒む）。
    """
    now = os.fstat(read.fd)
    fields = ("st_uid", "st_gid", "st_mode", "st_size", "st_mtime_ns")
    if any(getattr(now, f) != getattr(read.st, f) for f in fields) or has_acl(read.fd):
        return False
    return _read_fd(read.fd) == read.data


def _swapped_kept(tmp_fd: int, name: str) -> RetiredKept:
    """外れた側（一時の名前 `data`）を残したことを、回収先のパスと一緒に知らせる例外。"""
    where = _tmp_location(tmp_fd)
    return RetiredKept([(name, where / "data" if where is not None else None)])


def _read_fd(fd: int) -> bytes:
    """開いた記述子の中身を先頭から読む（位置を動かさない `pread`）。"""
    chunks: list[bytes] = []
    while chunk := os.pread(fd, 1 << 16, sum(map(len, chunks))):
        chunks.append(chunk)
    return b"".join(chunks)
