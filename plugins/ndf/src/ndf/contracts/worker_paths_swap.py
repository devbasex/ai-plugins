"""名前が読んだときのままのときだけ、新しい内容のファイルと入れ替える（`replace_unchanged`。`worker_paths` の上の層）。

一時ディレクトリ・アクセス権のコピー・後始末は `worker_paths` の部品を使い、名前の入れ替えは `worker_paths_open.exchange` を使う。
"""

from __future__ import annotations

import contextlib
import os
import stat
from pathlib import Path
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
    _remove_opened_dir,
    _tmp_location,
    _tmp_owned,
    _unsafe_kind,
    check_writable,
    has_acl,
)
from ndf.contracts.worker_paths_open import exchange as _exchange

__all__ = ["ContentChanged", "InterruptedSwap", "drop_interrupted", "interrupted_swaps", "replace_unchanged"]

# 一時ディレクトリに置く、入れ替える名前を書いた目印。途中で止まった入れ替えの残りを、打ち直したときに見つけるため
_TARGET = "target"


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
    どの時点で止まっても、`name` は読んだ内容か新しい内容のどちらかを指す（強制終了の後も元の名前から読める）。
    一時ディレクトリには入れ替える名前の目印（`target`）を置くので、強制終了で残った外れた側は、打ち直したときに
    `interrupted_swaps` で見つかる。呼び手は続ける前に、残りが今の内容に無い編集を持たないかを照らす。確かめた後（関数が戻った後）に、前から開いていた記述子へ書いた内容は外れた inode へ入る。これは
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
        _write_target(tmp_fd, name)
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
            with contextlib.suppress(FileNotFoundError):  # noqa: NDF402 ファイル: 目印を作る前に落ちたときは消すものが無い
                os.unlink(_TARGET, dir_fd=tmp_fd)
            _clean_tmp(wd, tmp_fd, tmp, owned, created=created, published=published)
        else:
            os.close(tmp_fd)


def _write_target(tmp_fd: int, name: str) -> None:
    """一時ディレクトリに、入れ替える名前 `name` を書いた目印を作る（`interrupted_swaps` が読む）。"""
    fd = os.open(_TARGET, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=tmp_fd)
    with os.fdopen(fd, "wb") as f:
        f.write(os.fsencode(name))


def _verify_swapped(wd: WorkDir, tmp_fd: int, name: str, read: _Read, ours: os.stat_result) -> Literal["published", "swapped_back", "kept"]:
    """入れ替えた後に、外れた側（一時の名前 `data`）が読んだときのままかを確かめ、違えば入れ替えを戻す。

    読んだときのままで、名前がまだ新しい inode を指すなら `published`。違っていて戻せたら `swapped_back`（`data` は新しい
    inode）。名前がもう新しい inode を指さない（外れた側が読んだときのままでも、入れ替えた後に別のファイルを名前へ移す
    保存が入った）、または戻した後の `data` が新しい inode でなければ `kept`（`data` に残したものを上書きしない）。
    名前は最後に確かめ、成功を返してから名前が変わるまでの間を短くする。
    """
    moved = os.stat("data", dir_fd=tmp_fd, follow_symlinks=False)
    unchanged = _same_inode(moved, read.st) and _still_as_read(read)
    if not _same_inode(_lstat_or_none(wd, name), ours):
        return "kept"
    if unchanged:
        return "published"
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
    中身も読み直すのは、更新時刻の刻みが粗いファイルシステムでは、同じ刻みの中の同じ大きさの上書きを更新時刻と大きさで
    見分けられないためである（理由と代わりの案は詳細設計の `stamp_plan` の「読み取りの回数」）。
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
    """開いた記述子の中身を先頭から読む（位置を動かさない `pread`。読む位置は読んだ長さを足して進める）。"""
    chunks: list[bytes] = []
    at = 0
    while chunk := os.pread(fd, 1 << 16, at):
        chunks.append(chunk)
        at += len(chunk)
    return b"".join(chunks)


class InterruptedSwap(NamedTuple):
    """途中で止まった `replace_unchanged` が残した一時ディレクトリ（`dirname`）と、その中の `data` の場所と中身（無ければ None）。"""

    dirname: str
    path: Path
    data: Optional[bytes]


def interrupted_swaps(wd: WorkDir, name: str) -> list[InterruptedSwap]:
    """`wd` の直下に残った、`name` を入れ替える途中で止まった一時ディレクトリを返す（目印 `target` が `name` のもの）。

    強制終了で残った外れた側（入れ替える直前に保存された編集を持ちうる）と、`RetiredKept` で残したものが当たる。
    呼んだ利用者の持ち物でない・リンク・目印の無い一時ディレクトリ（`write_file` などの残り）は返さない。
    """
    found: list[InterruptedSwap] = []
    for entry in sorted(os.listdir(wd.fd)):
        if not entry.startswith(".ndf-"):
            continue
        with _opened_tmp(wd, entry) as opened:
            if opened is not None and _read_plain(opened[0], _TARGET) == os.fsencode(name):
                found.append(InterruptedSwap(entry, wd.path / entry / "data", _read_plain(opened[0], "data")))
    return found


def drop_interrupted(wd: WorkDir, left: InterruptedSwap) -> None:
    """`interrupted_swaps` が返した一時ディレクトリを、中の `data` と目印ごと消す（呼び手が残りに失うものが無いと照らした後）。"""
    with _opened_tmp(wd, left.dirname) as opened:
        if opened is None:
            return
        fd, owned = opened
        for part in ("data", _TARGET):
            with contextlib.suppress(FileNotFoundError):  # noqa: NDF402 ファイル: 無い名前は消すものが無い
                os.unlink(part, dir_fd=fd)
        _remove_opened_dir(wd, fd, left.dirname, owned)


@contextlib.contextmanager
def _opened_tmp(wd: WorkDir, entry: str):  # noqa: ANN202 contextmanager
    """`wd` の直下の `entry` を、リンクをたどらずにディレクトリとして開き、呼んだ利用者だけの持ち物なら（記述子, stat）を渡す。違えば None。"""
    try:
        fd = os.open(entry, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=wd.fd)
    except OSError:  # ディレクトリでない・リンク・消えた名前は残りでない
        yield None
        return
    try:
        try:
            owned = _tmp_owned(entry, fd)
        except EntryUnsafe:  # ほかの利用者の持ち物は残りとして扱わない
            yield None
            return
        yield fd, owned
    finally:
        os.close(fd)


def _read_plain(dir_fd: int, part: str) -> Optional[bytes]:
    """開いたディレクトリの直下の通常のファイル `part` の中身。無い・リンク・通常のファイルでなければ None。"""
    try:
        # 名前付きパイプを開いて待たないよう O_NONBLOCK で開き、通常のファイルだけを読む
        fd = os.open(part, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd)
    except OSError:  # noqa: NDF401 ファイル: 無い・リンクの名前は読まない
        return None
    try:
        return _read_fd(fd) if stat.S_ISREG(os.fstat(fd).st_mode) else None
    finally:
        os.close(fd)
