"""通常のファイルを、リンクをたどらず、FIFO で止まらずに読み取りで開く（#5233）。

使う側が失敗の種類を区別しないなら `read_regular`、区別する・読み方を自分で決めるなら `open_regular` を呼ぶ。
どの子からも読めるように X0 に置き、標準ライブラリだけを読む。

`O_NOFOLLOW` が効くのはパスの最後の要素だけである。親のディレクトリのリンクをたどらせない使う側は、自分で親を開いて
`dir_fd` を渡す。
"""

from __future__ import annotations

import errno
import os
import stat

# `O_NONBLOCK` は、書き込む側のいない FIFO を開くときに待たないため。通常のファイルの読み取りには効かないので、開いた後も外さない
_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC


def _open_checked(path: str | os.PathLike[str], dir_fd: int | None, follow_links: bool) -> tuple[int, os.stat_result]:
    """開いた記述子と、開いた直後の状態。通常のファイルでなければ閉じて `EINVAL`。

    種類の確認と返す状態は同じ 1 回の `fstat` から取る（確かめた後にパスを差し替えられても、読むのは確かめた実体である）。
    """
    fd = os.open(path, _FLAGS if follow_links else _FLAGS | os.O_NOFOLLOW, dir_fd=dir_fd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(errno.EINVAL, "通常のファイルでない", os.fspath(path))
    except BaseException:
        os.close(fd)
        raise
    return fd, st


def open_regular(path: str | os.PathLike[str], *, dir_fd: int | None = None, follow_links: bool = False) -> int:
    """通常のファイルを読み取りで開いた記述子。閉じるのは呼んだ側。

    最後の要素がリンクなら `ELOOP`、通常のファイルでなければ `EINVAL`、無ければ `FileNotFoundError`、ほかの失敗もその
    `OSError` を送出する。`dir_fd` を渡すと、`path` はそのディレクトリの中の名前。`follow_links` を真にすると、リンクの
    先を開く（通常のファイルの確認は先の実体に対して行う）。
    """
    return _open_checked(path, dir_fd, follow_links)[0]


def read_regular(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> tuple[bytes, os.stat_result] | None:
    """通常のファイルの中身と、読む前の状態。無い・リンク・通常のファイルでない・開けない・読めないときは None。

    状態は読む前に取ったものなので、使う側は後の状態と比べて、読んだ後の書き換えを見分けられる。
    """
    try:
        fd, st = _open_checked(path, dir_fd, False)
    except OSError:  # noqa: NDF401 ファイル: 開けないもの（リンク・特殊なファイルを含む）は「読めない」として返す
        return None
    try:
        with os.fdopen(fd, "rb", closefd=False) as handle:
            return handle.read(), st
    except OSError:  # noqa: NDF401 ファイル: 読む途中の失敗も「読めない」として返す
        return None
    finally:
        os.close(fd)
