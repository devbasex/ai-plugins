"""`key_target` が作った一時ファイルと固定のファイルの、後始末と起動の直前の確かめ（#5138）。

作ったディレクトリとファイルを開いたまま持ち（`Owned`）、パスの差し替えに触れずに確かめて消す。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional


def _release_fd(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:  # noqa: NDF401 ファイル: 閉じられない記述子は残して、ほかの記述子を閉じ続ける
        return


class Owned:
    """`key_target` が作ったディレクトリとファイルを、後始末まで開いたまま持つ（`dir_fd` と、名前 → 開いたファイルの記述子）。

    `dir_id` は `dir_fd` の `(st_dev, st_ino)`。開いている間は変わらないので、`key_target` が最初に読んだ値を持ち、確かめのたびに読み直さない。

    開いている間は inode が使い回されないので、名前が今も作ったファイルを指すかを `(st_dev, st_ino)` で確かめられる（元のファイルが
    消されて同じ inode の別のファイルが置かれても取り違えない）。ディレクトリも記述子で持つので、保存先を移しても作ったファイルを回収できる。
    記述子は `O_CLOEXEC` で子へ渡らない。`close` は何度呼んでもよい（`drop_made` が最後に呼ぶ）。
    """

    __slots__ = ("dir_fd", "files", "dir_id")

    def __init__(self, dir_fd: int, files: dict[str, int], dir_id: tuple[int, int]):
        self.dir_fd: Optional[int] = dir_fd
        self.files = files
        self.dir_id = dir_id

    def close(self) -> None:
        for fd in [*self.files.values(), *([self.dir_fd] if self.dir_fd is not None else [])]:
            _release_fd(fd)
        self.dir_fd, self.files = None, {}


def unlink_at(fd: int, name: str) -> None:
    """`fd` のディレクトリの `name` を消す。無ければ何もしない。消せなければ残して先へ進む。

    macOS では、旧版が作ったファイルに `settings` から継承した削除拒否の ACL が残りうる。消せない 1 件で、ほかの候補の掃除と子の起動を止めない。
    """
    try:
        os.unlink(name, dir_fd=fd)
    except OSError:  # noqa: NDF401 ファイル: 先に消えた残骸は消し終わったもの、消せない残骸（削除拒否の ACL など）は次の起動でまた試す
        return


def write_new(dir_fd: int, name: str, text: str) -> int:
    """`dir_fd` のディレクトリに `name` を新しく作って書き、開いたままの記述子を返す（確かめたディレクトリの外へ書かない）。

    作れなければ何も消さない（`EEXIST` の既存のファイルに触れない）。書けなければ、作ったファイルだけを消して（`_drop_open`）閉じ、
    `OSError` を送る。
    """
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dir_fd)
    try:
        if os.write(fd, text.encode()) != len(text.encode()):
            raise OSError("一時ファイルの一部だけが書けた")
    except OSError:
        drop_open(dir_fd, name, fd)
        os.close(fd)
        raise
    return fd


def dev_ino(st: os.stat_result) -> tuple[int, int]:
    return st.st_dev, st.st_ino


def _same_at(dir_fd: int, name: str, fd: int) -> bool:
    """`dir_fd` の `name`（リンクをたどらない）が、開いている `fd` と同じファイルだと確かめられたら真。

    作ったファイルかどうかの規則はここだけに置く。起動の直前の確かめ（`in_place`）と後始末（`_drop_open`）の両方がこれを使う。
    """
    try:
        return dev_ino(os.stat(name, dir_fd=dir_fd, follow_symlinks=False)) == dev_ino(os.fstat(fd))
    except OSError:  # noqa: NDF401 ファイル: 確かめられなければ作ったものと扱わない
        return False


def drop_open(dir_fd: int, name: str, fd: int) -> None:
    """`dir_fd` の `name` が、開いている `fd` と同じファイルのときだけ消す。違う・確かめられないなら残す（元のパスから動かさない）。

    確かめてから消すまでの間に、同じ利用者のプロセスが NDF の乱数の名前のファイルを差し替えることは防げない（POSIX に記述子を指定した
    削除が無い）。差し替えの余地は、別の UID が辿れないと確かめた保存先の中の、この 2 つの呼び出しの間だけである。
    """
    if _same_at(dir_fd, name, fd):
        unlink_at(dir_fd, name)


def in_place(settings_file: Optional[Path], pin_file: Optional[Path], owned: Optional[Owned]) -> bool:
    """子へ渡す一時ファイルと固定のファイルのパスが、今も `key_target` の作ったファイルを指すか（作っていなければ真）。

    起動の直前に、入れ子の `ndf plan`（`reverify`）とラッパー（`_spawn_target`）が確かめる。`key_target` は両方を同じ親に置くので、
    親を 1 回だけ開き、それが作ったディレクトリ（`Owned.dir_fd`）と同じかを照らしてから、その記述子を基準に各ファイルを照らす
    （親とファイルを別々にパスで引き直すと、間に親が差し替わって別のディレクトリのハードリンクを通しうる）。
    """
    paths = [p for p in (settings_file, pin_file) if p is not None]
    if not paths:
        return True
    if owned is None or owned.dir_fd is None or any(p.parent != paths[0].parent or p.name not in owned.files for p in paths):
        return False
    try:
        parent = os.open(paths[0].parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:  # noqa: NDF401 ファイル: 開けなければ子へ渡すパスを信じない
        return False
    try:
        if dev_ino(os.fstat(parent)) != owned.dir_id:
            return False
        return all(_same_at(parent, p.name, owned.files[p.name]) for p in paths)
    except OSError:  # noqa: NDF401 ファイル: 確かめられなければ子へ渡すパスを信じない
        return False
    finally:
        os.close(parent)


def drop_made(owned: Optional[Owned]) -> None:
    """`key_target` が作った一時ファイルと固定のファイルを消し、持っていた記述子を閉じる（子の終わり・起動の失敗）。

    作ったときに開いたディレクトリの記述子で、作ったときに開いたファイルと同じファイルだけを消す（`_drop_open`）。保存先のパスを開き直さない
    ので、保存先を移しても作ったファイルを回収し、移した後に同じパスへ置かれた同名のファイルには触れない。払い出しのマーク（`.pin.ok`）は
    別のプロセス（入れ子の `ndf plan` の helper）が作り、作ったものと確かめられないので触れない（作り手の終わった後の掃除が消す）。
    何度呼んでもよい。
    """
    if owned is None or owned.dir_fd is None:
        return
    try:
        for name, fd in owned.files.items():
            drop_open(owned.dir_fd, name, fd)
    finally:
        owned.close()
