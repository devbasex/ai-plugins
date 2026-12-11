"""通常のファイルを、リンクをたどらず、FIFO で止まらずに読み取りで開く（#5233）。

使う側が失敗の種類を区別しないなら `read_regular`、区別する・読み方を自分で決めるなら `open_regular` を呼ぶ。開いた
直後の状態（実体・リンク数・所有者・モード）も確かめるなら `open_regular_stat` を呼ぶ。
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


class StatError(OSError):
    """開けた記述子の状態を `fstat` で取れなかった（一時的な I/O の失敗など）。元の失敗の引数（errno と説明）だけを持ち、パスは持たない。

    開けない・リンク・通常のファイルでない（パスの指す実体の問題）と、開いた後の状態の取得の失敗を分けたい使う側が捕まえる。
    """


def open_regular_stat(path: str | os.PathLike[str], *, dir_fd: int | None = None, follow_links: bool = False) -> tuple[int, os.stat_result]:
    """`open_regular` と同じく開いた記述子と、種類の確認に使った開いた直後の状態。閉じるのは呼んだ側。

    使う側は返った状態で実体・リンク数・所有者・モードを確かめ、同じ記述子を `fstat` し直さない。種類の確認と返す状態は
    同じ 1 回の `fstat` から取る（確かめた後にパスを差し替えられても、読むのは確かめた実体である）。失敗は `open_regular`
    と同じで、`fstat` の失敗だけは `StatError` を送出する。
    """
    fd = os.open(path, _FLAGS if follow_links else _FLAGS | os.O_NOFOLLOW, dir_fd=dir_fd)
    try:
        try:
            st = os.fstat(fd)
        except OSError as exc:
            raise StatError(*exc.args) from exc  # パスは足さない（呼び手が文字列にして外へ出すと保存先が漏れる）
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
    return open_regular_stat(path, dir_fd=dir_fd, follow_links=follow_links)[0]


def read_prefix(path: str | os.PathLike[str], size: int) -> bytes:
    """`open_regular` で開いた通常のファイルの先頭から、1 回の `os.read` で最大 `size` バイトを読んで閉じる。

    失敗は `open_regular` と同じく `OSError` を送出する（読む途中の失敗も同じ）。
    """
    fd = open_regular(path)
    try:
        return os.read(fd, size)
    finally:
        os.close(fd)


def read_regular(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> tuple[bytes, os.stat_result] | None:
    """通常のファイルの中身と、読む前の状態。無い・リンク・通常のファイルでない・開けない・読めないときは None。

    状態は読む前に取ったものなので、使う側は後の状態と比べて、読んだ後の書き換えを見分けられる。
    """
    try:
        fd, st = open_regular_stat(path, dir_fd=dir_fd)
    except OSError:  # noqa: NDF401 ファイル: 開けないもの（リンク・特殊なファイルを含む）は「読めない」として返す
        return None
    try:
        with os.fdopen(fd, "rb", closefd=False) as handle:
            return handle.read(), st
    except OSError:  # noqa: NDF401 ファイル: 読む途中の失敗も「読めない」として返す
        return None
    finally:
        os.close(fd)
